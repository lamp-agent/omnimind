"""Authenticated worker-local admission and result metrics without content logging."""

import asyncio
import hashlib
import json
import os
import threading
from contextlib import closing

import httpx
import pytest

from omnimind import activity
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal


def bearer(token="research-client"):
    return {"authorization": "Bearer " + token}


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    grants = []
    for token, tenant, subject, read, write in (
        ("research-client", "company", "first", ["manuals"], False),
        ("second-client", "company", "second", ["manuals"], False),
        ("another-team", "company", "first", ["different"], False),
        ("another-company", "private", "first", ["manuals"], False),
        ("owner-client", "company", "first", ["manuals"], True),
    ):
        grants.append(
            dict(
                sha256=hashlib.sha256(token.encode()).hexdigest(),
                tenant=tenant,
                subject=subject,
                collections=read,
                write=write,
            )
        )
    acl = tmp_path / "access.json"
    acl.write_text(json.dumps({"tokens": grants}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(acl))
    with closing(KnowledgeBase(tmp_path / "kb")) as kb:
        owner = Principal("company", frozenset({"manuals"}), True)
        file = tmp_path / "private-manual.txt"
        file.write_text("故障码: E17\n处理办法: 修订操作手册", encoding="utf8")
        doc = kb.ingest(owner, file, "manuals", tags=["Model-X", "v2"])
        yield kb, kb.segments(owner, doc["id"])[0]["id"]


def client(kb):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(kb)),
        base_url="http://127.0.0.1",
        headers=bearer(),
    )


@pytest.mark.asyncio
async def test_scope_meter_and_redacted_trace(library, monkeypatch, capsys):
    kb, evidence = library
    monkeypatch.setenv("OMNIMIND_AUDIT", "1")
    async with client(kb) as c:
        r = await c.post("/api/lookup", json={"code": "E17"})
        assert r.status_code == 200
        request_id = r.headers["X-OmniMind-Request-Id"]
        assert len(request_id) == 32
        assert (await c.post("/api/lookup", json={"code": "E170"})).status_code == 200
        assert (await c.post("/api/lookup", json={"code": "?"})).status_code == 422
        assert (
            await c.get("/api/evidence/" + evidence + "?debug=private-input")
        ).status_code == 200
        mcp = {
            "name": "kb_lookup",
            "tenant": "company",
            "collections": ["manuals"],
            "arguments": {"code": "E17"},
        }
        assert (await c.post("/api/mcp/tools", json=mcp)).status_code == 200
        assert (await c.get("/api/usage", headers=bearer("missing"))).status_code == 401
        for token in ("second-client", "another-team", "another-company", "owner-client"):
            assert (await c.get("/api/usage", headers=bearer(token))).json()["operations"] == {}
        usage = (await c.get("/api/usage")).json()
        assert usage == (await c.get("/api/usage")).json()
        assert usage["active"] == 0
        ops = usage["operations"]
        summary = ops["POST /api/lookup"]
        assert summary["calls"] == 3 and summary["errors"] == 1
        assert summary["hits"] == 1 and summary["evaluated"] == 2 and summary["hit_rate"] == 0.5
        assert 0 <= summary["p50_ms"] <= summary["p95_ms"]
        assert ops["mcp.kb_lookup"]["hits"] == 1
        assert ops["GET /api/evidence/{evidence_id}"]["calls"] == 1

    raw = capsys.readouterr().err
    events = [
        json.loads(line)
        for line in raw.splitlines()
        if line.startswith('{"event":"omnimind.request"')
    ]
    assert len(events) == 5 and len({x["scope"] for x in events}) == 1
    assert events[0]["request_id"] == request_id
    assert events[0]["references"] == events[3]["references"] == events[4]["references"]
    assert len(events[0]["references"]) == 1
    record = json.dumps(events, ensure_ascii=False)
    for marker in [
        "research-client",
        "private-input",
        "company",
        "manuals",
        "first",
        evidence,
        "E17",
        "private-manual",
        "修订操作手册",
    ]:
        assert marker not in record


@pytest.mark.asyncio
async def test_rolling_limit_and_polling(library, monkeypatch):
    kb, _ = library
    now = [100.125]
    monkeypatch.setattr(activity, "monotonic", lambda: now[0])
    monkeypatch.setenv("OMNIMIND_REQUESTS_PER_MINUTE", "2")
    async with client(kb) as c:
        r = await c.get("/api/collections")
        assert r.status_code == 200
        assert (await c.get("/api/collections")).status_code == 200
        denied = await c.get("/api/collections")
        assert denied.status_code == 429 and denied.headers["retry-after"] == "61"
        assert (await c.get("/api/collections", headers=bearer("second-client"))).status_code == 200
        assert (await c.get("/api/usage")).json()["operations"]["GET unknown"]["limited"] == 1
        now[0] += 59.999
        assert (await c.get("/api/collections")).status_code == 429
        now[0] += 1
        assert (await c.get("/api/collections")).status_code == 200
    async with client(kb) as c:
        assert (await c.get("/api/usage")).json()["operations"] == {}


@pytest.mark.asyncio
async def test_active_call_does_not_block_other_scopes_or_leak_slots(library, monkeypatch):
    kb, _ = library
    monkeypatch.setenv("OMNIMIND_MAX_INFLIGHT", "1")
    entered, release = threading.Event(), threading.Event()

    def work(who, *args, **kwargs):
        entered.set()
        if not release.wait(15):
            raise AssertionError("Timed out waiting for the test client")
        raise RuntimeError("model unavailable")

    monkeypatch.setattr(kb, "search", work)
    async with client(kb) as c:
        waiting = asyncio.create_task(c.post("/api/search", json={"query": "paper"}))
        try:
            assert await asyncio.to_thread(entered.wait, 15)
            assert (await c.get("/api/usage")).json()["active"] == 1
            assert (await c.get("/api/collections")).status_code == 429
            assert (
                await c.get("/api/collections", headers=bearer("second-client"))
            ).status_code == 200
        finally:
            release.set()
        assert (await waiting).status_code == 503
        assert (await c.get("/api/usage")).json()["active"] == 0
        assert (await c.get("/api/collections")).status_code == 200


def test_many_scopes_retire_only_after_the_window(monkeypatch):
    monkeypatch.setattr(activity, "_MAX_SCOPES", 2)
    now = [100.0]
    monkeypatch.setattr(activity, "monotonic", lambda: now[0])
    usage = activity.Usage()
    first, _ = usage.enter("one")
    second, _ = usage.enter("two")
    second.active -= 1
    assert usage.enter("three") == (None, 1)
    now[0] += 61
    assert usage.enter("three")[1] == 0
    assert list(usage.buckets) == ["one", "three"]
    assert first.active == 1


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("AUDIT", "yes"),
        ("REQUESTS_PER_MINUTE", "-2"),
        ("REQUESTS_PER_MINUTE", "60001"),
        ("MAX_INFLIGHT", "4097"),
        ("MAX_INFLIGHT", "1.5"),
    ],
)
def test_bad_settings_stop_startup(monkeypatch, key, value):
    monkeypatch.setenv("OMNIMIND_" + key, value)
    with pytest.raises(ValueError, match=key):
        activity.Usage()
