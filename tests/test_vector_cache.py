"""Exact retrieval cache, ordering, scope and failure controls."""

from __future__ import annotations

import sqlite3
import threading
import weakref
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind.core import KnowledgeBase
from omnimind.retrieval import Retriever, _best_rows, _row_scores, _TopK
from omnimind.types import Principal
from omnimind.vector_cache import VectorBlocks


def fixture(root, monkeypatch, mb=1):
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", str(mb))
    return VectorBlocks(root)


def blocks(number=4):
    for i in range(number):
        ids = np.arange(1024 * i, 1024 * (i + 1), dtype="<i8") * 2 + 1
        yield ids, np.repeat(ids[:, None], 2, axis=1).astype("<f4")


def scan(cache, key="alpha", *, traces=None, budget=16384, on_read=None):
    def rows(after):
        if traces is not None:
            traces.append(after)
        for block in blocks():
            if after is None or block[0][0] > after:
                yield block

    seen = []

    def consume(block):
        ids, matrix = block
        if on_read:
            on_read()
        assert ids[0] == (seen[-1] + 2 if seen else 1)
        assert np.array_equal(ids, matrix[:, 0])
        assert np.array_equal(ids, matrix[:, 1])
        seen.append(ids[-1])

    cache.scan((key,), budget, rows, consume)
    assert seen == [2047, 4095, 6143, 8191]


@pytest.mark.parametrize("blocks_on_disk", [0, 1, 2, 3])
def test_partial_spill_restarts_at_exact_last_sequence(tmp_path, monkeypatch, blocks_on_disk):
    cache = fixture(tmp_path, monkeypatch)
    cache.disk_limit = 16384 * blocks_on_disk
    traces = []
    scan(cache, traces=traces)
    scan(cache, traces=traces)
    assert cache.memory_bytes == 16384
    assert cache.disk_bytes == cache.disk_limit
    assert traces == ([None] if blocks_on_disk == 3 else [None, 2047 + 2048 * blocks_on_disk])
    cache.clear()
    assert not cache and not cache.memory_bytes and not cache.disk_bytes
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("failure", ["short", "altered"])
def test_bad_spill_replays_unread_suffix_in_snapshot(tmp_path, monkeypatch, failure):
    cache = fixture(tmp_path, monkeypatch)
    scan(cache)
    entry = next(iter(cache._entries.values()))
    stream = entry.stream
    if failure == "short":
        stream.truncate(16385)
    else:
        stream.seek(16384)
        stream.write(b"xxxx")
    traces = []
    scan(cache, traces=traces)
    assert traces == [4095]
    assert not cache and not cache.disk_bytes and stream.closed
    scan(cache)
    cache.clear()


def test_disk_failure_keeps_only_valid_memory_prefix(tmp_path, monkeypatch):
    cache = fixture(tmp_path, monkeypatch)
    old = cache._append

    def fail(entry, ids, matrix, cost):
        saved = old(entry, ids, matrix, cost)
        if len(entry.spans) == 2:
            raise OSError("No space")
        return saved

    monkeypatch.setattr(cache, "_append", fail)
    traces = []
    scan(cache, traces=traces)
    scan(cache, traces=traces)
    assert traces == [None, 2047] and cache.memory_bytes == 16384 and cache.disk_bytes == 0


def test_failed_cold_evaluation_does_not_publish(tmp_path, monkeypatch):
    cache = fixture(tmp_path, monkeypatch)

    def fail():
        if cache.disk_bytes > 0:
            raise RuntimeError("model")

    with pytest.raises(RuntimeError, match="model"):
        scan(cache, on_read=fail)
    assert not cache and not cache.disk_bytes
    scan(cache)
    cache.clear()


def test_concurrent_single_build_read_and_clear(tmp_path, monkeypatch):
    cache = fixture(tmp_path, monkeypatch)
    traces = []
    barrier = threading.Barrier(6)

    def lookup():
        barrier.wait(timeout=20)
        scan(cache, traces=traces, budget=0)

    with ThreadPoolExecutor(max_workers=6) as pool:
        jobs = [pool.submit(lookup) for _ in range(6)]
        for job in jobs:
            job.result(timeout=30)
    assert traces == [None]
    assert cache.disk_bytes == 65536

    before = threading.Event()
    resume = threading.Event()

    def pause():
        before.set()
        assert resume.wait(timeout=20)

    cache.disk_limit = 65536
    with ThreadPoolExecutor(max_workers=1) as pool:
        job = pool.submit(scan, cache, budget=0, on_read=pause)
        try:
            assert before.wait(timeout=20)
            cache.clear()
            assert cache.disk_bytes == 65536
            scan(cache, key="new", budget=0)
            assert cache.disk_bytes == 65536 and not cache
        finally:
            resume.set()
        job.result(timeout=20)
    assert cache.disk_bytes == 0
    assert not list(tmp_path.iterdir())


def test_never_reuse_across_tenants_revisions_or_catalogs(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_CACHE_MB", "0")
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", "1")
    who = Principal("a", frozenset({"*"}), True)
    other = Principal("b", frozenset({"*"}), True)
    path = tmp_path / "f.txt"
    with closing(KnowledgeBase(tmp_path / "db")) as kb:

        def publish(user, value):
            path.write_text(value, encoding="utf8")
            return kb.ingest(user, path, "docs")

        original = publish(who, "river blue")
        foreign = publish(other, "river red")

        def result(user):
            [hit] = kb.search(user, "river", mode="dense")
            return hit["document_id"]

        assert result(who) == result(who) == original["id"]
        assert result(other) == result(other) == foreign["id"]
        revised = publish(who, "river green")
        assert result(who) == result(who) == revised["id"]
        cache = kb._retriever._cache
        with kb.connection(write=True) as db:
            db.execute("UPDATE settings SET value='new-catalog' WHERE key='catalog_id'")
        assert result(who) == revised["id"]
        assert len(cache._entries) == 4
        assert cache.disk_bytes > 0
    assert cache.disk_bytes == 0
    assert not list(kb.root.glob("vectors-*"))


@pytest.mark.parametrize("signed", [False, True])
@pytest.mark.parametrize("k", [1, 5, 60, 400])
def test_reduced_merge_matches_reference_with_ties_and_holes(k, signed):
    rng = np.random.default_rng(1701)
    queries = np.eye(2, 4, dtype=np.float32)
    all_ids, all_scores = [], []
    top = _TopK(k, signed=signed)
    for i in range(71):
        n = 1024 if i < 70 else 17
        ids = (np.arange(n, dtype=np.int64) + 1024 * i) * 3 + 7
        vectors = rng.integers(-5, 6, (n, 4)).astype(np.float32) / 5
        scores = np.einsum("ij,kj->ik", vectors, queries, optimize=False).max(axis=1)
        all_ids.append(ids)
        all_scores.append(scores)
        top.add(ids, _row_scores(vectors, queries, signed=signed))
    # A full reference sort must not discard the same tied rows as the block selector.
    ids, scores = np.concatenate(all_ids), np.concatenate(all_scores)
    order = np.lexsort((ids, -scores))[:k]
    expected = [(int(ids[r]), float(scores[r])) for r in order if signed or scores[r] > 0.00001]
    assert list(top.finish().items()) == expected


def test_later_smaller_ids_win_across_reductions_and_only_final_k_are_sorted(monkeypatch):
    sorted_sizes = []
    lexsort = np.lexsort

    def record(keys):
        sorted_sizes.append(len(keys[0]))
        return lexsort(keys)

    monkeypatch.setattr(np, "lexsort", record)
    top = _TopK(5)
    scores = np.full(32, 0.5, dtype="<f4")
    scores.flags.writeable = False
    for block in reversed(range(34)):
        ids = np.arange(32, dtype="<i8") + 32 * block
        top.add(ids, scores)
        assert len(top.blocks) < 16
        assert not sorted_sizes
    assert list(top.finish().items()) == [(i, 0.5) for i in range(5)]
    assert sorted_sizes == [5]


@pytest.mark.parametrize("signed", [False, True])
def test_single_window_threshold_and_clipping_are_preserved(signed):
    floor = np.float32(0.00001)
    above = np.nextafter(floor, np.float32(1))
    below = np.nextafter(floor, np.float32(0))
    rows = np.array([[-2], [below], [floor], [above], [1.5]], dtype="<f4")
    rows.flags.writeable = False
    query = np.ones((1, 1), dtype="<f4")
    ids = np.arange(5, dtype="<i8")
    expected = (
        [(4, 1.0), (3, float(above)), (2, float(floor)), (1, float(below)), (0, -1.0)]
        if signed
        else [(4, 1.5), (3, float(above))]
    )
    top = _TopK(5, signed=signed)
    top.add(ids, _row_scores(rows, query, signed=signed))
    assert list(top.finish().items()) == expected
    keep, scores = _best_rows((ids, rows), query, 5, signed=signed)
    assert dict(zip(keep, scores, strict=True)) == dict(expected)


@pytest.mark.parametrize("readonly", [False, True])
@pytest.mark.parametrize("windows", [1, 3])
def test_custom_measure_keeps_its_buffer_and_cannot_change_previous_scores(readonly, windows):
    buffer = np.full((3, windows), -3.0, dtype="<f4")
    buffer[:, -1] = [-1.2, 0.5, 1.2]
    original = buffer.copy()
    output = buffer.view()
    output.flags.writeable = not readonly
    rows = np.zeros((3, 2), dtype="<f4")
    queries = np.zeros((windows, 2), dtype="<f4")
    scores = _row_scores(rows, queries, lambda *_: output, signed=True)
    np.testing.assert_array_equal(buffer, original)
    assert not np.shares_memory(output, scores)
    buffer.fill(0)
    np.testing.assert_array_equal(scores, [-1.0, 0.5, 1.0])


@pytest.mark.parametrize("custom", [False, True])
def test_grouping_releases_readonly_spill_payload_before_next_block(custom):
    # A weakly referenceable equivalent of the shared bytes from a spill read.
    class Payload(bytearray):
        pass

    top = _TopK(2, signed=True)

    def view(rows, queries):
        return rows[:, :1]

    def add_block():
        raw_ids = np.array([3, 7], dtype="<i8")
        vectors = np.array([[0.5, 0], [-0.5, 0]], dtype="<f4")
        payload = Payload(raw_ids.tobytes() + vectors.tobytes())
        data = memoryview(payload).toreadonly()
        ids = np.frombuffer(data, dtype="<i8", count=2)
        rows = np.frombuffer(data, dtype="<f4", offset=raw_ids.nbytes).reshape(2, -1)
        query = np.array([[1, 0]], dtype="<f4")
        top.add(ids, _row_scores(rows, query, view if custom else None, signed=True))
        return weakref.ref(payload)

    previous = add_block()
    assert previous() is None
    assert list(top.finish().items()) == [(3, 0.5), (7, -0.5)]


def test_cutoff_ties_use_sequence_even_when_input_is_permuted():
    ids = np.arange(1, 24, 2, dtype="<i8")
    vectors = np.full((len(ids), 1), 0.5, dtype="<f4")
    vectors[-1] = 1
    for order in (slice(None), slice(None, None, -1)):
        top = _TopK(3)
        top.add(*_best_rows((ids[order], vectors[order]), np.ones((1, 1), dtype="<f4"), 3))
        assert list(top.finish().items()) == [(23, 1.0), (1, 0.5), (3, 0.5)]


@pytest.mark.parametrize("ram,spill", [(0, 0), (1, 0), (0, 1), (1, 1), (3, 0)])
@pytest.mark.parametrize("signed", [False, True])
def test_exact_ties_and_adjacent_scores_across_cache_boundaries(
    tmp_path, monkeypatch, ram, spill, signed
):
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", str(spill))
    ids = np.arange(2065, dtype="<i8") * 3 + 7
    cutoff = np.float32(-0.5 if signed else 0.5)
    scores = np.full(len(ids), cutoff, dtype="<f4")
    # A lower ID cannot beat a higher score, even one float32 step away.
    scores[:1008] = np.nextafter(cutoff, np.float32(-1))
    scores[[1028, -1]] = np.nextafter(cutoff, np.float32(1))
    vectors = np.column_stack((scores, np.sqrt(1 - scores * scores)))
    query = np.array([[1, 0]], dtype="<f4")
    expected = sorted(zip(ids.tolist(), scores.tolist(), strict=True), key=lambda x: (-x[1], x[0]))
    with (
        closing(sqlite3.connect(":memory:")) as db,
        closing(Retriever(SimpleNamespace(root=tmp_path, encoder=object()))) as retriever,
    ):
        db.executescript("""
            CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
            INSERT INTO settings VALUES('epoch','1'),('catalog_id','test');
            CREATE TABLE documents(id INTEGER PRIMARY KEY);
            INSERT INTO documents VALUES(1);
            CREATE TABLE chunks(seq INTEGER PRIMARY KEY, doc INTEGER);
            CREATE TABLE vectors(seq INTEGER PRIMARY KEY, vec BLOB);
        """)
        db.executemany(
            "INSERT INTO vectors VALUES(?,?)",
            ((int(i), row.tobytes()) for i, row in zip(ids, vectors, strict=True)),
        )
        db.execute("INSERT INTO chunks SELECT seq,1 FROM vectors")
        block_bytes = 1024 * (8 + 4 * vectors.shape[1])
        retriever._budget = ram * block_bytes
        retriever._cache.disk_limit = spill * block_bytes
        for _ in range(2):
            hits = retriever._dense(db, "d.id=?", [1], query, 60, signed=signed)
            assert list(hits.items()) == expected[:60]
        assert bool(retriever._size) == bool(ram)
        assert bool(retriever._cache.disk_bytes) == bool(spill)


@pytest.mark.parametrize("value", ["-1", "1.1", "65537", "foo", "９"])
def test_spill_budget_config(monkeypatch, value):
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", value)
    with pytest.raises(ValueError, match="SPILL_MB"):
        Retriever(SimpleNamespace(encoder=object()))
