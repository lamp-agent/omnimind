"""Quota ownership and shutdown with deliberately overlapping exact scans."""

from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind import vector_cache
from omnimind.retrieval import Retriever

# Each tiny block holds two int64 IDs and two 2D float32 vectors.
BLOCK = 32


@pytest.fixture
def retriever(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", "1")
    instance = Retriever(SimpleNamespace(root=tmp_path, encoder=object()))
    instance._cache.disk_limit = BLOCK
    yield instance
    instance.close()
    assert instance._cache.memory_bytes == instance._cache.disk_bytes == 0
    assert not list(tmp_path.iterdir())


@pytest.fixture
def cache(retriever):
    return retriever._cache


class _Gate:
    def __init__(self):
        self.ready = Event()
        self.resume = Event()

    def __call__(self):
        self.ready.set()
        assert self.resume.wait(timeout=15)


def _scan(cache, key, *, count=2, built=None, pinned=None):
    seen = []

    def rows(after):
        for i in range(count):
            ids = np.array([4 * i + 1, 4 * i + 3], dtype="<i8")
            if after is None or ids[0] > after:
                yield ids, np.repeat(ids[:, None], 2, axis=1).astype("<f4")
        if built:
            built()

    def consume(block):
        ids, matrix = block
        if not seen and pinned:
            pinned()
        assert np.array_equal(ids, matrix[:, 0])
        seen.extend(ids.tolist())

    cache.scan(key, BLOCK, rows, consume)
    assert seen == list(range(1, 4 * count, 2))


def test_concurrent_cold_scopes_share_both_budgets(cache):
    # Different integer keys select independent builders. Hold the first two just
    # before publication so no completed entries can be evicted by the third.
    first, second = _Gate(), _Gate()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            ram = pool.submit(_scan, cache, 0, count=1, built=first)
            assert first.ready.wait(timeout=15)
            assert not cache and cache.memory_bytes == BLOCK and cache.disk_bytes == 0
            spill = pool.submit(_scan, cache, 1, count=1, built=second)
            assert second.ready.wait(timeout=15)
            assert not cache and cache.memory_bytes == cache.disk_bytes == BLOCK
            _scan(cache, 2)
            assert not cache and cache.memory_bytes == cache.disk_bytes == BLOCK
        finally:
            first.resume.set()
            second.resume.set()
        ram.result(timeout=15)
        spill.result(timeout=15)
    assert set(cache._entries) == {0, 1}
    assert cache.memory_bytes == cache.disk_bytes == BLOCK
    # Once released, both quotas can be reused by a new scope.
    _scan(cache, 2)
    assert set(cache._entries) == {2}
    _scan(cache, 2)


def test_evicted_blocks_remain_charged_until_last_reader_finishes(cache):
    _scan(cache, 0)
    first, second = _Gate(), _Gate()
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            a = pool.submit(_scan, cache, 0, pinned=first)
            b = pool.submit(_scan, cache, 0, pinned=second)
            assert first.ready.wait(timeout=15) and second.ready.wait(timeout=15)
            cache.clear()
            assert not cache and cache.memory_bytes == cache.disk_bytes == BLOCK
            first.resume.set()
            a.result(timeout=15)
            _scan(cache, 1)
            assert not cache and cache.memory_bytes == cache.disk_bytes == BLOCK
        finally:
            first.resume.set()
            second.resume.set()
        b.result(timeout=15)
    assert cache.memory_bytes == cache.disk_bytes == 0
    _scan(cache, 1)
    assert cache.memory_bytes == cache.disk_bytes == BLOCK


def test_close_prevents_queued_and_late_requests_repopulating(cache, retriever, monkeypatch):
    gate = _Gate()
    queued = Event()
    pin = cache._pin

    def notify(*args):
        result = pin(*args)
        queued.set()
        return result

    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(_scan, cache, 0, built=gate)
            assert gate.ready.wait(timeout=15)
            monkeypatch.setattr(cache, "_pin", notify)
            second = pool.submit(_scan, cache, 0)
            assert queued.wait(timeout=15)
            retriever.close()
            # A request can finish encoding and enter the exact scan only after close.
            _scan(cache, 1)
            assert not cache
        finally:
            gate.resume.set()
        first.result(timeout=15)
        second.result(timeout=15)
    assert not cache and cache.memory_bytes == cache.disk_bytes == 0
    cache.clear()
    _scan(cache, 0)
    assert not cache


def test_failure_releases_unpublished_reservations(cache):
    def fail():
        assert cache.memory_bytes == cache.disk_bytes == BLOCK
        raise RuntimeError("interrupted")

    with pytest.raises(RuntimeError, match="interrupted"):
        _scan(cache, 0, built=fail)
    assert not cache and cache.memory_bytes == cache.disk_bytes == 0
    _scan(cache, 1)
    assert cache.memory_bytes == cache.disk_bytes == BLOCK


def test_file_creation_failure_returns_disk_quota_only(cache, monkeypatch):
    def fail(**kwargs):
        raise OSError("no space")

    monkeypatch.setattr(vector_cache.tempfile, "TemporaryFile", fail)
    _scan(cache, 0)
    assert cache.memory_bytes == BLOCK and cache.disk_bytes == 0
    _scan(cache, 0)
    assert cache.memory_bytes == BLOCK and cache.disk_bytes == 0
