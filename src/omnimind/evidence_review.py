"""Literal identifier lookup and checks of explicitly selected current evidence."""

from __future__ import annotations

import json
import os
import re
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .record_fields import CODE_PATTERN, fields_for_record
from .record_scope import RecordScope
from .storage import FIELDS, JOIN, hit_view, scope

if TYPE_CHECKING:
    from .core import KnowledgeBase
    from .types import Principal

_Tag = Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
_Identifier = Annotated[str, Field(min_length=1, max_length=128, pattern=r"^\S+$")]
_CANDIDATES = 1024
_FIELDS_PER_HIT = 8
_Code = Annotated[str, Field(min_length=2, max_length=64, pattern=rf"^{CODE_PATTERN}$")]


class _Selection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    collection: _Tag | None = None
    required_tags: list[_Tag] | None = Field(None, min_length=1, max_length=8)

    @field_validator("required_tags")
    @classmethod
    def distinct_tags(cls, tags):
        if tags and (len(set(tags)) != len(tags) or any(t.strip() != t for t in tags)):
            raise ValueError("Use distinct tags without surrounding whitespace")
        return tags


class LookupRequest(_Selection):
    code: _Code
    limit: int = Field(5, ge=1, le=10)


class ReviewRequest(_Selection):
    evidence_ids: list[_Identifier] = Field(min_length=1, max_length=6)
    code: _Code | None = None
    field: str | None = Field(None, min_length=1, max_length=64)
    expected: str | None = Field(None, min_length=1, max_length=160)
    question: str | None = Field(None, min_length=1, max_length=1024, pattern=r"\S")

    require_channels: list[Literal["audio", "frame", "image", "pdf"]] | None = Field(
        None, min_length=1, max_length=4
    )

    @model_validator(mode="after")
    def check_selection(self):
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise ValueError("Choose different evidence IDs")
        if (self.field is None) == (self.question is None):
            raise ValueError("Use one field name or a media question")
        if self.require_channels is not None:
            if self.question is None or len(set(self.require_channels)) != len(
                self.require_channels
            ):
                raise ValueError("Use distinct required channels with a media question")
        if self.code is not None and self.field is None:
            raise ValueError("Codes are available for field checks only")
        if self.expected is not None and self.field is None:
            raise ValueError("Expected values are available for field checks only")
        if self.field and re.search(r"[:：=]", self.field):
            raise ValueError("Omit the field separator")
        for value in (self.field, self.expected):
            if value and (not value.isprintable() or value.strip() != value):
                raise ValueError("Use a single printable value without surrounding whitespace")
        return self


def _where(who: Principal, request: _Selection):
    where, args = scope(who, request.collection)
    for tag in request.required_tags or ():
        where += " AND EXISTS (SELECT 1 FROM json_each(d.tags) AS t WHERE t.value=?)"
        args.append(tag)
    return where, args


def _cite(hit: dict, left: int = 0, right: int = 0) -> dict:
    return {
        "evidence_id": hit["id"],
        **{
            k: hit[k]
            for k in (
                "document_id",
                "title",
                "version",
                "collection",
                "modality",
                "page",
                "start",
                "end",
            )
        },
        "quote": hit["text"][left:right],
        "quote_start": left,
        "quote_end": right,
    }


def _edge(db, hit, *, before: bool) -> str:
    """Look across the overlap, but never join unrelated pages or subtitle cues."""
    pos = hit["pos"] + (-1 if before else 1)
    meta = hit["meta"]
    if pos < 0 or pos >= hit["segments"] or "char_start" not in meta:
        return ""
    row = db.execute(
        "SELECT text,meta FROM chunks WHERE doc=? AND pos=? AND page IS ? AND start IS ? AND end IS ?",
        (hit["document_id"], pos, hit["page"], hit["start"], hit["end"]),
    ).fetchone()
    if row is None:
        return ""
    other = json.loads(row["meta"])
    grouping = ("kind", "block", "sheet", "row_start", "row_end", "cue_index", "voice")
    if "char_start" not in other or any(meta.get(k) != other.get(k) for k in grouping):
        return ""
    start, stop = meta["char_start"], meta["char_end"]
    a, b = other["char_start"], other["char_end"]
    if before and a < start <= b:
        return row["text"][max(0, start - a - 2) : start - a]
    if not before and a <= stop < b:
        return row["text"][stop - a : min(stop + 2, b) - a]
    return ""


def lookup(kb: KnowledgeBase, who: Principal, request: LookupRequest) -> dict:
    """FTS narrows the authorized text candidates. Check spelling and boundaries in the source."""
    with kb.connection() as db:
        return _lookup_rows(db, who, request)


def _lookup_rows(db, who: Principal, request: LookupRequest) -> dict:
    where, args = _where(who, request)
    # FTS5 stemming and tokenization alone conflate e.g. AB-7, AB.7 and AB-7/1.
    # Match a complete identifier even when a Chinese label touches its left edge.
    alnum = "[a-zA-Z0-9]"
    join = "[-_./]"
    exact = re.compile(
        rf"(?<!{alnum})(?<!{alnum}{join}){re.escape(request.code)}(?!{alnum}|{join}{alnum})",
        re.ASCII | re.IGNORECASE,
    )
    words = " ".join(re.split(r"[._/-]", request.code))
    rows = []
    candidates = db.execute(
        f"""SELECT {FIELDS} FROM words JOIN chunks c ON words.rowid=c.seq
        JOIN documents d ON d.id=c.doc WHERE words MATCH ? AND {where}
        ORDER BY words.rowid DESC LIMIT ?""",
        [f'body : "{words}"', *args, _CANDIDATES + 1],
    )
    for n, row in enumerate(candidates):
        if n >= _CANDIDATES:
            return {"hits": rows, "truncated": True}
        text = row["text"]
        match = exact.search(text)
        if match is None:
            continue
        hit = {**hit_view(row), "segments": row["segments"]}
        offset = 0
        if match.start() < 2 or match.end() + 2 > len(text):
            prefix = _edge(db, hit, before=True)
            suffix = _edge(db, hit, before=False)
            offset = len(prefix)
            match = exact.search(prefix + text + suffix, offset)
            if match is None or match.end() > offset + len(text):
                continue
        if len(rows) == request.limit:
            return {"hits": rows, "truncated": True}
        left = max(0, min(match.start() - offset - 80, len(text) - 320))
        meta = hit["meta"]
        native = (
            hit["modality"] in ("text", "pdf")
            and "char_start" in meta
            and match.end() - offset <= meta["char_end"] - meta["char_start"]
        )
        citation = _cite(hit, left, min(left + 320, len(text)))
        rows.append(
            {
                **citation,
                "code": match.group(),
                "code_start": match.start() - offset,
                "code_end": match.end() - offset,
                "match_source": "native" if native else "derived",
            }
        )
    return {"hits": rows, "truncated": False}


def _current(kb: KnowledgeBase, who: Principal, request: ReviewRequest) -> list[dict]:
    """Resolve the entire selection in one read snapshot, without identifying unavailable IDs."""
    with kb.connection() as db:
        return _selected_rows(db, who, request)


def _selected_rows(db, who: Principal, request: ReviewRequest) -> list[dict]:
    where, args = _where(who, request)
    placeholders = ",".join("?" for _ in request.evidence_ids)
    hits = {
        r["id"]: {**hit_view(r), "segments": r["segments"]}
        for r in db.execute(
            f"SELECT {FIELDS} FROM {JOIN} WHERE {where} AND c.id IN ({placeholders})",
            [*args, *request.evidence_ids],
        )
    }
    if len(hits) != len(request.evidence_ids):
        raise KeyError("Evidence unavailable")
    if request.field is not None:
        for hit in hits.values():
            hit["_before"] = _edge(db, hit, before=True)
            hit["_after"] = _edge(db, hit, before=False)
    return [hits[i] for i in request.evidence_ids]


def _result(status, citations, missing, answer=""):
    return {"status": status, "answer": answer, "citations": citations, "missing_ids": missing}


def _lines(hit: dict):
    """Only native document text can support an exact field. Skip incomplete edge lines."""
    if hit["modality"] not in ("text", "pdf"):
        return
    meta = hit["meta"]
    text = hit["text"]
    # Text readers keep the original body first. Never treat appended captions as fields.
    if "char_start" not in meta or "char_end" not in meta:
        return
    native = meta["char_end"] - meta["char_start"]
    if not 0 < native <= len(text):
        return
    text = text[:native]
    left = 0
    for line in text.splitlines(keepends=True):
        end = left + len(line)
        if not (
            left == 0 and hit["_before"] and not hit["_before"].endswith(("\n", "\r"))
        ) and not (
            end == len(text) and hit["_after"] and not hit["_after"].startswith(("\r", "\n"))
        ):
            yield left, line.rstrip("\r\n")
        left = end


def _check_fields(kb, who: Principal, hits: list[dict], request: ReviewRequest) -> dict:
    assert request.field is not None
    citations = []
    missing = []
    values = set()
    for hit in hits:
        found = {}
        applicability = RecordScope(hit["tags"], request.required_tags)
        matches, incomplete = fields_for_record(
            _lines(hit), request.field, request.code, scope=applicability
        )
        for line, value, anchor in matches:
            if value not in found:
                citation = _cite(hit, line.start, line.end)
                if request.code is not None and anchor:
                    citation.update(code=anchor.text, code_start=anchor.start, code_end=anchor.end)
                    if detail := applicability.citation_for(anchor):
                        citation["scope"] = detail
                found[value] = {**citation, "value": value}
                if len(found) == _FIELDS_PER_HIT:
                    break
        if request.code is not None and not matches and incomplete and hit["modality"] == "pdf":
            from .pdf_tables import pdf_table_field

            cell = pdf_table_field(
                kb,
                who,
                hit,
                code=request.code,
                field=request.field,
                required_tags=request.required_tags,
            )
            if cell is not None:
                found[cell["value"]] = {**_cite(hit), **cell}
                incomplete = False
        if incomplete:
            missing.append(hit["id"])
        values.update(found)
        citations.extend(found.values())
    if len(values) > 1:
        status = "conflict"
    elif missing or not values:
        status = "insufficient"
    elif request.expected is None:
        status = "consistent"
    else:
        status = "matched" if request.expected in values else "mismatch"
    return _result(status, citations, missing)


def review_evidence(
    kb: KnowledgeBase, who: Principal, request: ReviewRequest, *, agent: bool = False
) -> dict:
    """Compare literal field values, or explicitly ask the configured reviewer to inspect media."""
    hits = _current(kb, who, request)
    if request.field is not None:
        return _check_fields(kb, who, hits, request)
    if agent and os.getenv("OMNIMIND_AGENT_MEDIA_REVIEW") != "1":
        raise PermissionError("Media review is disabled for agents")
    if any(h["modality"] not in ("pdf", "image", "audio", "video") for h in hits):
        raise ValueError("Select only media evidence for a media question")
    from .perception import perceive

    ids = request.evidence_ids
    selection = {"evidence_id": ids[0]} if len(ids) == 1 else {"evidence_ids": ids}
    if request.require_channels is not None:
        selection["require_channels"] = request.require_channels
    response = perceive(kb, who, request.question, collection=request.collection, **selection)
    # A document may have been replaced during the provider call.
    latest = {hit["id"]: hit for hit in _current(kb, who, request)}
    if not response["grounded"] or {hit["id"] for hit in response["citations"]} != set(ids):
        return _result("insufficient", [], ids)
    citations = [
        {**_cite(latest[hit["id"]]), "reviewed": hit["meta"]["reviewed"]}
        for hit in response["citations"]
    ]
    return _result("observed", citations, [], response["answer"])
