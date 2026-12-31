"""Exercise real prompt preparation and grouping with local, deterministic model stand-ins."""

from __future__ import annotations

import hashlib
import os
import queue
import re
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, nullcontext
from dataclasses import replace
from functools import partial
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind import e5, gemma, query_batch, query_cache
from omnimind.core import KnowledgeBase
from omnimind.storage import ReadingScope
from omnimind.types import Principal, Segment

READER = Principal("team", frozenset({"manuals", "notes"}), subject="alice")


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_MS", "4")
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_SIZE", "4")


@pytest.fixture
def native(tmp_path, monkeypatch):
    root = tmp_path / "weights"
    root.mkdir()
    monkeypatch.setattr(e5, "_FILES", {"e5.bin": hashlib.sha256(b"ok").hexdigest()})
    for name in (*gemma._SNAPSHOT, "e5.bin"):
        (root / name).write_bytes(b"ok")
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", str(root))
    monkeypatch.setenv("OMNIMIND_GEMMA_DTYPE", "bfloat16")
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(root))

    def open_model(backend="gemma"):
        monkeypatch.setenv("OMNIMIND_ENCODER", backend)
        kb = KnowledgeBase(tmp_path / backend)
        wrapped = kb.encoder._backend
        if backend == "gemma+signal":
            parts = (wrapped.model,)
        elif backend == "e5+gemma":
            parts = (wrapped.e5, wrapped.gemma)
        else:
            parts = (wrapped,)
        calls = []
        for part in parts:
            part._model = object()
            part._torch = SimpleNamespace(inference_mode=nullcontext)
            part._processor = SimpleNamespace(tokenizer=None)

            def infer(batch, model=part):
                texts = batch["text"]
                labels = [texts] if isinstance(texts, str) else texts
                calls.append((model.name, labels))
                width = e5.DIMENSION if isinstance(model, e5.E5Encoder) else gemma.DIMENSION
                rows = np.zeros((len(labels), width), dtype=np.float32)
                for i, label in enumerate(labels):
                    rows[i, int(re.search(r"Q([0-9])", label)[1])] = 1.0
                return rows

            part._infer = infer
        return kb, calls

    return open_model


def _call(kb, text, who=READER, collection=None):
    return partial(kb._retriever.query_cache.encode, kb, who, text, collection)


@contextmanager
def _collect(kb, monkeypatch, requests):
    """Enroll in a known order without relying on the OS scheduling within a few ms."""
    batch = kb._retriever.query_cache._batch
    arrived = queue.Queue()
    release = threading.Event()
    join = batch._join

    def notify(*args):
        result = join(*args)
        arrived.put(result)
        return result

    def wait(window):
        assert release.wait(timeout=10)

    with monkeypatch.context() as patch, ThreadPoolExecutor(max_workers=len(requests)) as pool:
        patch.setattr(batch, "_join", notify)
        patch.setattr(query_batch, "monotonic", lambda: 100)
        patch.setattr(query_batch._Window, "wait", wait)
        futures = []
        joins = []
        try:
            for request in requests:
                futures.append(pool.submit(request))
                joins.append(arrived.get(timeout=5))
            yield futures, joins
        finally:
            release.set()
    assert not batch._open and not batch._pending


@pytest.mark.parametrize("backend", ["gemma", "gemma+signal", "e5", "e5+gemma"])
def test_prompt_order_duplicate_and_copy_isolation(native, monkeypatch, backend):
    kb, calls = native(backend)
    queries = ["Q0 long example", "Q1", "Q2 中文", "Q3 abc", "Q1"]
    requests = [_call(kb, q) for q in queries]
    with _collect(kb, monkeypatch, requests) as (futures, joins):
        first = joins[0][0]
        assert first.full.is_set() and all(window is first for window, _ in joins)
        assert [leader for _, leader in joins] == [True, False, False, False, False]
        assert kb._model.acquire(timeout=1)
        kb._model.release()
        assert not calls
    assert len(calls) == (2 if backend == "e5+gemma" else 1)
    for name, prompts in calls:
        prefix = "Query: " if name == e5.NAME else "task: search result | query: "
        assert len(prompts) == 4 and all(prefix in p for p in prompts)
    assert not first.prompts
    vectors = [f.result() for f in futures]
    assert [v[0, :4].argmax() for v in vectors] == [0, 1, 2, 3, 1]
    vectors[1][:] = 0
    calls.clear()
    np.testing.assert_array_equal(vectors[4], requests[4]())
    assert not calls and len(kb._retriever.query_cache._entries) == 4
    reference = kb.encode([Segment(text=queries[1], meta={"is_query": True})])
    np.testing.assert_array_equal(vectors[4], reference)


def test_never_mix_permissions_or_collections(native, monkeypatch):
    kb, calls = native()
    readers = [
        READER,
        replace(READER, tenant="other"),
        replace(READER, subject="bob"),
        replace(READER, collections=frozenset({"manuals"})),
        replace(READER, write=True),
    ]
    requests = [_call(kb, "Q1", reader, "manuals") for reader in readers]
    requests += [_call(kb, "Q1"), _call(kb, "Q1", collection="notes")]
    with _collect(kb, monkeypatch, requests) as (futures, joins):
        assert len({id(window) for window, _ in joins}) == len(requests)
    assert all(f.result().argmax() == 1 for f in futures)
    assert len(calls) == len(requests) == len(kb._retriever.query_cache._entries)


def test_same_key_arriving_during_inference_joins_active_call(native, monkeypatch):
    kb, calls = native()
    batch = kb._retriever.query_cache._batch
    encode = kb.encode
    join = batch._join
    started = threading.Event()
    release = threading.Event()
    arrived = queue.Queue()

    def hold(items):
        started.set()
        assert release.wait(timeout=10)
        return encode(items)

    def notify(*args):
        result = join(*args)
        arrived.put(result)
        return result

    monkeypatch.setattr(kb, "encode", hold)
    monkeypatch.setattr(batch, "_join", notify)
    with ThreadPoolExecutor(max_workers=2) as pool:
        try:
            first = pool.submit(_call(kb, "Q1"))
            assert started.wait(timeout=5)
            window, leader = arrived.get(timeout=5)
            assert leader and not batch._open
            second = pool.submit(_call(kb, "Q1"))
            assert arrived.get(timeout=5) == (window, False)
        finally:
            release.set()
    np.testing.assert_array_equal(first.result(), second.result())
    assert len(calls) == 1 and not batch._pending


@pytest.mark.parametrize("kind", ["raise", "rows", "nonfinite", "empty"])
def test_failure_wakes_every_waiter_and_allows_retry(native, monkeypatch, kind):
    kb, calls = native()
    requests = [_call(kb, "Q1"), _call(kb, "Q2"), _call(kb, "Q1")]

    def fail(items):
        assert len(items) == 2
        if kind == "raise":
            raise RuntimeError("unavailable")
        return np.full(
            (1 if kind == "rows" else 2, 16),
            np.nan if kind == "nonfinite" else 0.0,
            dtype=np.float32,
        )

    with monkeypatch.context() as patch:
        patch.setattr(kb, "encode", fail)
        with _collect(kb, patch, requests) as (futures, _):
            pass
        for f in futures:
            with pytest.raises(RuntimeError, match="unavailable|Invalid text query batch"):
                f.result()
    assert not kb._retriever.query_cache._entries
    with _collect(kb, monkeypatch, requests) as (futures, _):
        pass
    assert [f.result().argmax() for f in futures] == [1, 2, 1]
    assert len(calls) == 1


def test_changed_snapshot_prevents_publication(native, monkeypatch, tmp_path):
    kb, _ = native()
    encode = kb.encode

    def changed(items):
        result = encode(items)
        (tmp_path / "weights" / "tokenizer.json").write_bytes(b"replaced")
        return result

    monkeypatch.setattr(kb, "encode", changed)
    with _collect(kb, monkeypatch, [_call(kb, "Q1"), _call(kb, "Q2")]) as (futures, _):
        pass
    for f in futures:
        with pytest.raises(RuntimeError, match="snapshot changed"):
            f.result()
    assert not kb._retriever.query_cache._entries


def test_long_unicode_and_revision_scopes_stay_separate(native, monkeypatch):
    kb, calls = native()
    scoped = ReadingScope(tenant="team", collections=READER.collections, revisions=("id",))
    with _collect(kb, monkeypatch, [_call(kb, "Q1" + "界" * 170)]) as (futures, _):
        assert _call(kb, "Q2" + "界" * 171)().argmax() == 2
        assert _call(kb, "Q3", scoped)().argmax() == 3
    assert futures[0].result().argmax() == 1
    assert len(calls) == 3 and len(kb._retriever.query_cache._entries) == 2


@pytest.mark.parametrize(
    ("suffix", "value"), [("BATCH_MS", "0"), ("CACHE_MB", "0"), ("CACHE_TTL", "0")]
)
def test_disabled_settings_preserve_the_serial_path(native, monkeypatch, suffix, value):
    monkeypatch.setenv("OMNIMIND_QUERY_" + suffix, value)
    kb, calls = native()
    assert kb._retriever.query_cache._batch is None
    for _ in range(2):
        assert _call(kb, "Q1")().argmax() == 1
    assert len(calls) == (1 if suffix == "BATCH_MS" else 2)


def test_explicit_only_for_builtin_models(native, monkeypatch):
    monkeypatch.setenv("OMNIMIND_QUERY_CACHE_MB", "4")
    assert query_cache.QueryCache(SimpleNamespace(name=e5.NAME))._batch is None
    monkeypatch.delenv("OMNIMIND_QUERY_BATCH_MS")
    kb, _ = native()
    assert kb._retriever.query_cache._batch is None


@pytest.mark.parametrize(
    ("suffix", "value"),
    [
        ("MS", "-1"),
        ("MS", "9"),
        ("MS", "1.5"),
        ("SIZE", "1"),
        ("SIZE", "9"),
        ("SIZE", ""),
    ],
)
def test_setting_limits(native, monkeypatch, suffix, value):
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_" + suffix, value)
    with pytest.raises(ValueError, match="QUERY_BATCH_" + suffix):
        native()


def test_timeout_cache_expiry_and_live_revisions(native, tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_MS", "1")
    kb, calls = native()
    clock = 0
    monkeypatch.setattr(query_cache, "monotonic", lambda: clock)
    author = replace(READER, write=True)
    path = tmp_path / "guide.txt"
    path.write_text("Q1 one", encoding="utf8")
    first = kb.ingest(author, path, "manuals")
    assert kb.search(READER, "Q1")[0]["document_id"] == first["id"]
    path.write_text("Q1 two", encoding="utf8")
    second = kb.ingest(author, path, "manuals")
    assert kb.search(READER, "Q1")[0]["document_id"] == second["id"] != first["id"]
    kb.delete(author, second["id"])
    assert kb.search(READER, "Q1") == []
    assert len(calls) == 3
    clock += 301
    assert kb.search(READER, "Q1") == []
    assert len(calls) == 4


def test_overflow_and_window_capacity(native, monkeypatch):
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_SIZE", "2")
    monkeypatch.setattr(query_batch, "_MAX_PENDING", 3)
    kb, calls = native()
    with _collect(kb, monkeypatch, [_call(kb, f"Q{i}") for i in [1, 2, 3, 4, 2]]) as (
        futures,
        joins,
    ):
        assert joins[0][0] is joins[1][0] is joins[4][0]
        assert joins[2][0] is not joins[0][0] and joins[3][0] is None
    assert [f.result().argmax() for f in futures] == [1, 2, 3, 4, 2]
    assert sorted(len(rows) for _, rows in calls) == [1, 1, 2]


def test_expired_collection_window_cannot_accept_new_text(monkeypatch):
    batch = query_batch.QueryBatch(4, 8)
    now = 100
    monkeypatch.setattr(query_batch, "monotonic", lambda: now)
    first, _ = batch._join(b"scope", b"one", "first")
    now += 1
    second, leader = batch._join(b"scope", b"two", "second")
    assert leader and second is not first and not second.full.is_set()
    assert batch._join(b"scope", b"one", "first") == (first, False)
