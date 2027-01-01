"""A fixed, authenticated HTTP bridge for the local MCP stdio client.

This module deliberately evaluates the FastAPI dependency annotation at route creation.
"""

import ipaddress
import json
import os
import re
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .activity import observed
from .types import Principal


class _Call(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    tenant: str = Field(min_length=1, max_length=256)
    collections: list[str] = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=64)
    arguments: dict


def bridge_router(kb, who_type) -> APIRouter:
    """Consume the same verified principal as the other API routes."""
    router = APIRouter()

    @router.post("/mcp/tools")
    def call(body: _Call, who: who_type):
        """Dispatch the same read-only tools and citation limits as the embedded client."""
        from .mcp_server import _TOOLS, _check_grant, _invoke

        if (
            who.write
            or who.tenant != body.tenant
            or who.collections != frozenset(body.collections)
            or "*" in who.collections
        ):
            raise PermissionError
        try:
            _check_grant(who)
        except ValueError:
            raise PermissionError from None
        try:
            args = _TOOLS[body.name][0].model_validate(body.arguments)
        except (KeyError, ValidationError):
            raise HTTPException(422, "Invalid MCP tool or arguments") from None
        blocks, result = _invoke(kb, who, args)
        return {
            "result": observed(result, tool=body.name),
            "blocks": [block.model_dump(mode="json", by_alias=True) for block in blocks],
        }

    return router


def _endpoint(value: str) -> str:
    """Accept one clean origin. Only IP loopback or localhost can use plain HTTP."""
    message = "OMNIMIND_MCP_URL must be an HTTPS origin or loopback HTTP origin."
    if not value or re.search(r"[\s\\?#%@\x00-\x1f]", value):
        raise ValueError(message)
    try:
        parsed = urlsplit(value)
        host, port = parsed.hostname, parsed.port
    except ValueError:
        raise ValueError(message) from None
    if not host or parsed.path not in {"", "/"} or port == 0:
        raise ValueError(message)
    if parsed.scheme == "http":
        if host == "localhost":
            host = "127.0.0.1"
        try:
            local = ipaddress.ip_address(host).is_loopback
        except ValueError:
            local = False
        if not local:
            raise ValueError(message)
    elif parsed.scheme != "https":
        raise ValueError(message)
    authority = f"[{host}]" if ":" in host else host
    if port is not None:
        authority += f":{port}"
    return f"{parsed.scheme}://{authority}/api/mcp/tools"


class Remote:
    """Keep a single HTTP client for the stdio session. Never forward redirects."""

    def __init__(self, origin: str):
        self.endpoint = _endpoint(origin)
        token = os.environ.get("OMNIMIND_MCP_TOKEN", "")
        if not re.fullmatch(r"[!-~]{1,4096}", token) or "," in token:
            raise ValueError("Set OMNIMIND_MCP_TOKEN to a dedicated read-only grant.")
        self.client = httpx.Client(
            headers={"Authorization": f"Bearer {token}", "Accept-Encoding": "identity"},
            timeout=httpx.Timeout(180, connect=10),
            follow_redirects=False,
            trust_env=False,
        )

    def close(self):
        self.client.close()

    def invoke(self, who: Principal, name: str, args: BaseModel) -> tuple[list, dict]:
        from mcp import types

        # Preserve the caller's selection of field review or media review.
        arguments = args.model_dump(exclude_unset=name in {"kb_lookup", "kb_review"})
        # Older bridges reject unknown fields, even an explicit default.
        if name == "kb_search":
            if arguments.get("group_by") == "evidence":
                del arguments["group_by"]
            if arguments.get("include_other_sources") is False:
                arguments.pop("include_other_sources")
            for field in ("attachment_limit", "context_ids", "prior_questions"):
                if arguments.get(field) is None:
                    arguments.pop(field, None)
            if (
                "attachment_limit" in arguments
                or "context_ids" in arguments
                or "prior_questions" in arguments
                or arguments.get("group_by") == "page"
            ):
                # Text-only searches reject media filters, even null defaults.
                arguments.pop("modalities", None)
        if name == "kb_search_moments" and arguments.get("min_query_score") is None:
            arguments.pop("min_query_score", None)
        if name == "kb_quotes" and arguments.get("voice") is None:
            arguments.pop("voice", None)
        payload = {
            "tenant": who.tenant,
            "collections": sorted(who.collections),
            "name": name,
            "arguments": arguments,
        }
        with self.client.stream("POST", self.endpoint, json=payload) as response:
            if response.status_code in {401, 403, 404}:
                raise PermissionError
            if response.status_code in {413, 422}:
                raise ValueError
            if (
                response.status_code != 200
                or response.headers.get("content-encoding", "identity") != "identity"
            ):
                raise RuntimeError("Unexpected response from OmniMind")
            raw = bytearray()
            for block in response.iter_raw(chunk_size=65536):
                raw.extend(block)
                if len(raw) > 2 * 1024**2:
                    raise RuntimeError("Oversized response")
        body = json.loads(raw)
        result, blocks = body["result"], body["blocks"]
        if not isinstance(result, dict) or not isinstance(blocks, list) or len(blocks) > 1:
            raise RuntimeError("Malformed response")
        media = []
        for block in blocks:
            kind = {"image": types.ImageContent, "audio": types.AudioContent}[block["type"]]
            media.append(kind.model_validate(block))
        return media, result
