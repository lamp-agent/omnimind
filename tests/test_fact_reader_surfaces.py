"""Exercise the fact reader through public interfaces with a temporary protected catalog."""

import hashlib
import json
import os

import httpx
import pytest
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal

URL = "http://127.0.0.1:9123/v1/chat/completions"
QUESTION = "Where is the Cedar Lantern Festival held?"


@pytest.fixture
def catalog(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    grants = tmp_path / "access.json"
    tokens = [
        {
            "sha256": hashlib.sha256(f"test-{tenant}".encode()).hexdigest(),
            "tenant": tenant,
            "subject": "visitor",
            "collections": ["guides"],
            "write": False,
        }
        for tenant in ("north", "south")
    ]
    grants.write_text(json.dumps({"tokens": tokens}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(grants))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "fact")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", URL)
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "test-fact-model")
    kb = KnowledgeBase(tmp_path / "library")
    ids = {}
    # Same source name and question, different facts across authorization boundaries.
    path = tmp_path / "festival.txt"
    for tenant, collection, city in (
        ("north", "guides", "Portland"),
        ("north", "internal", "Oslo"),
        ("south", "guides", "Tallinn"),
    ):
        writer = Principal(tenant, frozenset({"*"}), True)
        path.write_text(f"📌 The Cedar Lantern Festival is held in {city}.", encoding="utf8")
        doc = kb.ingest(writer, path, collection)
        ids[city] = kb.segments(writer, doc["id"])[0]["id"]
    return kb, ids


def _provider(monkeypatch, authorized_id, candidate, *, direct=True):
    calls = []

    def request(url, query, passages, **kwargs):
        assert url == URL
        assert [part.hit["id"] for part in passages] == [authorized_id]
        assert passages[0].quote == passages[0].hit["text"]
        calls.append(query)
        if len(calls) == 1:
            assert query == QUESTION
            return json.dumps({"status": "explicit", "answer": candidate, "index": 1})
        assert len(calls) == 2
        assert json.loads(query) == {"question": QUESTION, "proposed answer": candidate}
        return json.dumps({"direct": direct})

    monkeypatch.setattr("omnimind.fact_reader._request", request)
    return calls


def _client(kb):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(kb)),
        base_url="http://127.0.0.1/api/",
        headers={"Authorization": "Bearer test-north"},
    )


@pytest.mark.asyncio
async def test_fact_answer_and_exact_evidence_respect_the_active_grant(
    catalog, monkeypatch, tmp_path
):
    kb, ids = catalog
    calls = _provider(monkeypatch, ids["Portland"], "Portland")
    async with _client(kb) as api:
        status = (await api.get("status")).raise_for_status().json()
        assert status["answer_reader"] == "fact" and status["tenant"] == "north"
        assert status["allowed_collections"] == ["guides"] and status["documents"] == 1
        assert not status["write"] and not calls
        question = {"query": QUESTION}
        result = (await api.post("answer", json=question)).raise_for_status().json()
        assert result["grounded"] and result["answer"] == "Portland [1]"
        (ref,) = result["citations"]
        assert ref["id"] == ids["Portland"] and ref["collection"] == "guides"
        path = f"evidence/{ref['id']}"
        source = (await api.get(path)).raise_for_status().json()
        assert source["text"] == ref["text"] and source["text"].startswith("📌")
        start = source["text"].index("Portland")
        assert result["supports"] == [
            {"citation": 1, "start": start, "end": start + len("Portland"), "quote": "Portland"}
        ]
        blocked = await api.post("answer", json=dict(question, collection="internal"))
        assert blocked.status_code == 403
        for forbidden in (ids["Oslo"], ids["Tallinn"]):
            assert (await api.get(f"evidence/{forbidden}")).status_code == 404
            mixed = dict(question, context_ids=[ref["id"], forbidden])
            assert (await api.post("answer", json=mixed)).status_code == 404
        (tmp_path / "access.json").write_text('{"tokens":[]}', encoding="utf8")
        assert (await api.get(path)).status_code == 401
        assert (await api.post("answer", json=question)).status_code == 401
    assert len(calls) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("candidate", "direct", "requests"), [("Portland", False, 2), ("Tallinn", True, 1)]
)
async def test_fact_answer_abstains_on_failed_check_or_absent_quote(
    catalog, monkeypatch, candidate, direct, requests
):
    kb, ids = catalog
    calls = _provider(monkeypatch, ids["Portland"], candidate, direct=direct)
    async with _client(kb) as api:
        response = await api.post("answer", json={"query": QUESTION, "collection": "guides"})
        body = response.raise_for_status().json()
        assert not body["grounded"] and body["supports"] == body["citations"] == []
        assert body["answer"] and candidate not in body["answer"]
    assert len(calls) == requests


def test_fact_cli_reopens_selected_source_in_other_tenant(catalog, monkeypatch):
    _, ids = catalog
    monkeypatch.setenv("OMNIMIND_TOKEN", "test-south")
    calls = _provider(monkeypatch, ids["Tallinn"], "Tallinn")
    runner = CliRunner()
    status = runner.invoke(app, ["status"])
    assert status.exit_code == 0, status.exception
    profile = json.loads(status.stdout)
    assert profile["tenant"] == "south" and profile["answer_reader"] == "fact"
    result = runner.invoke(app, ["ask", QUESTION, "--context", ids["Tallinn"]])
    assert result.exit_code == 0, result.exception
    body = json.loads(result.stdout)
    assert body["grounded"] and body["answer"] == "Tallinn [1]"
    assert body["citations"][0]["id"] == ids["Tallinn"] and len(calls) == 2
