"""Check a single live service with a desk editor and three installed MCP bridges."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import sysconfig
from contextlib import AsyncExitStack
from pathlib import Path

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

_PUBLIC = "published-manuals"
_CODE = "ALD-77"


def _require(condition: bool, message: str):
    if not condition:
        raise RuntimeError(message)


def _grant(subject, token, *, editor=False):
    return {
        "tenant": "helpdesk",
        "subject": subject,
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "collections": [_PUBLIC, "internal"] if editor else [_PUBLIC],
        "write": editor,
    }


def _publish_grants(home, grants):
    pending = home / "pending.json"
    pending.write_text(json.dumps({"tokens": grants}), encoding="utf8")
    pending.replace(home / "access.json")


async def _reader(stack, origin, token, directory):
    directory.mkdir()
    launcher = Path(sysconfig.get_path("scripts")) / (
        "omnimind-mcp.exe" if os.name == "nt" else "omnimind-mcp"
    )
    params = StdioServerParameters(
        command=str(launcher),
        cwd=directory,
        env=dict(
            PYTHONUTF8="1",
            PYTHONNOUSERSITE="1",
            PYTHONSAFEPATH="1",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            OMNIMIND_MCP_TOKEN=token,
            OMNIMIND_MCP_TENANT="helpdesk",
            OMNIMIND_MCP_COLLECTIONS=_PUBLIC,
            OMNIMIND_MCP_URL=origin,
        ),
    )
    streams = await stack.enter_async_context(stdio_client(params))
    client = await stack.enter_async_context(ClientSession(*streams))
    await client.initialize()
    tools = (await client.list_tools()).tools
    _require(
        len({t.name for t in tools}) == len(tools) == 14
        and all(t.annotations and t.annotations.readOnlyHint is True for t in tools),
        "MCP tool contract changed",
    )
    return client


async def _upload(desk, collection, hour):
    text = f"{_CODE}\nOpening time: {hour}"
    response = await desk.post(
        "/api/documents",
        data={"collection": collection, "source": "alder-hours"},
        files={"file": ("alder.txt", text.encode(), "text/plain")},
    )
    document = response.raise_for_status().json()
    result = await desk.post("/api/lookup", json={"code": _CODE, "collection": collection})
    payload = result.raise_for_status().json()
    (hit,) = payload["hits"]
    _require(
        not payload["truncated"]
        and hit["collection"] == collection
        and hit["quote"] == text
        and hit["document_id"] == document["id"],
        "The desk did not resolve the published document",
    )
    return hit


async def _lookup(client, expected):
    result = await client.call_tool("kb_lookup", {"code": _CODE})
    _require(
        not result.isError and result.structuredContent == {"truncated": False, "hits": [expected]},
        "MCP and desk lookup disagree",
    )


async def _read(client, expected, current):
    result = await client.call_tool("kb_evidence", {"evidence_id": expected["evidence_id"]})
    _require(not result.isError, "MCP could not open a shared citation")
    item = result.structuredContent
    _require(
        item["id"] == expected["evidence_id"]
        and item["text"] == expected["quote"]
        and item["version"] == expected["version"]
        and item["document_id"] == expected["document_id"]
        and item["collection"] == _PUBLIC
        and item["is_current"] is current
        and bool(item["retired_at"]) is not current,
        "MCP returned the wrong version",
    )


async def _denied(client, tool, args):
    result = await client.call_tool(tool, args)
    _require(
        result.isError
        and not result.structuredContent
        and any("Unavailable in this knowledge scope" in p.text for p in result.content),
        "Expected a scoped refusal on the same MCP connection",
    )


async def check_shared(home: Path, port: int):
    """Publish two revisions, revoke one host and pass the verified IDs to LampOS."""
    origin = f"http://127.0.0.1:{port}"
    editor = secrets.token_urlsafe()
    readers = [secrets.token_urlsafe() for _ in range(3)]
    grants = [_grant("publisher", editor, editor=True)]
    grants.extend(_grant(f"reader-{i}", token) for i, token in enumerate(readers))
    _publish_grants(home, grants)
    async with (
        asyncio.timeout(195),
        AsyncExitStack() as stack,
        httpx.AsyncClient(
            base_url=origin,
            trust_env=False,
            timeout=20,
            headers={"Authorization": f"Bearer {editor}"},
        ) as desk,
    ):
        clients = [
            await _reader(stack, origin, token, home / f"reader-{i}")
            for i, token in enumerate(readers)
        ]
        private = await _upload(desk, "internal", "08:00")
        for client in clients:
            await _denied(client, "kb_evidence", {"evidence_id": private["evidence_id"]})

        versions = []
        for version, hour in enumerate(("10:00", "11:00"), start=1):
            hit = await _upload(desk, _PUBLIC, hour)
            _require(hit["version"] == version, "Unexpected desk revision")
            await asyncio.gather(*(_lookup(c, hit) for c in clients))
            await asyncio.gather(*(_read(c, hit, True) for c in clients))
            versions.append(hit)

        previous, current = versions
        for token in readers:
            response = await desk.get("/api/usage", headers={"Authorization": f"Bearer {token}"})
            stats = response.raise_for_status().json()["operations"]
            _require(stats["mcp.kb_lookup"]["calls"] == 2, "Shared MCP usage counters")

        _publish_grants(home, grants[:-1])
        await _denied(clients[-1], "kb_lookup", {"code": _CODE})
        for hit in versions:
            await _denied(clients[-1], "kb_evidence", {"evidence_id": hit["evidence_id"]})
        for client in clients[:-1]:
            await _lookup(client, current)
            await _read(client, previous, False)
            await _read(client, current, True)
        return {
            "port": port,
            "current": current["evidence_id"],
            "previous": previous["evidence_id"],
        }
