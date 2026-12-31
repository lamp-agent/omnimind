"""End-to-end candidate, isolation and persistence checks, plus an opt-in microbenchmark."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
import pytest
from filelock import FileLock

from omnimind import ann
from omnimind.core import KnowledgeBase
from omnimind.storage import scope
from omnimind.types import Principal

_PUBLIC = Principal("team", frozenset({"public"}))


class _Synthetic:
    name = "ann-synthetic-v1"

    def encode(self, segments):
        raise AssertionError("Embedding must not be called in a vector-only benchmark")


def _populate(root, rows=24, dim=32):
    kb = KnowledgeBase(root, encoder=_Synthetic())
    rng = np.random.default_rng(100)
    vectors = rng.normal(size=(rows, dim)).astype("<f4")
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    with kb.connection(write=True) as db:
        # The same logical collection name exists in both tenants.
        db.executemany(
            """INSERT INTO documents
              (id, tenant, collection, source, title, version, created_at, digest, suffix,
               tags, modality, size, segments, extractor)
               VALUES(?,?,?,'src','Test',1,'2026-01-01T00:00:00.000000+00:00',
                      'hash','.txt','[]','text',10,?,'test')""",
            [
                ("shown", "team", "public", rows),
                ("restricted", "team", "private", 1),
                ("other", "unrelated", "public", 1),
            ],
        )
        db.executemany(
            """INSERT INTO chunks(id,doc,pos,modality,text,meta)
               VALUES(?,?,?,?,'example','{}')""",
            (
                (f"id{i}", doc, i, "image" if i % 2 else "text")
                for i, doc in enumerate(["restricted", "other"] + ["shown"] * rows)
            ),
        )
        # Make the nearest two rows outside the grant.
        db.executemany(
            "INSERT INTO vectors VALUES(?,?)",
            ((i + 1, vectors[max(0, i - 2)].tobytes()) for i in range(rows + 2)),
        )
        db.execute("UPDATE settings SET value='1' WHERE key='epoch'")
    return kb, vectors


def _lookup(kb, query, k=5, suffix="", args=None, who=_PUBLIC):
    where, params = scope(who)
    with kb.connection() as db:
        return ann.candidates(
            kb.root, db, where + suffix, params + (args or []), np.atleast_2d(query), k
        )


def _snapshots(kb):
    return list((kb.root / "ann-v1").glob("*-*/manifest.json"))


@pytest.fixture
def enabled(monkeypatch):
    pytest.importorskip("usearch.index")
    monkeypatch.setenv("OMNIMIND_ANN", "usearch")
    monkeypatch.setenv("OMNIMIND_ANN_MIN_ROWS", "0")


def test_exact_default_needs_no_extra(tmp_path, monkeypatch):
    monkeypatch.delenv("OMNIMIND_ANN", raising=False)
    kb, vectors = _populate(tmp_path)
    assert _lookup(kb, vectors[0]) is None
    assert not (tmp_path / "ann-v1").exists()


def test_scope_isolation_sidecars_and_media_queries(tmp_path, monkeypatch, enabled):
    kb, vectors = _populate(tmp_path / "资料")
    monkeypatch.setattr(ann, "_shard_rows", lambda _: 5)
    hits = _lookup(kb, vectors[[0, 20]])
    assert set(hits[:2]) == {3, 23}
    assert len(hits) == 10 and len(set(hits)) == 10
    assert {1, 2}.isdisjoint(hits)
    paths = _snapshots(kb)
    assert len(paths) == 1 and len(json.loads(paths[0].read_bytes())["shards"]) == 5
    raw = paths[0].read_text()
    assert "team" not in raw and "public" not in raw
    no_self = _lookup(kb, vectors[0], suffix=" AND c.id<>?", args=["id2"])
    assert 3 not in no_self and len(no_self) == 10
    assert _snapshots(kb) == paths
    photos = _lookup(kb, vectors[0], suffix=" AND c.modality IN (?)", args=["image"])
    assert len(photos) == 10 and all((seq - 1) % 2 == 1 for seq in photos)
    assert _lookup(kb, vectors[0], who=Principal("team", frozenset({"private"}))) == [1]
    assert _lookup(kb, vectors[0], who=Principal("unrelated", frozenset({"public"}))) == [2]
    assert len(_snapshots(kb)) == 4
    where, params = scope(_PUBLIC)
    with kb.connection() as db:
        scores = kb._retriever._dense(db, where, params, vectors[[0]], 5)
    assert max(scores, key=scores.get) == 3 and scores[3] == pytest.approx(1.0, abs=1e-6)
    assert {1, 2}.isdisjoint(scores)


def test_epoch_change_and_corruption_recovery(tmp_path, enabled):
    kb, vectors = _populate(tmp_path)
    first = _lookup(kb, vectors[0])
    manifest = _snapshots(kb)[0]
    shard = manifest.parent / "0.usearch"
    original = shard.stat().st_size
    reopened = KnowledgeBase(kb.root, encoder=_Synthetic())
    before = shard.stat().st_mtime_ns
    assert _lookup(reopened, vectors[0]) == first
    assert shard.stat().st_mtime_ns == before
    shard.write_bytes(b"incomplete")
    assert _lookup(kb, vectors[0])[0] == 3
    assert shard.stat().st_size >= original * 0.8
    with kb.connection(write=True) as db:
        db.execute("DELETE FROM chunks WHERE seq=3")
        db.execute("UPDATE settings SET value='2' WHERE key='epoch'")
    assert 3 not in _lookup(kb, vectors[0])
    assert not manifest.exists()
    assert len(_snapshots(kb)) == 1
    assert _snapshots(kb)[0].parent.name.startswith("2-")


def test_threshold_history_and_busy_fallback(tmp_path, monkeypatch, enabled):
    kb, vectors = _populate(tmp_path)
    monkeypatch.delenv("OMNIMIND_ANN_MIN_ROWS", raising=False)
    assert _lookup(kb, vectors[0]) is None
    monkeypatch.setenv("OMNIMIND_ANN_MIN_ROWS", "0")
    where, params = scope(_PUBLIC, as_of="2026-01-02T00:00:00Z")
    with kb.connection() as db:
        assert ann.candidates(kb.root, db, where, params, vectors[:1], 5) is None
    folder = tmp_path / "ann-v1"
    folder.mkdir(exist_ok=True)
    with FileLock(str(folder / "build.lock")):
        assert _lookup(kb, vectors[0]) is None
    assert not _snapshots(kb)
    assert _lookup(kb, vectors[0])[0] == 3


def test_snapshot_reuse_and_lock_across_processes(tmp_path, enabled):
    kb, vectors = _populate(tmp_path)
    folder = tmp_path / "ann-v1"
    folder.mkdir()
    script = """
import sys
from pathlib import Path
from omnimind import ann
from omnimind.storage import Catalog,scope
from omnimind.types import Principal
import numpy as np
root = Path(sys.argv[1])
db = Catalog(root)
with db.connection() as conn:
    raw = conn.execute("SELECT vec FROM vectors WHERE seq=3").fetchone()[0]
    q = np.frombuffer(raw, "<f4")[None,:]
    where,params=scope(Principal("team",frozenset({"public"})))
    ids = ann.candidates(root,conn,where,params,q,5)
    print("busy" if ids is None else ids[0])
"""

    def invoke():
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        return subprocess.check_output(
            [sys.executable, "-c", script, str(kb.root)], env=env, text=True, timeout=60
        ).strip()

    with FileLock(str(folder / "build.lock")):
        assert invoke() == "busy"
    assert invoke() == "3"
    before = _snapshots(kb)[0].stat().st_mtime_ns
    assert _lookup(kb, vectors[0])[0] == 3
    assert _snapshots(kb)[0].stat().st_mtime_ns == before


def test_model_generation_and_threshold_invalidation(tmp_path, monkeypatch, enabled):
    kb, vectors = _populate(tmp_path)
    assert _lookup(kb, vectors[0])[0] == 3
    with kb.connection(write=True) as db:
        db.execute("UPDATE settings SET value='next' WHERE key='encoder'")
    assert _lookup(kb, vectors[0])[0] == 3
    assert len(_snapshots(kb)) == 2
    monkeypatch.setenv("OMNIMIND_ANN_MIN_ROWS", "64")
    assert _lookup(kb, vectors[0]) is None
    with kb.connection(write=True) as db:
        db.execute("UPDATE settings SET value='2' WHERE key='epoch'")
    assert _lookup(kb, vectors[0]) is None
    assert not _snapshots(kb)


def test_cleanup_failed_publication(tmp_path, monkeypatch, enabled):
    kb, vectors = _populate(tmp_path)

    def denied(*args):
        raise PermissionError("no cache space")

    with monkeypatch.context() as patch:
        patch.setattr(ann.os, "replace", denied)
        assert _lookup(kb, vectors[0]) is None
    assert not list((kb.root / "ann-v1").glob(".build-*"))
    assert _lookup(kb, vectors[0])[0] == 3


def benchmark(rows: int, dim: int, n: int):
    """A reproducible vector-only comparison. Run with the project installed."""
    import tempfile

    import usearch

    os.environ["OMNIMIND_CACHE_MB"] = "0"
    os.environ["OMNIMIND_ANN_MIN_ROWS"] = "0"
    rng = np.random.default_rng(123)
    with tempfile.TemporaryDirectory() as directory:
        kb, vectors = _populate(Path(directory), rows, dim)
        queries = rng.normal(size=(n, dim)).astype("f4")
        queries /= np.linalg.norm(queries, axis=1, keepdims=True)
        where, params = scope(_PUBLIC)

        def timed(query):
            start = perf_counter()
            with kb.connection() as db:
                scores = kb._retriever._dense(db, where, params, query[None, :], 60)
            elapsed = (perf_counter() - start) * 1000
            return elapsed, list(scores)[:10]

        print(f"USearch {usearch.__version__}, rows={rows}, ndim={dim}, queries={n}", flush=True)
        os.environ["OMNIMIND_ANN"] = "exact"
        timed(vectors[0])
        exact = [timed(q) for q in queries]
        # Report both streaming and warmed in-memory baselines where the cache fits.
        cached = []
        if vectors.nbytes <= 64 * 1024**2:
            os.environ["OMNIMIND_CACHE_MB"] = "64"
            kb = KnowledgeBase(kb.root, encoder=_Synthetic())
            timed(vectors[0])
            cached = [timed(q) for q in queries]
            os.environ["OMNIMIND_CACHE_MB"] = "0"
            kb = KnowledgeBase(kb.root, encoder=_Synthetic())
        os.environ["OMNIMIND_ANN"] = "usearch"
        build, _ = timed(vectors[0])
        assert _snapshots(kb), "USearch did not build a snapshot"
        approx = []
        for q in queries:
            approx.append(timed(q))
        recall = np.mean(
            [len(set(a) & set(b)) / len(a) for (_, a), (_, b) in zip(exact, approx, strict=True)]
        )
        print(f"cold={build:.1f}ms, top-10 recall={recall:.4f}", flush=True)
        for label, result in [("exact", exact), ("exact_cached", cached), ("ann", approx)]:
            if not result:
                continue
            times = np.array([elapsed for elapsed, _ in result])
            print(
                f"{label}: p50={np.median(times):.2f}ms, p95={np.percentile(times, 95):.2f}ms",
                flush=True,
            )
        files = list((kb.root / "ann-v1").rglob("*.usearch"))
        print(f"shards={len(files)}, bytes={sum(p.stat().st_size for p in files)}")


if __name__ == "__main__":
    benchmark(*(map(int, sys.argv[1:]) if len(sys.argv) > 1 else (25000, 128, 50)))


def test_rerank_rechecks_scope_and_visits_only_candidate_rows(tmp_path, monkeypatch):
    """A short HNSW list should cost well under one VM instruction per catalog row."""
    monkeypatch.setenv("OMNIMIND_ANN", "usearch")
    kb, vectors = _populate(tmp_path, rows=10000, dim=8)
    # Include two unauthorized rows, a missing row and an out-of-modality row.
    keys = [1, 2, *range(3, 121), 99999]
    monkeypatch.setattr(ann, "candidates", lambda *args, **kwargs: keys)
    where, params = scope(_PUBLIC)
    ticks = []

    def count_steps():
        ticks.append(1)
        return 0

    try:
        with kb.connection() as db:
            db.set_progress_handler(count_steps, 100)
            try:
                hits = kb._retriever._dense(
                    db, where + " AND c.modality=?", [*params, "text"], vectors[:1], 60, signed=True
                )
            finally:
                db.set_progress_handler(None, 0)
        assert set(hits) == set(range(3, 121, 2))
        assert next(iter(hits)) == 3
        # Even one step per unrelated row would exceed this limit.
        assert len(ticks) < 100
    finally:
        kb.close()


@pytest.mark.parametrize("pdf_pages", [False, True])
def test_grouped_search_visits_only_candidates(tmp_path, monkeypatch, pdf_pages):
    """A full pool triggers distinct group selection and the final citation lookup."""
    kb, vectors = _populate(tmp_path, rows=25000, dim=8)
    # Deliberately include two unauthorized IDs in the otherwise full candidate pool.
    candidates = dict.fromkeys(range(1, 401), 0.7)
    monkeypatch.setattr(kb._retriever, "_dense", lambda *args, **kwargs: candidates.copy())
    ticks = 0

    def count_steps():
        nonlocal ticks
        ticks += 1
        return 0

    try:
        if pdf_pages:
            with kb.connection(write=True) as db:
                db.execute("UPDATE chunks SET modality='pdf',page=1")
        with kb.connection() as db:
            db.set_progress_handler(count_steps, 100)
            try:
                hits = kb._retriever.search(
                    _PUBLIC,
                    "needle",
                    None,
                    "public",
                    ["pdf"] if pdf_pages else None,
                    1,
                    "dense",
                    None,
                    None,
                    group_by="document",
                    snapshot=db,
                    pdf_pages=pdf_pages,
                    encoded=vectors[:1],
                )
            finally:
                db.set_progress_handler(None, 0)
        assert [hit["document_id"] for hit in hits] == ["shown"]
        assert ticks < 1000
    finally:
        kb.close()
