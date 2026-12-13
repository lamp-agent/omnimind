"""Explicit chronological history must never act as evidence or change collection access."""

import hashlib
import json
import os

import pytest
from test_server import _client
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.followup import history_queries
from omnimind.types import Principal

EDITOR = Principal("local", frozenset({"*"}), True)
READER = Principal("local", frozenset({"visit"}))


@pytest.fixture
def library(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    root = tmp_path / "kb"
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    kb = KnowledgeBase(root)
    for n, gallery in enumerate(("Maple", "Orchid", "Lime", "Plum", "Oak", "Bamboo", "Lily")):
        path = tmp_path / f"{n}.txt"
        path.write_text(f"{gallery} gallery opens at {n + 8}:00.", encoding="utf-8")
        kb.ingest(EDITOR, path, "visit")
    secret = tmp_path / "staff.txt"
    secret.write_text("Orchid Maple gallery opens by appointment only.", encoding="utf-8")
    kb.ingest(EDITOR, secret, "staff")
    kb.ingest(Principal("other", frozenset({"*"}), True), secret, "visit")
    return kb


@pytest.mark.parametrize(
    "prior",
    [None, [], [None], [0], ["a"] * 4, "hi", ["fine", "  "], ["b" * 2047], ("abc",)],
)
def test_invalid_questions(prior):
    with pytest.raises(ValueError):
        history_queries("q", prior)


def test_newest_first_and_codepoint_budget():
    assert history_queries(" 现在 ", [" 一 ", "二", "三 "]) == ("现在", "现在\n三\n二\n一")
    assert len(history_queries("q", ["海" * 2046])[1]) == 2048
    with pytest.raises(ValueError):
        history_queries(" ", ["x"])


@pytest.mark.parametrize("limit", [1, 2, 3, 5, 10])
def test_explicit_history_retains_current_leaders(library, limit, monkeypatch):
    kb = library
    q = "When does the gallery open?"
    prior = ["Orchid", "Maple"]
    first = kb.search(READER, q, limit=limit)
    second = kb.search(READER, q + "\nMaple\nOrchid", limit=limit) if limit > 2 else []
    calls = []
    encode = kb.encode

    def spy(parts):
        calls.extend(part.text for part in parts)
        return encode(parts)

    monkeypatch.setattr(kb, "encode", spy)
    results = kb.search_history(READER, q, prior_questions=prior, limit=limit)
    assert calls == [q] + ([q + "\nMaple\nOrchid"] if limit > 2 else [])
    assert prior == ["Orchid", "Maple"]
    a = [h["id"] for h in first]
    b = [h["id"] for h in second]
    expected = list(dict.fromkeys(a[:2] + b + a))[:limit]
    assert expected and [h["id"] for h in results] == expected
    for h in results:
        assert h["collection"] == "visit" and "appointment" not in h["text"]
        key = h["id"]
        assert h["scores"]["question_rank"] == (a.index(key) + 1 if key in a else None)
        assert h["scores"]["history_rank"] == (b.index(key) + 1 if key in b else None)
    assert not any("question_rank" in h["scores"] for h in first)
    with pytest.raises(PermissionError):
        kb.search_history(READER, q, prior_questions=prior, collection="staff")


def test_snapshot_stays_on_old_revision_between_searches(library, tmp_path, monkeypatch):
    kb = library
    initial = kb._retriever.search
    seen = []

    def revise(*args, **opts):
        hits = initial(*args, **opts)
        seen.append((opts["snapshot"], hits))
        if len(seen) == 1:
            path = tmp_path / "0.txt"
            path.write_text("Maple gallery opens at 19:00.", encoding="utf-8")
            kb.ingest(EDITOR, path, "visit")
        return hits

    monkeypatch.setattr(kb._retriever, "search", revise)
    hits = kb.search_history(READER, "Maple gallery", prior_questions=["Maple"], limit=10)
    assert len(seen) == 2 and seen[0][0] is seen[1][0]
    assert any("8:00" in h["text"] for h in hits)
    assert all(h["version"] == 1 for _, batch in seen for h in batch)
    monkeypatch.setattr(kb._retriever, "search", initial)
    live = kb.search_history(READER, "Maple gallery", prior_questions=["Maple"], limit=10)
    assert any(h["version"] == 2 and "19:00" in h["text"] for h in live)


@pytest.mark.asyncio
async def test_history_separate_from_answer_and_other_search_scopes(library, monkeypatch, tmp_path):
    token = "test-reader"
    policy = tmp_path / "grants.json"
    record = {
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "tenant": "local",
        "collections": ["visit"],
        "subject": "visitor",
        "write": False,
    }
    policy.write_text(json.dumps({"tokens": [record]}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(policy))
    request = {
        "query": "Opening hours?",
        "prior_questions": ["Orchid", "Maple"],
        "collection": "visit",
    }
    route = "/api/search/history"
    async with _client(library) as client:
        client.headers["Authorization"] = "Bearer " + token
        hits = (await client.post(route, json=request)).raise_for_status().json()
        assert hits and all(
            "history_rank" in h["scores"] and h["collection"] == "visit" for h in hits
        )
        for extra in [
            {"limit": True},
            {"limit": 0},
            {"limit": 11},
            {"query": ""},
            {"prior_questions": None},
            {"prior_questions": []},
            {"prior_questions": [1]},
            {"prior_questions": ["x" * 2048]},
            {"context_ids": [hits[0]["id"]]},
            {"include_other_sources": False},
            {"modalities": ["text"]},
            {"as_of": None},
        ]:
            response = await client.post(route, json={**request, **extra})
            assert response.status_code == 422
        for endpoint in ["/api/search", "/api/answer", "/api/search/sources"]:
            assert (await client.post(endpoint, json=request)).status_code == 422
        assert (await client.post(route, json={"query": "Maple"})).status_code == 422
        record["collections"] = ["staff"]
        policy.write_text(json.dumps({"tokens": [record]}))
        assert (await client.post(route, json=request)).status_code == 403


def test_chronological_cli(library):
    query = "Opening hours?"
    arguments = ["search-history", query, "--prior", "Orchid", "--prior", "Maple", "-c", "visit"]
    actual = CliRunner().invoke(app, arguments)
    assert actual.exit_code == 0, actual.exception
    hits = library.search_history(READER, query, prior_questions=["Orchid", "Maple"])
    assert [h["id"] for h in json.loads(actual.stdout)] == [h["id"] for h in hits]
    assert CliRunner().invoke(app, ["search-history", query]).exit_code != 0
