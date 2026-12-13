"""Every follow-up must use only the selected, currently available source revisions."""

import hashlib
import json
import os
from pathlib import Path

import pytest
from reportlab.pdfgen.canvas import Canvas
from test_server import _client
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

OWNER = Principal("local", frozenset({"*"}), True)
OPERATOR = Principal("local", frozenset({"public"}))


@pytest.fixture
def desk(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    home = tmp_path / "desk"
    monkeypatch.setenv("OMNIMIND_HOME", str(home))
    kb = KnowledgeBase(home)
    pdf = tmp_path / "schedule.pdf"
    canvas = Canvas(str(pdf))
    for text in ("The Maple exhibit is in the north wing.", "Opening hours are from 10 until 18."):
        canvas.drawString(40, 660, text)
        canvas.showPage()
    canvas.save()
    doc = kb.ingest(OWNER, pdf, "public")
    hits = kb.segments(OWNER, doc["id"])
    assert len(hits) == 2
    note = tmp_path / "other.txt"
    note.write_text("Opening hours are from 9 until 15. Admission costs twenty dollars.")
    extra = kb.ingest(OWNER, note, "public")
    foreign = kb.ingest(OWNER, note, "internal")
    return kb, hits, kb.segments(OWNER, extra["id"])[0], kb.segments(OWNER, foreign["id"])[0]


@pytest.mark.parametrize("hops", ["1", "2"])
def test_select_retrieve_other_page_and_abstain(desk, monkeypatch, hops):
    kb, pages, other, _ = desk
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", hops)
    key = pages[0]["id"]
    first = kb.answer(OPERATOR, "Where is the Maple exhibit?")
    assert first["grounded"] and first["citations"][0]["id"] == key
    for seed, target in [(other, other), (pages[0], pages[1]), (other, other)]:
        result = kb.answer(OPERATOR, "Opening hours?", context_ids=[seed["id"]])
        assert result["grounded"]
        assert [x["id"] for x in result["citations"]] == [target["id"]]
        (support,) = result["supports"]
        assert target["text"][support["start"] : support["end"]] == support["quote"]
    assert kb.answer(OPERATOR, "Admission costs?", context_ids=[key, other["id"]])["grounded"]
    assert kb.answer(OPERATOR, "Admission costs?")["grounded"]
    answer = kb.answer(OPERATOR, "Admission costs?", context_ids=[key])
    assert not answer["grounded"] and not answer["citations"]


def test_cross_tenant_collection_and_current_source(desk, tmp_path):
    kb, pages, other, hidden = desk
    key = pages[0]["id"]
    query = "Opening hours?"
    for ids in ([hidden["id"]], [key, hidden["id"]], ["missing"], [key, "missing"]):
        with pytest.raises(KeyError):
            kb.answer(OPERATOR, query, context_ids=ids)
    with pytest.raises(KeyError):
        kb.answer(Principal("tenant2", frozenset({"*"})), query, context_ids=[key])
    with pytest.raises(KeyError):
        kb.answer(OWNER, query, collection="internal", context_ids=[key])
    with pytest.raises(ValueError):
        kb.answer(OWNER, query, context_ids=[key, pages[1]["id"]])
    with pytest.raises(PermissionError):
        kb.answer(OPERATOR, query, collection="internal", context_ids=[hidden["id"]])
    note = tmp_path / "other.txt"
    note.write_text("Opening hours are different.")
    kb.ingest(OWNER, note, "public")
    assert not kb.evidence(OPERATOR, other["id"])["is_current"]
    with pytest.raises(KeyError):
        kb.answer(OPERATOR, query, context_ids=[key, other["id"]])
    kb.delete(OWNER, pages[0]["document_id"])
    with pytest.raises(KeyError):
        kb.answer(OPERATOR, query, context_ids=[key])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad", [None, [], [""], [" "], ["one", "one"], ["id"] * 7, "id", ["id", 3], ["X" * 129]]
)
async def test_invalid_selection_never_falls_back(desk, bad):
    async with _client(desk[0]) as client:
        response = await client.post(
            "/api/answer", json={"query": "Opening hours?", "context_ids": bad}
        )
        assert response.status_code == 422


@pytest.mark.asyncio
async def test_api_and_independent_authorization(desk, tmp_path, monkeypatch):
    kb, pages, _, hidden = desk
    policy = tmp_path / "grants.json"
    token = "synthetic-reader"
    record = {
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "tenant": "local",
        "collections": ["public"],
        "subject": "reader",
        "write": False,
    }
    policy.write_text(json.dumps({"tokens": [record]}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(policy))
    async with _client(kb) as client:
        client.headers["Authorization"] = "Bearer " + token
        request = {
            "collection": "public",
            "query": "Opening hours?",
            "context_ids": [pages[0]["id"]],
        }
        result = (await client.post("/api/answer", json=request)).raise_for_status().json()
        assert result["grounded"] and result["citations"][0]["page"] == 2
        for invalid in ("gone", hidden["id"]):
            response = await client.post("/api/answer", json={**request, "context_ids": [invalid]})
            assert response.status_code == 404 and invalid not in response.text
        assert (await client.post("/api/search", json=request)).status_code == 422
        assert (await client.post("/api/perceive", json=request)).status_code == 422
        record["collections"] = ["internal"]
        policy.write_text(json.dumps({"tokens": [record]}))
        assert (await client.post("/api/answer", json=request)).status_code == 403
        request.pop("collection")
        assert (await client.post("/api/answer", json=request)).status_code == 404


def test_published_chat_example(desk):
    kb, _, _, _ = desk
    for file in sorted((Path(__file__).resolve().parents[1] / "examples" / "chat").glob("*.md")):
        kb.ingest(OWNER, file, "visit")
    first = kb.answer(OWNER, "松涛茶艺馆在哪里？", collection="visit")
    assert "二层北厅" in first["answer"]
    ids = [first["citations"][0]["id"]]
    second = kb.answer(OWNER, "开放时间呢？", collection="visit", context_ids=ids)
    assert "09:30" in second["answer"] and "11:00" not in second["answer"]
    q = "摄影展入场费呢？"
    assert not kb.answer(OWNER, q, collection="visit", context_ids=ids)["grounded"]
    assert "30 元" in kb.answer(OWNER, q, collection="visit")["answer"]


def test_cli_and_chinese_follow_up(desk, tmp_path):
    kb, _, _, _ = desk
    path = tmp_path / "展馆.txt"
    path.write_text("茶艺馆位于南厅。开放时间为九点。", encoding="utf-8")
    doc = kb.ingest(OWNER, path, "public")
    key = kb.segments(OWNER, doc["id"])[0]["id"]
    assert kb.answer(OPERATOR, "开放时间呢？", context_ids=[key])["grounded"]
    result = CliRunner().invoke(app, ["ask", "开放时间呢？", "--context", key])
    assert result.exit_code == 0, result.exception
    assert "九点" in json.loads(result.stdout)["answer"]
    normal = CliRunner().invoke(app, ["ask", "开放时间呢？"])
    assert normal.exit_code == 0, normal.exception


@pytest.mark.asyncio
async def test_search_previous_source_via_api_and_cli(desk):
    kb, pages, other, hidden = desk
    request = {"query": "Opening hours?", "collection": "public", "context_ids": [pages[0]["id"]]}
    async with _client(kb) as client:
        response = await client.post("/api/search/sources", json=request)
        hits = response.raise_for_status().json()
        assert hits[0]["id"] == pages[1]["id"]
        assert all(h["document_id"] == pages[0]["document_id"] for h in hits)
        for invalid in ([], [pages[0]["id"], pages[1]["id"]], None, [other["id"]] * 7):
            assert (
                await client.post("/api/search/sources", json={**request, "context_ids": invalid})
            ).status_code == 422
        for invalid in ("missing", hidden["id"]):
            assert (
                await client.post(
                    "/api/search/sources", json={**request, "context_ids": [other["id"], invalid]}
                )
            ).status_code == 404
        assert (
            await client.post("/api/search/sources", json={"query": "Opening hours?"})
        ).status_code == 422
    result = CliRunner().invoke(
        app, ["search-sources", "Opening hours?", "--context", pages[0]["id"]]
    )
    assert result.exit_code == 0, result.exception
    assert json.loads(result.stdout)[0]["id"] == pages[1]["id"]
    assert CliRunner().invoke(app, ["search-sources", "Opening hours?"]).exit_code != 0
    with pytest.raises(ValueError):
        kb.search_sources(OPERATOR, "", context_ids=[pages[0]["id"]])
    with pytest.raises(ValueError):
        kb.search_sources(OPERATOR, "Opening hours", context_ids=[pages[0]["id"]], limit=True)
    with pytest.raises(ValueError):
        kb.search_sources(OPERATOR, "Opening hours", context_ids=None)


def test_revision_change_during_read_preserves_snapshot(desk, tmp_path, monkeypatch):
    kb, _, other, _ = desk
    original = kb._retriever.search
    changed = False

    def update_then_search(*args, **kwargs):
        nonlocal changed
        assert kwargs["snapshot"].in_transaction
        if not changed:
            changed = True
            path = tmp_path / "other.txt"
            path.write_text("Opening hours are noon to midnight.")
            kb.ingest(OWNER, path, "public")
        return original(*args, **kwargs)

    monkeypatch.setattr(kb._retriever, "search", update_then_search)
    result = kb.answer(OPERATOR, "Opening hours?", context_ids=[other["id"]])
    assert result["grounded"] and result["citations"][0]["id"] == other["id"]
    assert "midnight" not in result["answer"]
    for method in (kb.answer, kb.search_sources):
        with pytest.raises(KeyError):
            method(OPERATOR, "Opening hours?", context_ids=[other["id"]])


@pytest.mark.parametrize("strategy", ["lexical", "dense", "hybrid"])
def test_all_candidates_scoped_before_ranking(desk, monkeypatch, strategy):
    from omnimind.followup import selected_sources

    kb, pages, other, _ = desk
    with selected_sources(kb, OPERATOR, None, [other["id"]]) as (view, reader):
        rows = view.search(reader, "Opening hours?", mode=strategy)
        assert rows and all(h["id"] == other["id"] for h in rows)
        assert view.related(reader, other["id"]) == []
        with pytest.raises(KeyError):
            view.segments(reader, pages[0]["document_id"])
        with pytest.raises(PermissionError):
            view.search(OPERATOR, "Opening hours?")


@pytest.mark.asyncio
async def test_user_must_choose_to_include_other_files(desk, monkeypatch):
    kb, pages, other, hidden = desk
    request = {"collection": "public", "query": "Admission costs?", "context_ids": [pages[0]["id"]]}
    original = kb.encode
    calls = []

    def encode(items):
        calls.append(tuple(s.text for s in items))
        return original(items)

    monkeypatch.setattr(kb, "encode", encode)
    async with _client(kb) as client:
        route = "/api/search/sources"
        only = (await client.post(route, json=request)).raise_for_status().json()
        assert all(
            h["document_id"] == pages[0]["document_id"] and "global_rank" not in h["scores"]
            for h in only
        )
        extended = dict(request, include_other_sources=True)
        calls.clear()
        hits = (await client.post(route, json=extended)).raise_for_status().json()
        assert calls == [("Admission costs?",)]
        assert hits[0]["id"] == other["id"]
        assert hits[0]["scores"]["global_rank"] == 1 and hits[0]["scores"]["context_rank"] is None
        assert all(h["collection"] == "public" for h in hits)
        assert len({h["id"] for h in hits}) == len(hits)
        # The constrained chat route never silently accepts the search-only option.
        assert (await client.post("/api/answer", json=extended)).status_code == 422
        calls.clear()
        for invalid in (None, 1, 0, "true", "false", []):
            assert (
                await client.post(route, json={**request, "include_other_sources": invalid})
            ).status_code == 422
        for seed in ("bad", hidden["id"]):
            mixed = dict(extended, context_ids=request["context_ids"] + [seed])
            assert (await client.post(route, json=mixed)).status_code == 404
        assert calls == []
    result = CliRunner().invoke(
        app,
        [
            "search-sources",
            "Admission costs?",
            "-c",
            "public",
            "--context",
            pages[0]["id"],
            "--include-other-sources",
        ],
    )
    assert result.exit_code == 0, result.exception
    assert json.loads(result.stdout)[0]["id"] == other["id"]
    with pytest.raises(ValueError):
        kb.search_sources(OWNER, **request, include_other_sources="false")


def test_retrieval_blend_order_preserves_ranks_and_ties():
    from omnimind.followup import blend_sources

    global_hits = [{"id": i, "scores": {"a": i}} for i in range(8)]
    restricted = [{"id": i, "scores": {"b": i}} for i in [4, 9, 10, 11]]
    result = blend_sources(global_hits, restricted, 5)
    assert [v["id"] for v in result] == [0, 4, 9, 1, 2]
    assert result[1]["scores"] == dict(b=4, global_rank=5, context_rank=1)
    assert result[2]["scores"] == dict(b=9, global_rank=None, context_rank=2)
    assert restricted[0]["scores"] == {"b": 4}
    assert global_hits[0]["scores"] == {"a": 0}
    assert len(blend_sources(global_hits, restricted, 1)) == 1
    assert len(blend_sources([], restricted, 5)) == 4
    assert len(blend_sources(global_hits, global_hits, 20)) == 8


def test_both_rankings_read_one_snapshot(desk, monkeypatch, tmp_path):
    kb, pages, other, _ = desk
    original = kb._retriever.search
    snapshots = []

    def refine(*args, **kwargs):
        hits = original(*args, **kwargs)
        snapshots.append(kwargs["snapshot"])
        if len(snapshots) == 1:
            p = tmp_path / "other.txt"
            p.write_text("Admission costs five silver coins.")
            kb.ingest(OWNER, p, "public")
        return hits

    monkeypatch.setattr(kb._retriever, "search", refine)
    hits = kb.search_sources(
        OPERATOR, "Admission costs?", context_ids=[pages[0]["id"]], include_other_sources=True
    )
    assert hits[0]["id"] == other["id"]
    assert len(snapshots) == 2 and snapshots[0] is snapshots[1]
    assert not kb.evidence(OPERATOR, hits[0]["id"])["is_current"]
