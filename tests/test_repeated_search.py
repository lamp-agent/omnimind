"""Repeated exact searches may reuse scores, never authorized rows or final results."""

import os
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace

import pytest

from omnimind import retrieval
from omnimind.core import KnowledgeBase
from omnimind.storage import ReadingScope
from omnimind.types import Principal, Segment

CAPACITY = "OMNIMIND_CANDIDATE_CACHE_ENTRIES"
READER = Principal("shop", frozenset({"guides"}), subject="alex")
WRITER = replace(READER, write=True)


@pytest.fixture(autouse=True)
def calls(monkeypatch):
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv(CAPACITY, "32")
    counts = Counter()
    lock = threading.Lock()

    def watch(owner, name):
        original = getattr(owner, name)

        def count(*args, **kwargs):
            with lock:
                counts[name] += 1
            return original(*args, **kwargs)

        monkeypatch.setattr(owner, name, count)

    watch(retrieval, "_lexical")
    watch(retrieval.Retriever, "_dense")
    watch(retrieval, "_rank")
    return counts


@pytest.fixture
def kb(tmp_path):
    with closing(KnowledgeBase(tmp_path / "library")) as library:
        yield library


def publish(kb, text="Maple", *, owner=WRITER, collection="guides"):
    path = kb.root.parent / "guide.txt"
    path.write_text(text, encoding="utf8")
    return kb.ingest(owner, path, collection)


@pytest.mark.parametrize("mode", ["lexical", "dense", "hybrid"])
def test_hit_reloads_authorized_rows_and_reranks(kb, calls, monkeypatch, mode):
    publish(kb)
    connect = kb.connection
    statements = []

    @contextmanager
    def traced(*args, **kwargs):
        with connect(*args, **kwargs) as db:
            db.set_trace_callback(statements.append)
            yield db

    monkeypatch.setattr(kb, "connection", traced)
    first = kb.search(READER, "Maple", mode=mode)
    expected = deepcopy(first)
    first[0]["text"] = "changed"
    first[0]["scores"].clear()
    first[0]["meta"]["changed"] = True
    statements.clear()
    assert kb.search(READER, "Maple", mode=mode) == expected
    assert calls["_lexical"] == int(mode != "dense")
    assert calls["_dense"] == int(mode != "lexical")
    assert calls["_rank"] == 2
    assert any(
        retrieval.FIELDS in sql
        and "'shop'" in sql
        and "'guides'" in sql
        and "d.retired_at IS NULL" in sql
        for sql in statements
    )


@pytest.mark.parametrize("disabled", ["default", "capacity", "ttl"])
def test_off_unless_enabled(tmp_path, monkeypatch, calls, disabled):
    if disabled == "default":
        monkeypatch.delenv(CAPACITY)
    else:
        monkeypatch.setenv(CAPACITY if disabled == "capacity" else "OMNIMIND_QUERY_CACHE_TTL", "0")
    with closing(KnowledgeBase(tmp_path / "library")) as library:
        publish(library)
        for _ in range(2):
            assert library.search(READER, "Maple")
    assert calls["_lexical"] == calls["_dense"] == 2


def test_other_instance_publishes_revises_and_deletes(kb, calls):
    def twice(document=None):
        before = calls.copy()
        for _ in range(2):
            hits = kb.search(READER, "Maple")
            assert [row["document_id"] for row in hits] == ([document["id"]] if document else [])
        for stage in ("_lexical", "_dense"):
            assert calls[stage] == before[stage] + 1

    with closing(KnowledgeBase(kb.root)) as publisher:
        twice()
        original = publish(publisher, "Maple first edition")
        twice(original)
        revised = publish(publisher, "Maple second edition")
        assert revised["id"] != original["id"]
        twice(revised)
        for _ in range(2):
            (old,) = kb.search(READER, "Maple", as_of=original["created_at"])
            assert old["document_id"] == original["id"] and not old["is_current"]
        assert calls["_lexical"] == calls["_dense"] == 5
        publisher.delete(WRITER, revised["id"])
        twice()
        assert kb.search(READER, "Maple", as_of=original["created_at"]) == []


def test_identity_and_candidate_conditions_partition_the_same_query(kb, calls):
    ordinary = publish(kb)
    broader = replace(READER, collections=frozenset({"guides", "staff"}))
    staff = publish(kb, "Maple staff", owner=replace(broader, write=True), collection="staff")
    other = publish(kb, "Maple branch", owner=replace(WRITER, tenant="branch"))
    same = dict(collection="guides")
    for n, (who, options) in enumerate(
        [
            (READER, same),
            (replace(READER, tenant="branch"), same),
            (replace(READER, subject="bea"), same),
            (broader, same),
            (WRITER, same),
            (READER, {}),
            (READER, dict(modalities=["text"])),
            (READER, dict(group_by="document")),
            (READER, dict(limit=30)),
        ],
        1,
    ):
        expected = other if who.tenant == "branch" else ordinary
        for _ in range(2):
            (hit,) = kb.search(who, "Maple", **options)
            assert hit["document_id"] == expected["id"]
        assert calls["_lexical"] == calls["_dense"] == n
    with pytest.raises(PermissionError):
        kb.search(READER, "Maple", collection="staff")
    for _ in range(2):
        assert {hit["document_id"] for hit in kb.search(broader, "Maple")} == {
            ordinary["id"],
            staff["id"],
        }
        (visible,) = kb.search(READER, "Maple")
        assert visible["document_id"] == ordinary["id"]
        assert kb.search(READER, "Maple", modalities=["image"]) == []
        assert kb.search(READER, "Maple", mode="lexical")
        assert kb.search(READER, "Maple", mode="dense")
        assert kb.search(READER, "Maple guide")
    assert calls["_lexical"] == calls["_dense"] == n + 4


def test_mixed_queries_and_specialized_paths_never_reuse_candidates(kb, calls, monkeypatch):
    doc = publish(kb)
    (hit,) = kb.search(READER, "Maple")
    scoped = ReadingScope(
        tenant="shop", collections=READER.collections, subject="alex", revisions=(doc["id"],)
    )
    vector = kb.encode([Segment(text="Maple", meta={"is_query": True})])

    def twice(search):
        before = calls.copy()
        search()
        search()
        for stage in ("_lexical", "_dense"):
            assert calls[stage] == before[stage] + 2

    twice(lambda: kb.search(scoped, "Maple"))
    twice(lambda: kb.search(READER, "Maple", evidence_id=hit["id"]))
    twice(lambda: kb.search(READER, "Maple", media=kb.root.parent / "guide.txt"))
    twice(lambda: kb.search_history(READER, "Maple", prior_questions=["guide"], limit=1))
    twice(
        lambda: kb._retriever.search(
            READER, "Maple", None, None, None, 10, "hybrid", None, None, encoded=vector
        )
    )
    with monkeypatch.context() as patch:
        patch.setenv("OMNIMIND_ANN", "usearch")
        patch.setattr("omnimind.ann.candidates", lambda *_: None)
        twice(lambda: kb.search(READER, "Maple"))
    with monkeypatch.context() as patch:
        patch.setattr(kb.sound, "mode", "hybrid")
        patch.setattr(kb.sound, "score", lambda *args, **kwargs: ({}, {}))
        twice(lambda: kb.search(READER, "Maple"))
    adapter = SimpleNamespace(name=kb.encoder.name, encode=kb.encoder.encode)
    with closing(KnowledgeBase(kb.root, encoder=adapter)) as injected:
        twice(lambda: injected.search(READER, "Maple"))


def test_concurrent_first_search_computes_candidates_once(kb, calls, monkeypatch):
    publish(kb)
    gate = threading.Barrier(4)
    lexical = retrieval._lexical

    def slow(*args, **kwargs):
        time.sleep(0.05)
        return lexical(*args, **kwargs)

    monkeypatch.setattr(retrieval, "_lexical", slow)

    def query(_):
        gate.wait(timeout=10)
        return kb.search(READER, "Maple")

    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(query, range(4)))
    assert results[0] and all(rows == results[0] for rows in results)
    assert calls["_lexical"] == calls["_dense"] == 1
    assert calls["_rank"] == 4


def test_failed_recall_can_retry_without_reusing_partial_scores(kb, monkeypatch):
    publish(kb)
    dense = kb._retriever._dense
    attempts = 0

    def unreliable(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("transient failure")
        return dense(*args, **kwargs)

    monkeypatch.setattr(kb._retriever, "_dense", unreliable)
    with pytest.raises(RuntimeError, match="transient failure"):
        kb.search(READER, "Maple")
    (first,) = kb.search(READER, "Maple")
    assert first["scores"]["dense"] > 0 and first["scores"]["lexical"] > 0
    assert kb.search(READER, "Maple") == [first]
    assert attempts == 2


def test_query_plan_cannot_change_between_key_and_scan(kb, monkeypatch, calls):
    from omnimind import ann

    publish(kb)
    cache = kb._retriever.candidate_cache
    original = cache.read

    def change_setting(key, collect):
        monkeypatch.setenv("OMNIMIND_ANN", "usearch")
        return original(key, collect)

    monkeypatch.setattr(ann, "candidates", lambda *_: [])
    monkeypatch.setattr(cache, "read", change_setting)
    first = kb.search(READER, "Maple", mode="dense")
    assert first
    assert kb.search(READER, "Maple", mode="dense") == []
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    assert kb.search(READER, "Maple", mode="dense") == first
    assert calls["_dense"] == 2
