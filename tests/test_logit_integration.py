"""Exercise local reranker reuse through live catalog reads and scoped follow-ups."""

import os
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from threading import Barrier

import pytest

from omnimind import rerank
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

READER = Principal("shop", frozenset({"manuals"}), subject="alex")
EDITOR = Principal("shop", frozenset({"*"}), write=True, subject="editor")


class CountingModel:
    generation = "fixture-v1"

    def __init__(self):
        self.calls = []

    def score(self, query, documents):
        self.calls.append((query, tuple(documents)))
        return [20.0 if "priority" in doc else -20.0 for doc in documents]


def _publish(kb, path, text, collection="manuals"):
    path.write_text(text, encoding="utf8")
    return kb.ingest(EDITOR, path, collection)


@pytest.fixture
def library(monkeypatch, tmp_path, request):
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path / "model"))
    if capacity := getattr(request, "param", "16"):
        monkeypatch.setenv("OMNIMIND_RERANK_CACHE_ENTRIES", capacity)
    model = CountingModel()
    monkeypatch.setattr(rerank, "_load_model", lambda _, tokens: model)
    with closing(KnowledgeBase(tmp_path / "db")) as kb:
        _publish(kb, tmp_path / "parts.txt", "gear dimensions")
        _publish(kb, tmp_path / "service.txt", "gear maintenance")
        _publish(kb, tmp_path / "notice.txt", "gear priority recall")
        yield kb, model


@pytest.mark.parametrize(("library", "calls"), [(None, 2), ("16", 1)], indirect=["library"])
def test_reuse_requires_opt_in_even_with_a_configured_model(library, calls):
    kb, model = library
    (first,) = kb.search(READER, "gear", limit=1)
    assert first["text"] == "gear priority recall"
    assert kb.search(READER, "gear", limit=1) == [first]
    assert len(model.calls) == calls


def test_concurrent_identical_searches_share_a_cold_inference(library, monkeypatch):
    kb, model = library
    ready = Barrier(3, timeout=15)
    rank = rerank.rerank

    def together(*args, **kwargs):
        # All readers have selected candidates before any reader can warm the cache.
        ready.wait()
        return rank(*args, **kwargs)

    monkeypatch.setattr(rerank, "rerank", together)
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(lambda _: kb.search(READER, "gear"), range(3)))
    assert len(model.calls) == 1 and len(results[0]) == 3
    assert results[0] == results[1] == results[2]


def test_same_documents_do_not_share_inference_across_grants(library, tmp_path):
    kb, model = library
    _publish(kb, tmp_path / "staff.txt", "gear procurement", "staff")
    broader = replace(READER, collections=frozenset({"manuals", "staff"}))
    for who in (READER, replace(READER, subject="pat"), broader):
        for _ in range(2):
            assert len(kb.search(who, "gear", collection="manuals")) == 3
    assert len(model.calls) == 3 and len(set(model.calls)) == 1
    assert len(kb.search(broader, "gear")) == 4
    assert {hit["collection"] for hit in kb.search(READER, "gear")} == {"manuals"}
    assert all("procurement" not in doc for doc in model.calls[-1][1])
    with pytest.raises(PermissionError):
        kb.search(READER, "gear", collection="staff")
    assert not kb.search(replace(READER, tenant="another"), "gear")
    assert len(model.calls) == 5


def test_history_and_selected_sources_bypass_warm_standalone_inputs(library):
    kb, model = library
    hits = kb.search(READER, "gear")
    at = max(hit["created_at"] for hit in hits)
    selected = [hit["id"] for hit in hits[:2]]
    for _ in range(2):
        assert kb.search(READER, "gear", as_of=at) == hits
        kb.search_history(READER, "gear", prior_questions=["recall"])
        kb.search_sources(READER, "gear", context_ids=selected, include_other_sources=True)
    # Each pass scores as-of, current, expanded history, selected sources and wider scope.
    assert [q for q, _ in model.calls] == ["gear"] + [
        "gear",
        "gear",
        "gear\nrecall",
        "gear",
        "gear",
    ] * 2
    assert [len(docs) for _, docs in model.calls] == [3] + [3, 3, 3, 2, 3] * 2
    assert kb.search(READER, "gear") == hits and len(model.calls) == 11


def test_warmed_reader_tracks_revisions_and_deletions_from_another_writer(library, tmp_path):
    kb, model = library
    old, *stable = kb.search(READER, "gear")
    assert kb.search(READER, "gear")[0]["id"] == old["id"]
    with closing(KnowledgeBase(kb.root)) as writer:
        doc = _publish(writer, tmp_path / "notice.txt", "gear priority replacement")
        current = kb.search(READER, "gear")
        assert current[0]["document_id"] == doc["id"] and current[0]["version"] == 2
        assert current[0]["text"] == "gear priority replacement"
        assert old["id"] not in {hit["id"] for hit in current}
        writer.delete(EDITOR, doc["id"])
    remaining = {hit["id"] for hit in stable}
    for _ in range(2):
        assert {hit["id"] for hit in kb.search(READER, "gear")} == remaining
    assert [len(docs) for _, docs in model.calls] == [3, 3, 2]
