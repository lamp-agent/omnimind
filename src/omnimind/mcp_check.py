"""Verify the local MCP transport and its read grant against a shared library."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

from . import __version__

# Diagnostics can travel in deployment logs. Never include the origin, credentials,
# query, returned content, upstream exceptions or subprocess stderr in the report.
_HINTS = {
    "configuration": "Check the four OMNIMIND_MCP settings, requested collection and code.",
    "startup": "Check the local installation and the read-only token format.",
    "tools": "Check the bridge version and its read-only tool list.",
    "collections": "Check connectivity, the read grant, tenant and exact set of collections.",
    "collection": "Check that the selected collection contains current documents.",
    "lookup": "Check the code, scope and expected reference among the first ten matches.",
    "evidence": "Check that the reference is readable and the revision is still current.",
    "shutdown": "Check whether the local MCP process can stop normally.",
}


async def _invoke(client, tool, **arguments):
    result = await client.call_tool(tool, arguments)
    if result.isError or not isinstance(result.structuredContent, dict):
        raise ValueError
    return result.structuredContent


async def _probe(report: dict, env: dict, who, collection, lookup, expected) -> None:
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from .mcp_server import _TOOLS

    # Use this installation, even when the host has multiple OmniMind versions.
    # -P keeps the caller's working directory out of the child import path.
    params = StdioServerParameters(
        command=sys.executable,
        args=["-P", "-B", "-m", "omnimind.mcp_server"],
        env={**env, "PYTHONPATH": str(Path(__file__).resolve().parents[1]), "PYTHONUTF8": "1"},
    )
    with open(os.devnull, "w") as sink:
        async with (
            asyncio.timeout(90),
            stdio_client(params, errlog=sink) as (read, write),
            ClientSession(read, write) as client,
        ):
            info = (await client.initialize()).serverInfo
            report["stage"] = "tools"
            tools = (await client.list_tools()).tools
            if (
                info.name != "omnimind"
                or info.version != __version__
                or len(tools) != len(_TOOLS)
                or {t.name for t in tools} != set(_TOOLS)
                or not all(t.annotations and t.annotations.readOnlyHint is True for t in tools)
            ):
                raise ValueError
            report["tools"] = len(tools)

            report["stage"] = "collections"
            rows = (await _invoke(client, "kb_collections"))["collections"]
            names = {r["name"] for r in rows}
            if (
                not isinstance(rows, list)
                or len(rows) != len(names)
                or not names <= who.collections
            ):
                raise ValueError
            report["collections"] = len(names)
            if collection is not None and collection not in names:
                report["stage"] = "collection"
                raise ValueError

            if lookup is not None:
                report["stage"] = "lookup"
                found = await _invoke(client, "kb_lookup", **lookup)
                match = next(
                    (
                        h
                        for h in found["hits"][:10]
                        if expected is None or h["evidence_id"] == expected
                    ),
                    None,
                )
                if (
                    match is None
                    or match["collection"] not in names
                    or (collection is not None and collection != match["collection"])
                ):
                    raise ValueError
                report["stage"] = "evidence"
                item = await _invoke(client, "kb_evidence", evidence_id=match["evidence_id"])
                if (
                    item["id"] != match["evidence_id"]
                    or item["is_current"] is not True
                    or any(item[k] != match[k] for k in ("document_id", "collection", "version"))
                ):
                    raise ValueError
                report["citation"] = True
            report["stage"] = "shutdown"


def check_bridge(code: str | None, collection: str | None, expected: str | None) -> dict:
    """Start a fresh stdio bridge with only its explicit remote settings."""
    from .evidence_review import LookupRequest
    from .mcp_remote import _endpoint
    from .mcp_server import configured_principal

    report = dict(ok=False, stage="configuration", version=__version__, citation=False)
    try:
        env = {
            "OMNIMIND_MCP_" + k: os.environ["OMNIMIND_MCP_" + k]
            for k in ("URL", "TENANT", "COLLECTIONS", "TOKEN")
        }
        _endpoint(env["OMNIMIND_MCP_URL"])
        who = configured_principal()
        if not env["OMNIMIND_MCP_TOKEN"] or (
            collection is not None and collection not in who.collections
        ):
            raise ValueError
        if expected is not None and (not expected.strip() or code is None):
            raise ValueError
        lookup = None
        if code is not None:
            lookup = LookupRequest(code=code, collection=collection, limit=10).model_dump(
                exclude_none=True
            )
        report["stage"] = "startup"
        asyncio.run(_probe(report, env, who, collection, lookup, expected))
    except Exception:
        report["hint"] = _HINTS[report["stage"]]
    else:
        report.update(ok=True, stage="complete")
    return report
