"""Exercise cache hits through the catalog and HTTP authorization boundaries."""

import hashlib
import json
import os
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace

import httpx
import numpy as np
import pytest
from reportlab.pdfgen.canvas import Canvas

from omnimind import e5, gemma, query_cache
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.page_index import build_page_index
from omnimind.query_cache import QueryCache
from omnimind.server import create_app
from omnimind.types import Principal

READER = Principal("shop", frozenset({"manuals"}), subject="first")
WRITER = replace(READER, write=True)


class CountingEncoder:
    name = "injected"

    def __init__(self):
        self.calls = 0

    def encode(self, items):
        self.calls += sum(s.meta.get("is_query", False) for s in items)
        return np.array([[0.6, 0.8]] * len(items), dtype=np.float32)


@pytest.fixture(autouse=True)
def isolated(monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_QUERY_CACHE_MB", "1")


@pytest.fixture
def kb(tmp_path):
    return KnowledgeBase(tmp_path / "db", encoder=CountingEncoder())


def _publish(kb, path, text):
    path.write_text(text, encoding="utf8")
    return kb.ingest(WRITER, path, "manuals")


@pytest.mark.parametrize(
    ("key", "value"),
    [("MB", "-1"), ("MB", "257"), ("TTL", "1.5"), ("TTL", "86401"), ("TTL", "")],
)
def test_config_limits(monkeypatch, key, value):
    monkeypatch.setenv(f"OMNIMIND_QUERY_CACHE_{key}", value)
    with pytest.raises(ValueError, match=f"QUERY_CACHE_{key}"):
        QueryCache(CountingEncoder())


@pytest.mark.parametrize("key", ["MB", "TTL"])
def test_disable(monkeypatch, tmp_path, key):
    monkeypatch.setenv(f"OMNIMIND_QUERY_CACHE_{key}", "0")
    kb = KnowledgeBase(tmp_path, encoder=CountingEncoder())
    for _ in range(2):
        assert kb.search(READER, "same") == []
    assert kb.encoder.calls == 2
    assert not kb._retriever.query_cache._entries


def test_injected_and_lightweight_backends_default_off(monkeypatch):
    monkeypatch.delenv("OMNIMIND_QUERY_CACHE_MB")
    assert QueryCache(Encoder()).capacity_bytes == 0
    model = CountingEncoder()
    model.name = e5.NAME
    assert QueryCache(model).capacity_bytes == 0

    class Replay(Encoder):
        def __init__(self):
            self.name = "gemma2:768:v1:bfloat16:" + "f" * 24
            self._backend = model

    assert QueryCache(Replay()).capacity_bytes == 0


@pytest.mark.parametrize(
    ("backend", "changed"),
    [
        ("gemma", "tokenizer.json"),
        ("gemma+signal", "tokenizer.json"),
        ("e5", "e5.bin"),
        ("e5+gemma", "e5.bin"),
        ("e5+gemma", "model.safetensors"),
    ],
)
def test_native_defaults_preserve_snapshot_checks(tmp_path, monkeypatch, backend, changed):
    monkeypatch.delenv("OMNIMIND_QUERY_CACHE_MB")
    monkeypatch.setenv("OMNIMIND_ENCODER", backend)
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_GEMMA_DTYPE", "bfloat16")
    monkeypatch.setattr(e5, "_FILES", {"e5.bin": hashlib.sha256(b"ok").hexdigest()})
    for name in (*gemma._SNAPSHOT, "e5.bin"):
        (tmp_path / name).write_bytes(b"ok")
    kb = KnowledgeBase(tmp_path / "db")
    fake = CountingEncoder()
    monkeypatch.setattr(kb, "encode", fake.encode)
    cache = kb._retriever.query_cache
    assert (cache.capacity_bytes, cache.ttl_seconds) == (4 * 1024**2, 300)
    kb.search(READER, "hello")
    kb.search(READER, "hello")
    assert fake.calls == 1
    (tmp_path / changed).write_bytes(b"changed")
    with pytest.raises(RuntimeError, match="snapshot changed"):
        kb.search(READER, "hello")
    (tmp_path / changed).unlink()
    with pytest.raises(RuntimeError, match="unavailable"):
        kb.search(READER, "hello")


def test_authority_and_exact_prompt_partition(kb):
    secret = "private question"
    for i, who in enumerate(
        [
            READER,
            replace(READER, tenant="other"),
            replace(READER, subject="other"),
            replace(READER, collections=frozenset({"manuals", "private"})),
            WRITER,
        ],
        1,
    ):
        for _ in range(2):
            kb.search(who, secret, collection="manuals")
        assert kb.encoder.calls == i
    with pytest.raises(PermissionError):
        kb.search(READER, secret, collection="private")
    assert kb.encoder.calls == 5
    for q in (secret, "  private question ", secret.upper(), "private  question"):
        kb.search(READER, q)
    assert kb.encoder.calls == 8
    entries = kb._retriever.query_cache._entries
    assert len(entries) == 8
    assert all(isinstance(key, bytes) and len(key) == 32 for key in entries)
    assert secret not in repr(entries) and READER.subject not in repr(entries)


@pytest.mark.asyncio
async def test_authorization_is_checked_on_every_call(tmp_path, kb, monkeypatch):
    _publish(kb, tmp_path / "manual.txt", "Blue marker")
    access = tmp_path / "grants.json"
    grant = {
        "sha256": hashlib.sha256(b"temporary").hexdigest(),
        "tenant": READER.tenant,
        "subject": READER.subject,
        "collections": ["manuals"],
    }
    access.write_text(json.dumps({"tokens": [grant]}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))

    transport = httpx.ASGITransport(app=create_app(kb))
    async with httpx.AsyncClient(
        transport=transport,
        base_url="http://127.0.0.1",
        headers={"Authorization": "Bearer temporary"},
    ) as session:
        for _ in range(2):
            r = await session.post("/api/search", json={"query": "marker"})
            assert r.status_code == 200 and len(r.json()) == 1
        access.write_text('{"tokens":[]}', encoding="utf8")
        assert (await session.post("/api/search", json={"query": "marker"})).status_code == 401
    assert kb.encoder.calls == 1


def test_results_recalculated_after_updates_and_deletion(tmp_path, kb):
    path = tmp_path / "manual.txt"
    for revision, text in enumerate(["Blue marker", "Red marker"], 1):
        doc = _publish(kb, path, text)
        (hit,) = kb.search(READER, "marker")
        assert hit["text"] == text and hit["version"] == revision
    kb.delete(WRITER, doc["id"])
    assert kb.search(READER, "marker") == []
    assert kb.encoder.calls == 1


def test_local_opt_in_preserves_ranking_scores_and_filters(tmp_path, monkeypatch):
    path = tmp_path / "db"
    enabled = KnowledgeBase(path)
    _publish(enabled, tmp_path / "a.txt", "Blue marker for writing")
    _publish(enabled, tmp_path / "b.txt", "Permanent red marker")
    monkeypatch.setenv("OMNIMIND_QUERY_CACHE_MB", "0")
    disabled = KnowledgeBase(path)
    for options in ({}, {"mode": "dense"}, {"limit": 1}, {"modalities": ["pdf"]}):
        results = enabled.search(READER, "blue marker", **options)
        assert results == disabled.search(READER, "blue marker", **options)
    assert len(enabled._retriever.query_cache._entries) == 1
    assert not disabled._retriever.query_cache._entries


def test_skip_mixed_input_and_history(tmp_path, kb):
    path = tmp_path / "manual.txt"
    doc = _publish(kb, path, "Blue marker")
    (hit,) = kb.search(READER, "marker", mode="lexical")
    for _ in range(2):
        kb.search(READER, "marker", as_of=doc["created_at"])
        kb.search(READER, "marker", evidence_id=hit["id"])
        kb.search(READER, "marker", media=path)
        kb.search_sources(READER, "marker", context_ids=[hit["id"]])
        kb.search_history(READER, "marker", prior_questions=["other"])
        kb.search_with_attachments(READER, "marker")
    assert not kb._retriever.query_cache._entries
    assert kb.encoder.calls == 16


def test_pages_share_the_primary_query_even_during_backfill(tmp_path, kb):
    path = tmp_path / "guide.pdf"
    doc = Canvas(str(path))
    doc.drawString(35, 450, "Blue marker")
    doc.save()
    kb.ingest(WRITER, path, "manuals")
    first = kb.search_pages(READER, "marker")[0]
    build_page_index(kb, WRITER)
    second = kb.search_pages(READER, "marker")[0]
    assert first["id"] == second["id"] == kb.search(READER, "marker")[0]["id"]
    assert first["scores"]["page_views_indexed"] == 0
    assert second["scores"]["page_views_indexed"] == 1
    assert kb.encoder.calls == 1


def test_absolute_ttl_lru_and_copy_isolation(monkeypatch, kb):
    cache = kb._retriever.query_cache
    cache.capacity_bytes = 16
    now = 100
    monkeypatch.setattr(query_cache, "monotonic", lambda: now)

    def get(text):
        return cache.encode(kb, READER, text, None)

    get("a")[:] = 0
    get("b")
    now += 100
    np.testing.assert_allclose(get("a"), [[0.6, 0.8]])
    get("c")
    get("a")[:] = 0
    assert kb.encoder.calls == 3 and cache._used == 16
    get("b")
    assert kb.encoder.calls == 4
    now += 200
    get("a")
    assert kb.encoder.calls == 5
    get("b")
    assert kb.encoder.calls == 5 and cache._used == 16


def test_failures_and_oversized_rows_are_not_cached(kb, monkeypatch):
    cache = kb._retriever.query_cache
    encode = kb.encode

    def failure(items):
        raise RuntimeError("Unavailable")

    monkeypatch.setattr(kb, "encode", failure)
    with pytest.raises(RuntimeError, match="Unavailable"):
        kb.search(READER, "query")
    monkeypatch.setattr(kb, "encode", encode)
    cache.capacity_bytes = 4
    for _ in range(2):
        kb.search(READER, "query")
    assert kb.encoder.calls == 2 and not cache._entries


def test_entry_count_bounds_metadata_for_small_vectors(kb):
    cache = kb._retriever.query_cache
    for i in range(4100):
        cache.encode(kb, READER, str(i), None)
    assert len(cache._entries) == 4096
    assert cache._used == 4096 * 8


def test_concurrent_misses_encode_once(tmp_path, kb, monkeypatch):
    _publish(kb, tmp_path / "guide.txt", "Blue marker")
    barrier = threading.Barrier(6)
    encode = kb.encoder.encode

    def slow(items):
        time.sleep(0.04)
        return encode(items)

    monkeypatch.setattr(kb.encoder, "encode", slow)

    def search(_):
        barrier.wait(timeout=10)
        return kb.search(READER, "marker")[0]["id"]

    with ThreadPoolExecutor(6) as pool:
        assert len(set(pool.map(search, range(6)))) == 1
    assert kb.encoder.calls == 1
