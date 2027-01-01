"""Exercise subtitle labels through MCP and its in-process HTTP bridge."""

import asyncio
import json
from contextlib import closing
from typing import Annotated
from unittest.mock import patch

import httpx
import pytest
from fastapi import Depends, FastAPI
from mcp.shared.memory import create_connected_server_and_client_session

from omnimind.core import KnowledgeBase
from omnimind.mcp_remote import Remote, bridge_router
from omnimind.mcp_server import create_server
from omnimind.types import Principal


@pytest.fixture(params=["local", "remote"])
def quotes_server(request, tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE", raising=False)
    monkeypatch.delenv("OMNIMIND_MCP_TOKEN", raising=False)
    reader = Principal("demo", frozenset({"training"}))
    owner = Principal(reader.tenant, reader.collections, write=True)
    path = tmp_path / "lesson.vtt"
    path.write_text(
        "WEBVTT\n\n"
        "00:00:01.000 --> 00:00:02.000\n<v 林老师>Open the door.</v>\n\n"
        "00:00:03.000 --> 00:00:04.000\n<v 林老师助教>Open the door.</v>\n\n"
        "00:00:05.000 --> 00:00:06.000\nOpen the door.\n",
        encoding="utf8",
    )
    with closing(KnowledgeBase(tmp_path / "index")) as kb:
        kb.ingest(owner, path, "training")
        if request.param == "local":
            yield create_server(kb, reader), None
            return

        sent = []
        app = FastAPI()
        app.include_router(
            bridge_router(kb, Annotated[Principal, Depends(lambda: reader)]), prefix="/api"
        )
        monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "test-only")

        async def forward(req):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app)) as client:
                response = await client.post(req.url, content=req.content, headers=req.headers)
            return httpx.Response(
                response.status_code,
                headers=response.headers,
                stream=httpx.ByteStream(response.content),
            )

        def dispatch(req):
            # Remote.invoke runs on a worker thread and consumes a streaming HTTP response.
            sent.append(json.loads(req.content)["arguments"])
            return asyncio.run(forward(req))

        with httpx.Client(transport=httpx.MockTransport(dispatch)) as client:
            with patch("omnimind.mcp_remote.httpx.Client", return_value=client):
                remote = Remote("https://testserver")
            yield create_server(None, reader, remote=remote), sent


@pytest.mark.asyncio
async def test_quotes_voice(quotes_server):
    server, sent = quotes_server
    async with create_connected_server_and_client_session(server) as mcp:
        tool = next(t for t in (await mcp.list_tools()).tools if t.name == "kb_quotes")
        assert "voice" in tool.inputSchema["properties"] and "voice" in tool.description
        assert "voice" not in tool.inputSchema["required"]
        query = {"phrase": "Open the door", "collection": "training"}

        async def quotes(**options):
            result = await mcp.call_tool("kb_quotes", {**query, **options})
            assert not result.isError
            assert json.loads(result.content[0].text) == result.structuredContent
            return result.structuredContent["hits"]

        first, second, plain = await quotes()
        assert first["voice"] == "林老师" and second["voice"] == "林老师助教"
        assert "voice" not in plain and first["quote"] == query["phrase"]
        assert await quotes(voice=None) == [first, second, plain]
        assert await quotes(voice="林老师") == [first]
        assert await quotes(voice="林老师助教", channel="subtitle") == [second]
        assert await quotes(voice="林") == []
        for invalid in (
            {"voice": ""},
            {"voice": "a" * 81},
            {"voice": "林老师", "channel": "speech"},
        ):
            assert (await mcp.call_tool("kb_quotes", {**query, **invalid})).isError

        if sent is not None:
            # Older bridges reject unknown fields, including a null voice.
            assert len(sent) == 5
            assert "voice" not in sent[0] and "voice" not in sent[1]
            assert [args["voice"] for args in sent[2:]] == ["林老师", "林老师助教", "林"]
