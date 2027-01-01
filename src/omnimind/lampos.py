"""Read-only LampOS HTTP_WEBHOOK adapter.

Only the signed runtime identity selects an operator-defined knowledge grant.
The service has no dependency on LampOS state, app keys, or model credentials.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import time
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple
from urllib.parse import urlsplit

import jwt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from .activity import admit_lamp, observed
from .evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
from .moment_quotes import MomentQuoteRequest, locate_quotes
from .policy import PolicyRequest, resolve_policy
from .storage import check_collection
from .ticket import TicketRequest, resolve_ticket
from .types import Principal

if TYPE_CHECKING:
    from .core import KnowledgeBase

_PREFIX = "/integrations/lampos"
_ISSUER = "spiffe://lamp/svc/runtime"
_PASSPORT = "lamp-remote-passport+jwt"
_MAX_BODY = 16 * 1024
_ID = Annotated[str, Field(min_length=1, max_length=512, pattern=r"^\S(?:[^\x00\r\n]*\S)?$")]
_SOURCE_ID = Annotated[str, Field(min_length=1, max_length=128, pattern=r"\S")]
_QUESTION = Annotated[str, Field(min_length=1, max_length=2048, pattern=r"\S")]
_MODALITY = Literal["text", "image", "audio", "video", "pdf"]
# Keep pre-1.12 grants stable. Publishing another tool must never expand implicit access.
_DEFAULT_TOOLS = (
    "omnimind_search",
    "omnimind_evidence",
    "omnimind_sequence",
    "omnimind_moments",
    "omnimind_lookup",
    "omnimind_review",
)
_TOOLS = (*_DEFAULT_TOOLS, "omnimind_ticket", "omnimind_policy", "omnimind_quotes")


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Grant(_Strict):
    tenant_id: _ID
    app_id: str = ""
    agent_id: _ID
    user_id: _ID
    actor_id: _ID
    actor_type: Literal["HUMAN", "SYSTEM", "AGENT"]
    kb_tenant: _ID
    collections: list[_ID] = Field(min_length=1, max_length=64)
    tools: list[str] = Field(default_factory=lambda: list(_DEFAULT_TOOLS), max_length=len(_TOOLS))
    media_review: bool = False

    @model_validator(mode="after")
    def check_tools(self):
        if (
            len(set(self.tools)) != len(self.tools)
            or not set(self.tools).issubset(_TOOLS)
            or (self.media_review and "omnimind_review" not in self.tools)
        ):
            raise ValueError("Use distinct published tools and enable review for media")
        return self

    def identity(self) -> tuple[str, ...]:
        return (
            self.tenant_id,
            self.app_id,
            self.agent_id,
            self.user_id,
            self.actor_id,
            self.actor_type,
        )


class _Access(NamedTuple):
    principal: Principal
    tools: frozenset[str]
    media_review: bool


class _Settings(_Strict):
    origin: str
    jwks_file: _ID
    grants: list[_Grant]


class _Search(_Strict):
    query: str = Field("", min_length=1, max_length=2048)
    prior_questions: list[_QUESTION] | None = Field(None, min_length=1, max_length=3)
    context_ids: list[_SOURCE_ID] | None = Field(None, min_length=1, max_length=6)
    include_other_sources: bool = False
    evidence_id: str | None = Field(None, min_length=1, max_length=256)
    collection: str | None = Field(None, min_length=1, max_length=80)
    modalities: list[_MODALITY] | None = Field(None, min_length=1, max_length=5)
    group_by: Literal["evidence", "document", "page"] = "evidence"
    limit: int = Field(5, ge=1, le=20)
    attachment_limit: int | None = Field(None, ge=1, le=10)

    @model_validator(mode="before")
    @classmethod
    def normalize_history(cls, data):
        if not isinstance(data, dict) or "prior_questions" not in data:
            return data
        if not data.keys() <= {"query", "prior_questions", "collection", "limit"}:
            raise ValueError("History search accepts only a text query, collection and limit")
        from .followup import history_queries

        query, _ = history_queries(data.get("query"), data["prior_questions"])
        return {
            **data,
            "query": query,
            "prior_questions": [q.strip() for q in data["prior_questions"]],
        }

    @model_validator(mode="after")
    def check_search_mode(self):
        if "include_other_sources" in self.model_fields_set and self.context_ids is None:
            raise ValueError("include_other_sources requires context_ids")
        if "context_ids" in self.model_fields_set and (
            self.context_ids is None
            or len(set(self.context_ids)) != len(self.context_ids)
            or not self.query.strip()
            or not self.model_fields_set.issubset(
                {"query", "collection", "context_ids", "limit", "include_other_sources"}
            )
        ):
            raise ValueError("Expected a text query and distinct source citations")
        if "attachment_limit" not in self.model_fields_set:
            if self.limit > 10:
                raise ValueError("Expected at most 10 ordinary search results")
        elif self.attachment_limit is None or (
            "group_by" in self.model_fields_set and self.group_by != "document"
        ):
            raise ValueError("Expected a positive attachment limit grouped by document")
        if (self.attachment_limit is not None or self.group_by == "page") and (
            not self.query.strip()
            or self.model_fields_set.intersection({"modalities", "evidence_id"})
        ):
            raise ValueError("Expected a text query without media filters")
        return self


class _Sequence(_Strict):
    first: str = Field(min_length=1, max_length=2048)
    then: str = Field(min_length=1, max_length=2048)
    collection: str | None = Field(None, min_length=1, max_length=80)
    limit: int = Field(3, ge=1, le=5)
    max_gap: float = Field(60.0, ge=0, le=21600, allow_inf_nan=False)


class _Quotes(MomentQuoteRequest):
    limit: int = Field(5, ge=1, le=5)


class _Moments(_Strict):
    query: str = Field(min_length=1, max_length=2048)
    collection: str | None = Field(None, min_length=1, max_length=80)
    limit: int = Field(3, ge=1, le=5)
    max_gap: float = Field(3.0, ge=0, le=21600, allow_inf_nan=False)
    min_query_score: float | None = Field(None, ge=0, le=1, allow_inf_nan=False)


class _Evidence(_Strict):
    evidence_id: str = Field(min_length=1, max_length=256)
    offset: int = Field(0, ge=0, le=2**31 - 1)
    related_limit: int = Field(0, ge=0, le=10)


def _runtime_keys(path: Path) -> dict:
    keys = {}
    identifiers = set()
    issuers = {}
    for key in json.loads(path.read_bytes())["keys"]:
        kid, iss, material = key["kid"], key["iss"], key["x"]
        if (
            not kid
            or kid in identifiers
            or issuers.setdefault(material, iss) != iss
            or "d" in key
            or key["kty"] != "OKP"
            or key["crv"] != "Ed25519"
            or key.get("use", "sig") != "sig"
            or key.get("alg", "EdDSA") != "EdDSA"
        ):
            raise ValueError("Expected distinct public LampOS Ed25519 keys")
        identifiers.add(kid)
        if iss == _ISSUER:
            keys[kid] = jwt.PyJWK.from_dict(key, algorithm="EdDSA").key
    if not keys:
        raise ValueError("LampOS JWKS contains no runtime signing key")
    return keys


class _Policy:
    def __init__(self, path: Path) -> None:
        cfg = _Settings.model_validate_json(path.read_bytes())
        url = urlsplit(cfg.origin)
        local = url.scheme == "http" and url.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not url.hostname
            or url.username is not None
            or url.password is not None
            or cfg.origin != f"{url.scheme}://{url.netloc}"
            or (url.scheme != "https" and not local)
        ):
            raise ValueError("LampOS origin must be an HTTPS origin or HTTP loopback")
        self.origin = cfg.origin
        self.keys = _runtime_keys(path.parent / cfg.jwks_file)
        self.secret = os.environ.get("OMNIMIND_LAMP_HMAC", "").encode()
        if len(self.secret) < 32:
            raise ValueError("Configure OMNIMIND_LAMP_HMAC with at least 32 bytes")
        self._path = path
        self._jwks_file = cfg.jwks_file
        self._compile_rules(cfg)  # Validate the complete configuration on startup.

    @staticmethod
    def _compile_rules(cfg: _Settings) -> dict[tuple[str, ...], _Access]:
        rules = {}
        for rule in cfg.grants:
            if rule.app_id:
                valid = rule.tenant_id == f"app.{rule.app_id}"
            else:
                valid = (
                    not rule.tenant_id.startswith("app.")
                    and rule.user_id == rule.actor_id
                    and rule.actor_type == "HUMAN"
                )
            if (
                not valid
                or "*" in rule.collections
                or "*" in rule.identity()
                or rule.identity() in rules
            ):
                raise ValueError(
                    "LampOS grants require explicit, unique identities and collections"
                )
            principal = Principal(
                tenant=rule.kb_tenant,
                subject=rule.actor_id,
                collections=frozenset(check_collection(item) for item in rule.collections),
                write=False,
            )
            # Existing grants containing neither key inherit the service-wide opt-in.
            legacy = rule.model_fields_set.isdisjoint({"tools", "media_review"})
            rules[rule.identity()] = _Access(
                principal, frozenset(rule.tools), legacy or rule.media_review
            )

        return rules

    def _lookup(self, identity: tuple[str, ...]) -> _Access | None:
        # One consistent file snapshot per authenticated request. A policy update or
        # revocation must also take effect in already active Agent conversations.
        try:
            cfg = _Settings.model_validate_json(self._path.read_bytes())
            if cfg.origin != self.origin or cfg.jwks_file != self._jwks_file:
                raise ValueError("Trust settings changed. Restart the service.")
            return self._compile_rules(cfg).get(identity)
        except (OSError, ValueError) as exc:
            raise HTTPException(503, "Knowledge policy unavailable") from exc

    def _identity(self, token: str, action: str) -> tuple[str, ...]:
        if len(token) > 32768 or len(token.partition(".")[0]) > 2048:
            raise ValueError
        header = jwt.get_unverified_header(token)
        if header.get("typ") != _PASSPORT or header.get("crit") or not header.get("b64", True):
            raise ValueError
        claims = jwt.decode(
            token,
            self.keys[header["kid"]],
            algorithms=["EdDSA"],
            issuer=_ISSUER,
            audience=f"{self.origin}{_PREFIX}/{action}",
            # LampOS tolerates a runtime clock up to 10 s ahead only for the issue time.
            options={
                "strict_aud": True,
                "verify_iat": False,
                "require": ["exp", "iat", "sub", "iss", "aud", "jti"],
            },
        )
        ids = (
            claims["tenant_id"],
            claims.get("app_id", ""),
            claims["agent_id"],
            claims["user_id"],
            claims["actor_id"],
            claims["actor_type"],
        )
        act = claims["act"]
        issued, expires = claims["iat"], claims["exp"]
        if (
            type(issued) is not int
            or type(expires) is not int
            or issued <= 0
            or issued > time.time() + 10
            or not 0 < expires - issued <= 60
            or claims["user_id"] != claims["sub"]
            or claims.get("traffic_class") != "LIVE"
            or claims.get("drill_id")
            or claims.get("fault_rules")
            or claims["scopes"] != [f"tool:omnimind_{action}"]
            or any(
                value.lower().removeprefix("app.").startswith(("drill_", "__drill_", "__chaos_"))
                for value in (claims["tenant_id"], claims["user_id"])
                if isinstance(value, str)
            )
            or not claims["jti"]
            or not claims["session_id"]
            or not act["run_id"]
            or act["session_id"] != claims["session_id"]
            or act["agent_id"] != claims["agent_id"]
            or type(claims["agent_version"]) is not int
            or claims["agent_version"] <= 0
            or act["agent_version"] != claims["agent_version"]
            or type(act["lease_epoch"]) is not int
            or act["lease_epoch"] <= 0
        ):
            raise ValueError
        return ids

    async def authorize(self, request: Request, action: str) -> tuple[Principal, bytes, bool]:
        tokens = request.headers.getlist("x-lamp-agent-passport")
        signatures = request.headers.getlist("x-lamp-signature-256")
        if len(tokens) != 1 or len(signatures) != 1:
            raise HTTPException(401, "Missing LampOS identity")
        body = bytearray()
        async for part in request.stream():
            if len(body) + len(part) > _MAX_BODY:
                raise HTTPException(413, "LampOS arguments too large")
            body.extend(part)
        expected = "sha256=" + hmac.digest(self.secret, body, hashlib.sha256).hex()
        if not hmac.compare_digest(expected.encode(), signatures[0].encode()):
            raise HTTPException(401, "Invalid LampOS signature")
        try:
            identity = self._identity(tokens[0], action)
            if not all(isinstance(value, str) for value in identity):
                raise ValueError
        except (jwt.PyJWTError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise HTTPException(401, "Invalid LampOS identity") from exc
        access = await run_in_threadpool(self._lookup, identity)
        if access is None or "omnimind_" + action not in access.tools:
            raise HTTPException(403, "No matching knowledge grant")
        admit_lamp(access.principal, identity, action)
        return access.principal, bytes(body), access.media_review


def _project(hit: dict, max_chars: int, offset: int = 0) -> dict:
    """Do not include internal metadata, filesystem paths, media bytes or signed URLs."""
    text = hit["text"] or ""
    return {
        "evidence_id": hit["id"],
        "document_id": hit["document_id"],
        "title": hit["title"][:256],
        "version": hit["version"],
        "is_current": hit["is_current"],
        "retired_at": hit["retired_at"],
        "collection": hit["collection"],
        "modality": hit["modality"],
        "page": hit.get("page"),
        "start_seconds": hit.get("start"),
        "end_seconds": hit.get("end"),
        "text": text[offset : offset + max_chars],
        "truncated": len(text) > offset + max_chars,
        "next_offset": offset + max_chars if len(text) > offset + max_chars else None,
    }


def _search_results(hits: list[dict], *, ranks: tuple[str, ...] = ()) -> dict:
    refs = []
    for hit in hits:
        row = _project(hit, 450)
        row.update({name: hit["scores"][name] for name in ranks})
        refs.append(row)
    return {"hits": refs}


def _page_reference(hit: dict) -> dict:
    scores = hit["scores"]
    return dict(
        _project(hit, 450),
        page_ranks=scores["page_ranks"],
        page_views_indexed=scores["page_views_indexed"],
        page_count=scores["page_count"],
    )


def _related_reference(hit: dict, *, include_anchor: bool = False) -> dict:
    """Keep graph witnesses separate from manually recorded text ranges."""
    scores = hit.get("scores", {})
    citation = _project(hit, 256)
    citation["links"] = scores.get("links", [])[:8]
    binding = scores.get("binding")
    keys = ("text_id", "media_id", "start", "end")
    if isinstance(binding, dict) and all(key in binding for key in keys):
        citation["binding"] = {key: binding[key] for key in keys}
    if include_anchor:
        quote = scores["anchor_text"]
        citation.update(
            seed_id=scores["seed_id"],
            anchor_pos=scores["anchor_pos"],
            anchor_page=scores["anchor_page"],
            anchor_text=quote[:256],
            anchor_truncated=len(quote) > 256,
        )
    return citation


def router(kb: KnowledgeBase) -> APIRouter:
    """Pin trust settings on startup and re-read grants on each tool call."""
    policy = _Policy(Path(os.environ["OMNIMIND_LAMP_CONFIG"]))
    api = APIRouter(prefix=_PREFIX, tags=["LampOS"])

    resolvers = {
        "ticket": (TicketRequest, resolve_ticket),
        "policy": (PolicyRequest, resolve_policy),
        "quotes": (_Quotes, locate_quotes),
    }

    async def resolve(request: Request, action: Literal["ticket", "policy", "quotes"]) -> dict:
        who, raw, _ = await policy.authorize(request, action)
        model, resolver = resolvers[action]
        try:
            q = model.model_validate_json(raw)
            # The tool schema accepts omitted optional filters, never null filters.
            if any(getattr(q, name) is None for name in q.model_fields_set):
                raise ValueError
            if q.collection is not None and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            return observed(await run_in_threadpool(resolver, kb, who, q))
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, f"Invalid {action} arguments") from exc

    @api.post("/ticket")
    async def ticket(request: Request) -> dict:
        return await resolve(request, "ticket")

    @api.post("/policy")
    async def policy_field(request: Request) -> dict:
        return await resolve(request, "policy")

    @api.post("/quotes")
    async def quotes(request: Request) -> dict:
        return await resolve(request, "quotes")

    @api.post("/lookup")
    async def lookup_code(request: Request) -> dict:
        who, raw, _ = await policy.authorize(request, "lookup")
        try:
            q = LookupRequest.model_validate_json(raw)
            if q.collection and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            return observed(await run_in_threadpool(lookup, kb, who, q))
        except ValueError as exc:
            raise HTTPException(422, "Invalid lookup arguments") from exc

    @api.post("/review")
    async def review(request: Request) -> dict:
        who, raw, media_review = await policy.authorize(request, "review")
        try:
            q = ReviewRequest.model_validate_json(raw)
            if q.question is not None and not media_review:
                raise HTTPException(403, "Media review unavailable")
            if q.collection and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            return observed(await run_in_threadpool(review_evidence, kb, who, q, agent=True))
        except (KeyError, FileNotFoundError) as exc:
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, "Invalid review arguments") from exc

    @api.post("/search")
    async def search(request: Request) -> dict:
        who, raw, _ = await policy.authorize(request, "search")
        try:
            q = _Search.model_validate_json(raw)
            if (not q.query.strip() and not q.evidence_id) or (
                q.modalities and len(set(q.modalities)) < len(q.modalities)
            ):
                raise ValueError
            if q.collection and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            if q.prior_questions is not None:
                hits = await run_in_threadpool(
                    kb.search_history,
                    who,
                    q.query,
                    prior_questions=q.prior_questions,
                    collection=q.collection,
                    limit=q.limit,
                )
                return observed(
                    _search_results(hits[: q.limit], ranks=("question_rank", "history_rank"))
                )
            if q.context_ids is not None:
                options = q.model_dump(include={"context_ids", "collection", "limit"})
                if q.include_other_sources:
                    options["include_other_sources"] = True
                hits = await run_in_threadpool(kb.search_sources, who, q.query, **options)
                ranks = ("context_rank", "global_rank") if q.include_other_sources else ()
                return observed(_search_results(hits[: q.limit], ranks=ranks))
            if q.group_by == "page":
                hits = await run_in_threadpool(
                    kb.search_pages, who, q.query, collection=q.collection, limit=q.limit
                )
                return observed({"hits": [_page_reference(hit) for hit in hits[: q.limit]]})
            if q.attachment_limit is not None:
                found = await run_in_threadpool(
                    kb.search_with_attachments,
                    who,
                    q.query,
                    collection=q.collection,
                    limit=q.limit,
                    attachment_limit=q.attachment_limit,
                )
                return observed(
                    {
                        "hits": [_project(row, 450) for row in found["hits"][: q.limit]],
                        "attachments": [
                            _related_reference(row, include_anchor=True)
                            for row in found["attachments"][: q.attachment_limit]
                        ],
                    }
                )
            args = q.model_dump(
                exclude={
                    "attachment_limit",
                    "context_ids",
                    "include_other_sources",
                    "prior_questions",
                }
            )
            if q.group_by == "evidence":
                # Preserve the pre-1.3 call signature for existing search adapters.
                args.pop("group_by")
            hits = await run_in_threadpool(kb.search, who, **args)
        except (KeyError, PermissionError) as exc:
            # LampOS treats 422 as recoverable and 404 as a failed remote service.
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, "Invalid search arguments") from exc
        return observed(_search_results(hits))

    @api.post("/evidence")
    async def evidence(request: Request) -> dict:
        who, raw, _ = await policy.authorize(request, "evidence")
        try:
            q = _Evidence.model_validate_json(raw)
            hit = await run_in_threadpool(kb.evidence, who, q.evidence_id)
            result: dict = {"evidence": _project(hit, 6000, q.offset)}
            if q.related_limit:
                neighbors = await run_in_threadpool(
                    kb.related, who, q.evidence_id, limit=q.related_limit
                )
                result["related"] = [_related_reference(row) for row in neighbors]
        except (KeyError, PermissionError) as exc:
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, "Invalid evidence arguments") from exc
        return observed(result)

    @api.post("/sequence")
    async def sequence(request: Request) -> dict:
        who, raw, _ = await policy.authorize(request, "sequence")
        try:
            q = _Sequence.model_validate_json(raw)
            if q.collection and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            pairs = await run_in_threadpool(kb.sequence, who, **q.model_dump())
        except (KeyError, PermissionError) as exc:
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, "Invalid sequence arguments") from exc
        return observed(
            {
                "pairs": [
                    {
                        "first": _project(pair["first"], 450),
                        "then": _project(pair["then"], 450),
                        "gap": pair["gap"],
                        "score": pair["score"],
                    }
                    for pair in pairs
                ]
            }
        )

    @api.post("/moments")
    async def moments(request: Request) -> dict:
        who, raw, _ = await policy.authorize(request, "moments")
        try:
            q = _Moments.model_validate_json(raw)
            if not q.query.strip():
                raise ValueError
            if q.collection and q.collection not in who.collections:
                raise HTTPException(403, "Collection unavailable")
            args = q.model_dump()
            if q.min_query_score is None:
                if "min_query_score" in q.model_fields_set:
                    raise ValueError
                args.pop("min_query_score")
            candidates = await run_in_threadpool(kb.moments, who, **args)
        except (KeyError, PermissionError) as exc:
            raise HTTPException(422, "Evidence unavailable") from exc
        except ValueError as exc:
            raise HTTPException(422, "Invalid moment arguments") from exc
        return observed(
            {
                "moments": [
                    {
                        "document_id": match["document_id"],
                        "start": match["start"],
                        "end": match["end"],
                        "score": match["score"],
                        "segments": [_project(hit, 256) for hit in match["segments"]],
                    }
                    for match in candidates
                ]
            }
        )

    return api
