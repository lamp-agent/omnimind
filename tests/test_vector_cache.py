"""Exact retrieval cache, ordering, scope and failure controls."""

from __future__ import annotations

import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind.core import KnowledgeBase
from omnimind.retrieval import Retriever, _best_rows, _TopK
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
    expected = []
    top = _TopK(k)
    for i in range(71):
        n = 1024 if i < 70 else 17
        ids = (np.arange(n, dtype=np.int64) + 1024 * i) * 3 + 7
        vectors = rng.integers(-5, 6, (n, 4)).astype(np.float32) / 5
        scores = np.einsum("ij,kj->ik", vectors, queries, optimize=False).max(axis=1)
        best = np.argpartition(-scores, k - 1)[:k] if n > k else range(n)
        expected.extend(
            (int(ids[r]), float(scores[r])) for r in best if signed or scores[r] > 0.00001
        )
        top.add(*_best_rows((ids, vectors), queries, k, signed=signed))
    assert list(top.finish().items()) == sorted(expected, key=lambda x: (-x[1], x[0]))[:k]


@pytest.mark.parametrize("value", ["-1", "1.1", "65537", "foo", "９"])
def test_spill_budget_config(monkeypatch, value):
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", value)
    with pytest.raises(ValueError, match="SPILL_MB"):
        Retriever(SimpleNamespace(encoder=object()))
