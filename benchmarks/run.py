"""Replay one query set against the same authorized index. Never access a user's library."""

from __future__ import annotations

import hashlib
import importlib.metadata
import itertools
import os
import platform
import random
import sys
import time
from pathlib import Path

from omnimind import __version__
from omnimind.types import Principal

from .baseline import BM25
from .metrics import Document, Query, aggregate, answer_scores, paired_delta, rank_scores


def _locate(hit: dict, keys: dict[str, str]) -> dict:
    # Deliberately fail if the system returns an unexpected document (e.g. from a stale index).
    return {
        "doc": keys[hit["document_id"]],
        "page": hit.get("page"),
        "start": hit.get("start"),
        "end": hit.get("end"),
    }


def _dedup_docs(results: list[dict], limit: int) -> list[dict]:
    unique = {}
    for hit in results:
        unique.setdefault(hit["doc"], hit)
    return list(unique.values())[:limit]


def _summarize(traces: list[dict]) -> dict:
    stats = [trace["scores"] for trace in traces]
    return {
        "n": len(traces),
        "overall": aggregate(stats),
        "by_group": {
            name: {"n": len(items), **aggregate([t["scores"] for t in items])}
            for name, group in itertools.groupby(
                sorted(traces, key=lambda row: row["group"]), key=lambda row: row["group"]
            )
            if (items := list(group))
        },
    }


def _paired(runs: dict, bootstrap: int, seed: int) -> dict:
    if "hybrid" not in runs or not bootstrap:
        return {}
    aligned = {mode: {t["id"]: t["scores"] for t in rows} for mode, rows in runs.items()}
    comparisons = {}
    for mode in sorted(aligned.keys() - {"hybrid"}):
        common = sorted(aligned[mode].keys() & aligned["hybrid"].keys())
        if common:
            comparisons[f"hybrid - {mode}"] = {
                "n": len(common),
                **{
                    metric: paired_delta(
                        [aligned["hybrid"][qid][metric] for qid in common],
                        [aligned[mode][qid][metric] for qid in common],
                        bootstrap,
                        seed,
                    )
                    for metric in ("recall@k", "ndcg@k")
                },
            }
    return comparisons


def _fingerprint(docs: list[Document], queries: list[Query]) -> str:
    h = hashlib.sha256()
    for doc in docs:
        h.update(doc.key.encode())
        h.update(hashlib.sha256(doc.path.read_bytes()).digest())
    for query in queries:
        h.update(str((query.key, query.targets, query.facts, query.text)).encode())
        if query.media:
            h.update(hashlib.sha256(query.media.read_bytes()).digest())
    return h.hexdigest()


def _qa(kb, principal: Principal, query: Query, keys: dict[str, str], threshold: float) -> dict:
    started = time.perf_counter()
    result = kb.answer(principal, query.text, collection="benchmark")
    elapsed = time.perf_counter() - started
    refs = []
    for citation in result["citations"]:
        # Dereference all cited evidence against the same authorization and check locations.
        resolved = _locate(kb.evidence(principal, citation["id"]), keys)
        if _locate(citation, keys) != resolved:
            raise ValueError("Citation mismatch")
        refs.append(resolved)
    scores = answer_scores(query, result["answer"], result["grounded"], refs, threshold)
    return {
        "id": query.key,
        "group": query.group,
        "citations": refs,
        "scores": {**scores, "ms": elapsed * 1000},
    }


def run(
    root: Path,
    docs: list[Document],
    queries: list[Query],
    *,
    suite: str,
    modes: list[str],
    k: int,
    threshold: float,
    seed: int,
    bootstrap: int,
    qa: bool,
    trace: bool,
    details: dict | None = None,
    index_queries: list[Query] | None = None,
) -> dict:
    if not docs or not queries or not modes:
        raise ValueError("Missing documents, queries or modes")
    if len({q.key for q in queries}) != len(queries) or len({d.key for d in docs}) != len(docs):
        raise ValueError("Duplicate benchmark identity")
    if not 0 < k <= 100 or not 0 < threshold <= 1 or bootstrap < 0:
        raise ValueError("Invalid rank, IoU or bootstrap parameter")
    sys_info = {
        "python": platform.python_version(),
        "os": platform.system(),
        "omnimind": __version__,
        "reranker_configured": bool(os.getenv("OMNIMIND_RERANK_MODEL")),
        "chat_configured": bool(os.getenv("OMNIMIND_ANSWER_URL")),
        "asr_configured": bool(os.getenv("OMNIMIND_ASR_MODEL")),
        "ocr_requested": os.getenv("OMNIMIND_OCR", "").casefold() in {"1", "true", "on", "frames"},
        "vlm_configured": bool(os.getenv("OMNIMIND_VLM_URL")),
        "packages": {
            name: importlib.metadata.version(name)
            for name in ("av", "numpy", "Pillow", "pypdfium2")
        },
    }
    fingerprint = _fingerprint(docs, queries)
    # ESC-50 text probes reuse the exact same unlabeled WAV index as sound probes.
    # The comparison fingerprint still distinguishes the two retrieval tasks.
    index_id = _fingerprint(docs, index_queries) if index_queries is not None else fingerprint
    rng = random.Random(seed)
    docs, queries = list(docs), list(queries)
    rng.shuffle(docs)
    rng.shuffle(queries)
    principal = Principal("bench", frozenset({"benchmark"}), True)
    keys = {}
    stats = {}
    kb, bm25 = None, None
    if "bm25" in modes:
        started = time.perf_counter()
        bm25 = BM25(docs)
        stats["bm25_seconds"] = round(time.perf_counter() - started, 3)
    if set(modes) - {"bm25"} or qa and any(q.facts is not None for q in queries):
        from omnimind.core import KnowledgeBase

        started = time.perf_counter()
        marker = root / ".benchmark-index"
        if root.exists():
            if not marker.is_file() or marker.read_text() != index_id:
                raise ValueError("Index mismatch. Choose an empty NEW benchmark path.")
        else:
            root.mkdir(parents=True, exist_ok=False)
            marker.write_text(index_id)
        kb = KnowledgeBase(root)
        indexed = {r["source"]: r for r in kb.documents(principal, "benchmark")}
        if indexed.keys() - {d.path.name for d in docs}:
            raise ValueError("Unexpected documents in benchmark index")
        stats["previously_indexed"] = len(indexed)
        print(f"Indexing {len(docs)} files ({len(indexed)} cached)", file=sys.stderr, flush=True)
        segments = 0
        # Keep one open connection to avoid a last-connection checkpoint per document.
        with kb.connection():
            for i, doc in enumerate(docs, 1):
                data = indexed.get(doc.path.name) or kb.ingest(
                    principal,
                    doc.path,
                    "benchmark",
                    title=doc.title or doc.path.name,
                    source=doc.path.name,
                )
                if indexed and (
                    data["sha256"] != hashlib.sha256(doc.path.read_bytes()).hexdigest()
                    or data["title"] != (doc.title or doc.path.name)
                ):
                    raise ValueError("Cached content or title mismatch")
                if data["id"] in keys:
                    raise ValueError("Unexpected merged documents")
                keys[data["id"]] = doc.key
                segments += data["segments"]
                if i % 500 == 0:
                    print(f"Indexed {i} / {len(docs)}", file=sys.stderr, flush=True)
        stats.update(
            {
                "segments": segments,
                "omnimind_seconds": round(time.perf_counter() - started, 3),
                "encoder": getattr(
                    getattr(kb, "encoder", None), "name", os.getenv("OMNIMIND_ENCODER", "local")
                ),
            }
        )
    timelines: dict[str, list[dict]] = {mode: [] for mode in modes}
    answers = []
    doc_rank = suite in {"beir", "esc50"}
    limit = min(k * 5, 100) if doc_rank else k
    try:
        for query in queries:
            # No-answer cases belong exclusively to the abstention test. A media-only
            # query has no input for a lexical model. Do not manufacture a text prompt.
            active = [m for m in modes if m not in ("lexical", "bm25") or query.text]
            rng.shuffle(active)
            for mode in active if query.targets else ():
                started = time.perf_counter()
                if mode == "bm25":
                    hits = bm25.search(query.text, limit)
                else:
                    results = kb.search(
                        principal,
                        query.text,
                        collection="benchmark",
                        media=query.media,
                        limit=limit,
                        mode=mode,
                    )
                    hits = [_locate(hit, keys) for hit in results]
                if doc_rank:
                    hits = _dedup_docs(hits, k)
                elapsed = time.perf_counter() - started
                scores = rank_scores(hits, query.targets, k, threshold)
                timelines[mode].append(
                    {
                        "id": query.key,
                        "group": query.group,
                        "top": hits[:k],
                        "scores": {**scores, "ms": elapsed * 1000},
                    }
                )
        if qa:
            for query in queries:
                if query.facts is not None:
                    answers.append(_qa(kb, principal, query, keys, threshold))
    finally:
        if hasattr(kb, "close"):
            kb.close()
    report = {
        "protocol": 2,
        "suite": suite,
        "details": details or {},
        "fingerprint": fingerprint,
        "documents": len(docs),
        "queries": len(queries),
        "rank_unit": "document" if doc_rank else "evidence",
        "k": k,
        "candidates": limit,
        "min_tiou": threshold,
        "seed": seed,
        "bootstrap_samples": bootstrap,
        "system": sys_info,
        "index": stats,
        "retrieval": {mode: _summarize(rows) for mode, rows in timelines.items()},
        "paired_95pct": _paired(timelines, bootstrap, seed),
        "qa": _summarize(answers),
    }
    if trace:
        report["trace"] = {"retrieval": timelines, "qa": answers}
    return report
