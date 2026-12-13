"""Rank official ViDoRe V3 Markdown pages on CPU. Scoring is a separate command."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import random
import re
import statistics
import tempfile
from collections import Counter, defaultdict
from pathlib import Path
from unittest.mock import patch

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

from .baseline import _terms
from .vidore_data import SPLITS, load_inputs

LIMIT = 100
METHODS = ("whole", "lexical", "dense", "hybrid", "rrf")
OWNER = Principal("trial", frozenset({"pages"}), True)
READER = Principal("trial", frozenset({"pages"}))
NEUTRAL = "·"
# See docs/rerank.md for the quantized AVX2 model and pinned upstream revision.
RERANKER = {
    "model.onnx": "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
    "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
}


def _opaque(pid):
    return hashlib.sha256(("page-rank-v1\x00" + pid).encode()).hexdigest()


def _inputs(data_dir):
    rows, questions = load_inputs(data_dir, languages=("english",))
    pages = {
        str(r["corpus_id"]): re.sub(r"[\x00-\x08\x0b\x0e-\x1f]", " ", r["markdown"] or "").lstrip(
            "\ufeff"
        )
        for r in rows
    }
    queries = {str(q["query_id"]): q["query"].strip() for q in questions}
    if not pages or len(pages) != len(rows) or not queries or len(queries) != len(questions):
        raise ValueError("Expected unique page and query IDs and nonempty splits")
    if any(not 0 < len(text) <= 4096 for text in queries.values()):
        raise ValueError("Query outside the catalog's length limits")
    return {pid: pages[pid] for pid in sorted(pages, key=_opaque)}, queries


class PageBM25:
    """Same tokenizer and Okapi parameters as benchmarks.baseline, one row per page."""

    def __init__(self, pages):
        self.ids = list(pages)
        self.lengths = []
        self.postings = defaultdict(list)
        for i, text in enumerate(pages.values()):
            tokens = _terms(text)
            self.lengths.append(len(tokens))
            for term, count in Counter(tokens).items():
                self.postings[term].append((i, count))
        self.avg = sum(self.lengths) / len(self.lengths)

    def rank(self, query):
        score = Counter()
        for term in sorted(set(_terms(query))):
            rows = self.postings.get(term, ())
            n = len(rows)
            idf = math.log(1 + (len(self.ids) - n + 0.5) / (n + 0.5))
            for i, count in rows:
                factor = 0.25 + 0.75 * self.lengths[i] / self.avg
                score[i] += idf * count * 2.2 / (count + 1.2 * factor)
        return [self.ids[i] for i in sorted(score, key=lambda i: (-score[i], i))[:LIMIT]]


def rrf(whole, hybrid, tie):
    score = Counter()
    for order in (whole, hybrid):
        for rank, pid in enumerate(order[:LIMIT], 1):
            score[pid] += 1 / (60 + rank)
    return sorted(score, key=lambda i: (-score[i], tie[i]))[:LIMIT]


def _catalog(kb, pages, blank, scratch):
    if kb.encoder.name != "local-v2":
        raise RuntimeError("Expected local-v2")
    path = scratch / "input.md"
    docs = {}
    chunks = 0
    for pid, page in pages.items():
        raw = (NEUTRAL if pid in blank else page).encode()
        path.write_bytes(raw)
        doc = kb.ingest(OWNER, path, "pages", source=_opaque(pid), title=NEUTRAL)
        if doc["version"] != 1 or doc["sha256"] != hashlib.sha256(raw).hexdigest():
            raise ValueError("Unexpected document revision")
        docs[doc["id"]] = pid
        chunks += doc["segments"]
    if len(docs) != len(pages):
        raise ValueError("Missing page documents")
    return docs, chunks


def _grouped(kb, query, mode, pages, blank, docs):
    hits = kb.search(READER, query, collection="pages", mode=mode, group_by="document", limit=LIMIT)
    results = []
    for hit in hits:
        pid = docs[hit["document_id"]]
        if pid in blank:
            continue
        start, end = hit["meta"]["char_start"], hit["meta"]["char_end"]
        if (
            hit["source"] != _opaque(pid)
            or hit["title"] != NEUTRAL
            or hit["tags"]
            or pages[pid][start:end] != hit["text"]
        ):
            raise ValueError("Retrieved evidence does not match its page")
        results.append(pid)
    if len(set(results)) != len(results):
        raise ValueError("Duplicate page in grouped search")
    return results


def _rank(kb, pages, queries, blank, docs, reranker):
    tie = {pid: i for i, pid in enumerate(pages)}
    bm25 = PageBM25(pages)
    ranks = {m: {} for m in METHODS}
    for qid, text in queries.items():
        ranks["whole"][qid] = bm25.rank(text)
        for mode in ("lexical", "dense", "hybrid"):
            ranks[mode][qid] = _grouped(kb, text, mode, pages, blank, docs)
        ranks["rrf"][qid] = rrf(ranks["whole"][qid], ranks["hybrid"][qid], tie)
    if reranker is not None:
        os.environ["OMNIMIND_RERANK_MODEL"] = str(reranker.resolve())
        ranks["ce"] = {}
        for i, (qid, text) in enumerate(queries.items(), 1):
            ranks["ce"][qid] = _grouped(kb, text, "hybrid", pages, blank, docs)
            if i % 20 == 0:
                print(f"Reranked {i}/{len(queries)}", flush=True)
    return ranks


def _json(data):
    return (json.dumps(data, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()


def rank(data_dir: Path, run: Path, reranker: Path | None = None):
    """Create a fresh isolated catalog. Retain only page ID rankings and inventory."""
    if reranker is not None:
        for name, expected in RERANKER.items():
            with (reranker / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != expected:
                    raise ValueError(f"Unexpected SHA-256 for {name}")
    pages, queries = _inputs(data_dir)
    blank = {pid for pid, text in pages.items() if not text.strip()}
    run.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=run) as scratch, patch.dict(os.environ):
        for key in list(os.environ):
            if key.startswith("OMNIMIND_"):
                del os.environ[key]
        os.environ.update(
            OMNIMIND_ENCODER="local",
            OMNIMIND_ANN="exact",
            OMNIMIND_CACHE_MB="64",
            OMNIMIND_AUDIO_MODE="off",
            OMNIMIND_RERANK_THREADS="2",
        )
        kb = KnowledgeBase(Path(scratch) / "catalog")
        try:
            docs, chunks = _catalog(kb, pages, blank, Path(scratch))
            ranks = _rank(kb, pages, queries, blank, docs, reranker)
        finally:
            kb.close()
    return _write_run(data_dir, run, pages, queries, blank, chunks, ranks)


def _write_run(data_dir, run, pages, queries, blank, chunks, ranks):
    digests = {}
    for method, results in ranks.items():
        payload = _json(results)
        (run / f"{method}-ranks.json").write_bytes(payload)
        digests[method] = hashlib.sha256(payload).hexdigest()
    manifest = {
        "dataset": f"vidore/vidore_v3_{data_dir.name}",
        "revision": SPLITS[data_dir.name]["revision"],
        "split": "test",
        "language": "english",
        "queries": len(queries),
        "pages": len(pages),
        "chunks": chunks,
        "blank_pages": len(blank),
        "unique_texts": len(set(pages.values())),
        "rankings_sha256": digests,
        "reranker_sha256": RERANKER if "ce" in ranks else None,
    }
    (run / "manifest.json").write_bytes(_json(manifest))
    return manifest


def _paired(gold, scores, baseline):
    """Descriptive paired intervals. Group identical positive page/grade sets."""
    groups = defaultdict(list)
    diff = []
    for qid, judgments in gold.items():
        group = tuple(sorted((p, g) for p, g in judgments.items() if g > 0))
        delta = scores[qid] - baseline[qid]
        groups[group].append(delta)
        diff.append(delta)
    pairs = [(sum(v), len(v)) for v in groups.values()]
    rng = random.Random(20261213)
    samples = []
    for _ in range(5000):
        total = n = 0
        for value, size in rng.choices(pairs, k=len(pairs)):
            total += value
            n += size
        samples.append(total / n)
    samples.sort()
    return {
        "difference": statistics.mean(diff),
        "clusters": len(groups),
        "percentile_95": [samples[124], samples[4874]],
        "wins": sum(d > 1e-12 for d in diff),
        "losses": sum(d < -1e-12 for d in diff),
        "ties": sum(abs(d) <= 1e-12 for d in diff),
    }


def score(data_dir: Path, run: Path, *, verify_trec=False):
    """The only stage that opens relevance judgments."""
    from .vidore_score import evaluate, load_judgments, metrics_for_query, unique_object

    def read(payload):
        return json.loads(payload, object_pairs_hook=unique_object)

    meta = read((run / "manifest.json").read_bytes())
    pages, queries = _inputs(data_dir)
    blank = {pid for pid, text in pages.items() if not text.strip()}
    methods = METHODS + (("ce",) if meta["reranker_sha256"] is not None else ())
    if (
        meta["revision"] != SPLITS[data_dir.name]["revision"]
        or meta["dataset"] != f"vidore/vidore_v3_{data_dir.name}"
        or meta["split"] != "test"
        or meta["language"] != "english"
        or meta["pages"] != len(pages)
        or meta["queries"] != len(queries)
        or meta["blank_pages"] != len(blank)
        or meta["unique_texts"] != len(set(pages.values()))
        or meta["reranker_sha256"] not in (None, RERANKER)
        or set(meta["rankings_sha256"]) != set(methods)
    ):
        raise ValueError("Run inventory does not match this split")
    ranks = {}
    for method in methods:
        payload = (run / f"{method}-ranks.json").read_bytes()
        if hashlib.sha256(payload).hexdigest() != meta["rankings_sha256"][method]:
            raise ValueError(f"Ranking digest mismatch for {method}")
        rows = read(payload)
        if (
            not isinstance(rows, dict)
            or set(rows) != set(queries)
            or any(
                not isinstance(row, list)
                or len(row) > LIMIT
                or any(not isinstance(pid, str) or pid not in pages or pid in blank for pid in row)
                or len(set(row)) != len(row)
                for row in rows.values()
            )
        ):
            raise ValueError(f"Invalid or incomplete rankings for {method}")
        ranks[method] = rows
    _, _, gold = load_judgments(data_dir, ("english",))
    systems = {}
    for method, rows in ranks.items():
        metrics = evaluate(rows, data_dir, require_complete=True, verify_trec=verify_trec)
        scores = {qid: metrics_for_query(rows[qid], g)["ndcg_cut_10"] for qid, g in gold.items()}
        result = {**metrics["overall"], "nonempty": metrics["coverage"]["nonempty"]}
        if method == "whole":
            baseline = scores
        else:
            result["paired_ndcg10_vs_whole"] = _paired(gold, scores, baseline)
        if verify_trec:
            result["trec_max_abs_error"] = metrics["trec_max_abs_error"]
        systems[method] = result
    return {
        **meta,
        "positive_pairs": sum(g > 0 for row in gold.values() for g in row.values()),
        "blank_positive_pairs": sum(
            p in blank and g > 0 for row in gold.values() for p, g in row.items()
        ),
        "systems": systems,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="stage", required=True)
    generate = commands.add_parser("rank", help="Produce page ID rankings without reading qrels")
    generate.add_argument("--reranker", type=Path, help="Pinned mMARCO directory (optional)")
    assess = commands.add_parser("score", help="Score a complete run against the test judgments")
    assess.add_argument("--verify-trec", action="store_true")
    assess.add_argument("--output", type=Path, help="Write a new report file")
    for cmd in (generate, assess):
        cmd.add_argument("data_dir", type=Path)
        cmd.add_argument("run", type=Path)
    args = parser.parse_args()
    if args.stage == "rank":
        report = rank(args.data_dir, args.run, args.reranker)
    else:
        report = score(args.data_dir, args.run, verify_trec=args.verify_trec)
        if args.output:
            with args.output.open("xb") as f:
                f.write(_json(report))
    print(_json(report).decode(), end="")


if __name__ == "__main__":
    main()
