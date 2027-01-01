"""Offline BEIR CQADupStack TeX retrieval through the normal OmniMind catalog."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sqlite3
import sys
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter, perf_counter_ns, process_time_ns
from unittest.mock import patch

import numpy as np
from filelock import FileLock

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.rerank import BUDGETS
from omnimind.types import Principal
from omnimind.verify import verify

from .public_support_data import DATA, FILES, PROTOCOL, REL_REV, REPO, TEXT_REV, load
from .support import _latency

MODES = ("lexical", "hybrid", "dense")
K = 10
READER = Principal("forum", frozenset({"tex"}), subject="reader")
OWNER = Principal("forum", frozenset({"tex"}), write=True)
OTHERS = (Principal("other", frozenset({"tex"})), Principal("forum", frozenset({"drafts"})))


def _configuration(encoder, gemma_path, device, dtype):
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        HF_HUB_DISABLE_TELEMETRY="1",
        OMNIMIND_ENCODER=encoder,
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_CACHE_MB="256",
        OMNIMIND_ANN="exact",
    )
    if encoder == "gemma":
        if gemma_path is None or not Path(gemma_path).is_dir():
            raise ValueError("Supply an existing local --gemma-path for Gemma")
        if device not in ("cpu", "cuda") or dtype not in ("float32", "bfloat16"):
            raise ValueError("Unsupported Gemma profile")
        config.update(
            OMNIMIND_GEMMA_PATH=str(Path(gemma_path).resolve()),
            OMNIMIND_GEMMA_DEVICE=device,
            OMNIMIND_GEMMA_DTYPE=dtype,
            OMNIMIND_GEMMA_BATCH_SIZE="1",
        )
    elif encoder != "local" or gemma_path is not None or device != "cpu" or dtype != "float32":
        raise ValueError("Use the local defaults or opt into Gemma explicitly")
    return config


def _profile(root, profile):
    """Claim a new benchmark directory, never an existing unrecognized catalog."""
    root.mkdir(parents=True, exist_ok=True)
    path = root / "profile.json"
    if path.is_file():
        if json.loads(path.read_bytes()) != profile:
            raise ValueError("Index configuration changed. Use a new benchmark directory")
    else:
        if any(root.iterdir()):
            raise ValueError("Refusing to reuse an unrecognized directory")
        path.write_text(json.dumps(profile, sort_keys=True), encoding="utf8")


def _prefix(kb, documents):
    """The committed document rows, in insertion order, are the resume cursor."""
    verified = {}
    keys = iter(documents)
    with kb.connection() as db:
        for row in db.execute("SELECT * FROM documents ORDER BY rowid"):
            key = next(keys, None)
            if (
                key is None
                or key != row["source"]
                or row["tenant"] != OWNER.tenant
                or row["collection"] != "tex"
                or row["title"] != "Q"
                or row["tags"] != "[]"
                or row["version"] != 1
                or row["retired_at"] is not None
                or row["suffix"] != ".txt"
                or row["modality"] != "text"
                or row["digest"] != hashlib.sha256(documents[key].encode("utf8")).hexdigest()
            ):
                raise ValueError("Catalog contains unexpected posts, order or revisions")
            verified[row["id"]] = key
    return verified


def _index(kb, documents, *, max_new=None):
    start = perf_counter()
    initial = _prefix(kb, documents)
    before = len(initial)
    total = len(documents)
    stop = total if max_new is None else min(total, before + max_new)
    print(f"Catalog {before}/{total}. Target {stop}.", file=sys.stderr, flush=True)
    with tempfile.TemporaryDirectory(dir=kb.root.parent) as staging:
        path = Path(staging) / "post.txt"
        for i, key in enumerate(documents, 1):
            if i <= before:
                continue
            if i > stop:
                break
            path.write_bytes(documents[key].encode("utf8"))
            result = kb.ingest(OWNER, path, "tex", source=key, title="Q")
            if result["version"] != 1 or not result["segments"]:
                raise RuntimeError("Unexpected publication")
            if i % 250 == 0 or i == stop:
                print(
                    f"Indexed {i}/{total} in {perf_counter() - start:.1f}s",
                    file=sys.stderr,
                    flush=True,
                )
    allowed = _prefix(kb, documents)
    if len(allowed) != stop:
        raise RuntimeError("Unexpected committed count")
    # Check the original hashes, segment counts, FTS rows and vector norms before scoring.
    checks = verify(kb.root, READER, quick=stop != total)
    if not checks["ok"] or checks["revisions"] != stop:
        raise RuntimeError("Benchmark catalog failed verification")
    return allowed, {
        "resumed_documents": before,
        "new_documents": stop - before,
        "segments": checks["segments"],
        "complete": stop == total,
        "elapsed_s": round(perf_counter() - start, 3),
    }


def _score(ids, relevant):
    if not relevant or len(ids) > K or len(ids) != len(set(ids)):
        raise ValueError("Expected distinct top-ten posts and at least one judgment")
    ranks = [i for i, key in enumerate(ids, 1) if key in relevant]
    gains = sum(1 / math.log2(r + 1) for r in ranks)
    ideal = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), K)))
    return {
        "hit@1": int(1 in ranks),
        "hit@10": int(bool(ranks)),
        "recall@10": len(ranks) / len(relevant),
        "mrr@10": 1 / ranks[0] if ranks else 0.0,
        "ndcg@10": gains / ideal,
    }


def _rank(kb, allowed, query, mode, *, reranked=False, capture=None):
    cpu = process_time_ns() if capture is not None else 0
    t = perf_counter_ns()
    hits = kb.search(READER, query, collection="tex", mode=mode, limit=K, group_by="document")
    duration = perf_counter_ns() - t
    if capture is not None:
        capture.update(cpu=process_time_ns() - cpu, hits=hits)
    if (
        mode == "hybrid"
        and len(hits) >= 2
        and any(("cross_encoder" in h["scores"]) != reranked for h in hits)
    ):
        raise RuntimeError("Expected cross-encoder scores only on the reranked arm")
    ids = []
    for h in hits:
        key = allowed.get(h["document_id"])
        if (
            key is None
            or h["source"] != key
            or not h["is_current"]
            or h["version"] != 1
            or h["collection"] != "tex"
        ):
            raise RuntimeError("An unauthorized or unexpected post entered the ranking")
        ids.append(key)
    if hits:
        first = hits[0]
        resolved = kb.evidence(READER, first["id"])
        if any(
            first[k] != resolved[k]
            for k in ("id", "document_id", "source", "text", "version", "is_current")
        ):
            raise RuntimeError("Inconsistent first citation")
    return ids, duration


def _grants(kb, panel, allowed):
    first = next(iter(allowed))
    eid = kb.segments(READER, first, limit=1)[0]["id"]
    query = next(iter(panel.questions.values()))
    for other in OTHERS:
        try:
            kb.evidence(other, eid)
        except (PermissionError, KeyError):
            pass
        else:
            raise RuntimeError("An unrelated reader could access a citation")
        for mode in MODES:
            if kb.search(other, query, mode=mode, limit=K, group_by="document"):
                raise RuntimeError("An unrelated reader could retrieve a post")
    return {
        "denied_citation_reads": len(OTHERS),
        "empty_out_of_scope_searches": len(OTHERS) * len(MODES),
    }


def _paired(deltas):
    """Percentile interval for the mean per-question change at a fixed corpus."""
    if not deltas:
        raise ValueError("Need at least one paired query")
    values = np.asarray(deltas, dtype=np.float64)
    rng = np.random.default_rng(20261231)
    draws = np.concatenate(
        [
            values[rng.integers(len(values), size=(100, len(values)))].mean(axis=1)
            for _ in range(100)
        ]
    )
    return {
        "mean_delta": round(float(values.mean()), 8),
        "resamples": len(draws),
        "interval_95": [round(float(v), 8) for v in np.quantile(draws, [0.025, 0.975])],
    }


def _measure(kb, panel, allowed):
    times = {mode: [] for mode in MODES}
    totals = {mode: Counter() for mode in MODES}
    decisions = Counter()
    deltas = []
    for i, (qid, question) in enumerate(panel.questions.items()):
        shift = i % len(MODES)
        scores = {}
        for mode in MODES[shift:] + MODES[:shift]:
            ids, duration = _rank(kb, allowed, question, mode)
            times[mode].append(duration)
            metric = _score(ids, panel.relevant[qid])
            scores[mode] = metric["ndcg@10"]
            totals[mode].update(metric)
        diff = scores["hybrid"] - scores["lexical"]
        decisions["hybrid" if diff > 0 else "lexical" if diff < 0 else "tie"] += 1
        deltas.append(diff)
        if (i + 1) % 50 == 0:
            print(f"Scored {i + 1}/{len(panel.questions)} questions", file=sys.stderr, flush=True)
    n = len(panel.questions)
    return {
        "methods": {
            m: {
                **{k: round(v / n, 8) for k, v in totals[m].items()},
                "latency": _latency(times[m]),
            }
            for m in MODES
        },
        "hybrid_minus_lexical_ndcg_at_10": _paired(deltas),
        "paired_ndcg_at_10_wins": {m: decisions[m] for m in ("lexical", "hybrid", "tie")},
    }


_RERANK_FILES = {
    "tokenizer.json": "62c24cdc13d4c9952d63718d6c9fa4c287974249e16b7ade6d5a85e7bbb75626",
    "model.onnx": "6c2513767fb63d008a4377bef7a7a3555433d9436342bb53e35a3a72ffc52d4b",
}


def _rerank_profile(path):
    """Use only the published CPU profile so runs do not silently change models."""
    for name, expected in _RERANK_FILES.items():
        with (path / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != expected:
                raise ValueError(f"Reranker checksum mismatch for {name}. See docs/rerank.md")
    from importlib.metadata import version

    from omnimind.rerank import _load_model

    _load_model.cache_clear()
    return {
        "revision": "1427fd652930e4ba29e8149678df786c240d8825",
        "sha256": dict(_RERANK_FILES),
        "threads": 1,
        "onnxruntime": version("onnxruntime"),
        "tokenizers": version("tokenizers"),
    }


def _compare_reranker(kb, panel, allowed, path):
    """Alternate the order of two hybrid searches on the same verified catalog."""
    env = {"OMNIMIND_RERANK_MODEL": str(path.resolve()), "OMNIMIND_RERANK_THREADS": "1"}
    with patch.dict(os.environ, env):
        for principal in OTHERS:
            query = next(iter(panel.questions.values()))
            if kb.search(principal, query, mode="hybrid", group_by="document", limit=K):
                raise RuntimeError("Reranked search returned an out-of-scope post")
    methods = ("hybrid", "reranked")
    times = {name: [] for name in methods}
    totals = {name: Counter() for name in methods}
    wins = Counter()
    deltas = []
    changed = reranked = 0
    for i, (qid, question) in enumerate(panel.questions.items()):
        scores, results = {}, {}
        for name in methods[::-1] if i % 2 else methods:
            enabled = name == "reranked"
            with patch.dict(os.environ, env if enabled else {}):
                ids, duration = _rank(kb, allowed, question, "hybrid", reranked=enabled)
            scores[name] = _score(ids, panel.relevant[qid])
            results[name] = ids
            times[name].append(duration)
            totals[name].update(scores[name])
        if len(results["reranked"]) >= 2:
            reranked += 1
        changed += results["hybrid"] != results["reranked"]
        delta = scores["reranked"]["ndcg@10"] - scores["hybrid"]["ndcg@10"]
        wins["reranked" if delta > 0 else "hybrid" if delta < 0 else "tie"] += 1
        deltas.append(delta)
        if (i + 1) % 16 == 0:
            print(f"Paired {i + 1}/{len(panel.questions)} queries", file=sys.stderr, flush=True)
    if not reranked:
        raise RuntimeError("No query yielded two candidates for cross-encoding")
    return {
        "protocol": "omnimind-beir-tex-rerank-v1",
        "methods": {
            name: {
                **{key: round(value / len(deltas), 8) for key, value in totals[name].items()},
                "latency": _latency(times[name]),
            }
            for name in methods
        },
        "pairs_with_cross_encoder_scores": reranked,
        "changed_top_ten": changed,
        "empty_out_of_scope_reranked_searches": len(OTHERS),
        "reranked_minus_hybrid_ndcg_at_10": _paired(deltas),
        "paired_ndcg_at_10_wins": {k: wins[k] for k in (*methods, "tie")},
    }


def _compare_fts(kb, panel, allowed):
    """Alternate both SQL paths on the same queries. Keep only aggregate timings."""
    from omnimind import retrieval

    normal = retrieval._lexical

    def search(query, mode, plan):
        attempts = 0

        def route(*args, window=True):
            nonlocal attempts
            attempts += window
            return normal(*args, window=window and plan == "score_first")

        capture = {}
        with patch.object(retrieval, "_lexical", route):
            ids, wall = _rank(kb, allowed, query, mode, capture=capture)
        if attempts != 1:
            raise RuntimeError("Expected one initial FTS window per search")
        return ids, capture["hits"], (wall, capture["cpu"])

    return _paired_search(
        panel, search, "fts", ("lexical", "hybrid"), ("join_first", "score_first")
    )


def _compare_channels(kb, panel, allowed):
    """Compare full projection and exact channel selection with the same local vectors."""
    from omnimind._embeddings.local import _TEXT, LocalEncoder

    normal = kb.encoder.similarities
    pure = Counter()

    def search(query, mode, plan):
        first = None
        measure = LocalEncoder._all_channels if plan == "full" else normal

        def track(rows, probes):
            nonlocal first
            if first is None:
                first = not probes[:, _TEXT:].any()
            return measure(rows, probes)

        capture = {}
        with patch.object(kb.encoder, "similarities", track):
            ids, wall = _rank(kb, allowed, query, mode, capture=capture)
        if first is None:
            raise RuntimeError("Expected local similarity scores")
        if plan == "selected" and first:
            pure[mode] += 1
        return ids, capture["hits"], (wall, capture["cpu"])

    return _paired_search(
        panel, search, "channels", ("dense", "hybrid"), ("full", "selected"), pure=pure
    )


def _compare_repeats(kb, panel, allowed):
    """Independently seed one entry, then replay with and without that entry in both orders."""
    from omnimind.candidate_cache import CandidateCache

    retriever = kb._retriever
    if retriever.candidate_cache.capacity:
        raise RuntimeError("The repeat control needs the candidate cache disabled")
    enabled = read = None
    disabled = retriever.candidate_cache
    reused = 0

    def must_hit(key, collect):
        def unexpected():
            raise RuntimeError("The repeated search missed its primed entry")

        nonlocal reused
        reused += 1
        return read(key, unexpected)

    def prime(query, mode):
        # A fresh cache per pair prevents reuse from earlier questions.
        nonlocal enabled, read
        with patch.dict(os.environ, OMNIMIND_CANDIDATE_CACHE_ENTRIES="1"):
            enabled = CandidateCache(300)
        read = enabled.read
        capture = {}
        with patch.object(retriever, "candidate_cache", enabled):
            ids, _ = _rank(kb, allowed, query, mode, capture=capture)
        return ids, capture["hits"]

    def search(query, mode, plan):
        active = plan == "reuse"
        capture = {}
        before = reused
        with (
            patch.object(retriever, "candidate_cache", enabled if active else disabled),
            patch.object(enabled, "read", must_hit),
        ):
            ids, wall = _rank(kb, allowed, query, mode, capture=capture)
        if reused - before != int(active):
            raise RuntimeError("Unexpected number of candidate cache hits")
        return ids, capture["hits"], (wall, capture["cpu"])

    report = _paired_search(panel, search, "repeats", MODES, ("rescan", "reuse"), prime=prime)
    return {
        **report,
        "priming_calls_per_pair": 1,
        "candidate_cache_entries": 1,
        "candidate_cache_ttl_s": 300,
    }


def _paired_search(panel, search, label, modes, plans, *, pure=None, prime=None):
    left, right = plans
    samples = {mode: {plan: [] for plan in plans} for mode in modes}
    matched = Counter()
    hits = Counter()
    # Prime vector blocks and SQLite's file cache without charging the first arm.
    warm = next(iter(panel.questions.values()))
    for mode in modes:
        if prime is not None:
            prime(warm, mode)
        for plan in plans:
            search(warm, mode, plan)
    if pure is not None:
        pure.clear()
    for i, query in enumerate(panel.questions.values()):
        for mode in modes if i % 4 < 2 else modes[::-1]:
            seed = prime(query, mode) if prime is not None else None
            observed = []
            for plan in plans if i % 2 == 0 else plans[::-1]:
                ids, evidence, pair = search(query, mode, plan)
                observed.append((ids, evidence))
                samples[mode][plan].append(pair)
            if observed[0] != observed[1] or (seed is not None and seed != observed[0]):
                raise RuntimeError("Search paths returned different ordered evidence or scores")
            matched[mode] += 1
            hits[mode] += len(ids)
        if (i + 1) % 16 == 0:
            print(
                f"Paired {label.upper()} {i + 1}/{len(panel.questions)}",
                file=sys.stderr,
                flush=True,
            )
    report = {}
    for mode in modes:
        result = {"equal_rankings": matched[mode], "equal_hits": hits[mode]}
        if pure is not None:
            result["text_only_queries"] = pure[mode]
        for col, measure in enumerate(("wall", "cpu")):
            times = {p: [x[col] for x in samples[mode][p]] for p in plans}
            deltas = [(b - a) / 1e6 for a, b in zip(times[left], times[right], strict=True)]
            result[measure] = {
                **{p: _latency(times[p]) for p in plans},
                f"{right}_minus_{left}_ms": _paired(deltas),
            }
        report[mode] = result
    return {
        "protocol": f"omnimind-beir-tex-{label}-v1",
        "paired_search": report,
        "warmup_per_mode_and_plan": 1,
    }


def evaluate(
    *,
    data=DATA,
    corpus="sample",
    queries="sample",
    encoder="local",
    gemma_path=None,
    device="cpu",
    dtype="float32",
    index_only=False,
    max_new=None,
    check_data=False,
    cache_mb=256,
    compare_rerank=None,
    rerank_budget=None,
    compare_fts=False,
    compare_channels=False,
    compare_repeats=False,
):
    if max_new is not None and (not index_only or max_new < 1):
        raise ValueError("Use --max-new with --index-only and a positive count")
    if type(cache_mb) is not int or not 0 <= cache_mb <= 65536:
        raise ValueError("Expected a vector cache in 0..65536 MiB")
    config = _configuration(encoder, gemma_path, device, dtype)
    config["OMNIMIND_CACHE_MB"] = str(cache_mb)
    if compare_repeats and (
        index_only
        or check_data
        or compare_rerank is not None
        or compare_fts
        or compare_channels
        or encoder != "local"
    ):
        raise ValueError("Repeat comparison requires local retrieval on the scored queries")
    if compare_channels and (
        index_only or check_data or compare_rerank is not None or compare_fts or encoder != "local"
    ):
        raise ValueError("Channel comparison requires local retrieval on the scored queries")
    if compare_fts and (
        index_only or check_data or compare_rerank is not None or encoder != "local"
    ):
        raise ValueError("FTS comparison requires local retrieval on the scored queries")
    if rerank_budget is not None and (compare_rerank is None or rerank_budget not in BUDGETS):
        raise ValueError("Use --rerank-budget full or compact with --compare-rerank")
    if compare_rerank is not None:
        if check_data or index_only or encoder != "local":
            raise ValueError("Rerank comparison requires local retrieval on the scored queries")
        budget = rerank_budget or "full"
        config["OMNIMIND_RERANK_BUDGET"] = budget
        rerank_profile = {
            **_rerank_profile(compare_rerank),
            "budget": budget,
            "max_candidates": BUDGETS[budget].candidates,
            "max_pair_tokens": BUDGETS[budget].tokens,
        }
    panel = load(data, corpus, queries)
    manifest = panel.manifest()
    report = {
        "protocol": PROTOCOL,
        "corpus": corpus,
        "query_set": queries,
        "vector_cache_mib": cache_mb,
        "panel": manifest,
        "sources": [f"{REPO}/tree/{TEXT_REV}/tex", f"{REPO}-qrels/tree/{REL_REV}/tex"],
        "sha256": FILES,
        "omnimind": __version__,
        "python": platform.python_version(),
        "sqlite": sqlite3.sqlite_version,
    }
    if check_data:
        return report
    name = f"{corpus}-local" if encoder == "local" else f"{corpus}-gemma-{device}-{dtype}"
    directory = data / "indexes" / name
    directory.parent.mkdir(exist_ok=True)
    with FileLock(str(directory) + ".lock", timeout=0), patch.dict(os.environ, config, clear=True):
        model = Encoder()
        profile = {
            "protocol": PROTOCOL,
            "encoder": model.name,
            "device": device,
            "files": FILES,
            "document_order_sha256": manifest["document_order_sha256"],
        }
        _profile(directory, profile)
        with closing(KnowledgeBase(directory / "catalog", encoder=model)) as kb:
            allowed, run = _index(kb, panel.documents, max_new=max_new)
            report.update(encoder=model.name, device=device, index=run)
            if index_only:
                return report
            report["access"] = _grants(kb, panel, allowed)
            if compare_repeats:
                report.update(_compare_repeats(kb, panel, allowed))
            elif compare_channels:
                report.update(_compare_channels(kb, panel, allowed))
            elif compare_fts:
                report.update(_compare_fts(kb, panel, allowed))
            elif compare_rerank is None:
                report.update(_measure(kb, panel, allowed))
            else:
                report["reranker"] = rerank_profile
                report.update(_compare_reranker(kb, panel, allowed, compare_rerank))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--cache-mb", type=int, default=256)
    parser.add_argument("--corpus", choices=["sample", "full"], default="sample")
    parser.add_argument("--queries", choices=["sample", "all"], default="sample")
    parser.add_argument("--encoder", choices=["local", "gemma"], default="local")
    parser.add_argument("--gemma-path", type=Path)
    parser.add_argument("--device", choices=["cpu", "cuda"], default="cpu")
    parser.add_argument("--dtype", choices=["float32", "bfloat16"], default="float32")
    parser.add_argument(
        "--rerank-budget",
        choices=tuple(BUDGETS),
        help="Window and token limits for --compare-rerank (default: full)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--compare-rerank",
        type=Path,
        metavar="MODEL_DIR",
        help="Compare two hybrid runs on local-v2 with the pinned ONNX model",
    )
    mode.add_argument(
        "--compare-fts",
        action="store_true",
        help="Time both lexical query plans and require identical ordered search results",
    )
    mode.add_argument(
        "--compare-channels",
        action="store_true",
        help="Time local vector projection with and without skipping unused media channels",
    )
    mode.add_argument(
        "--compare-repeats",
        action="store_true",
        help="Verify and time an immediate repeat search with and without candidate reuse",
    )
    mode.add_argument("--index-only", action="store_true")
    mode.add_argument("--check-data", action="store_true")
    parser.add_argument("--max-new", type=int)
    parser.add_argument("--output", type=Path)
    args = vars(parser.parse_args())
    output = args.pop("output")
    if output:
        dest = output.resolve()
        if dest in {(args["data"] / p).resolve() for p in FILES} or dest.is_relative_to(
            (args["data"] / "indexes").resolve()
        ):
            parser.error("Use a report location separate from the source files and indexes")
        if args["compare_rerank"] and dest.is_relative_to(args["compare_rerank"].resolve()):
            parser.error("Use a report location outside the model directory")
    raw = json.dumps(evaluate(**args), indent=2, sort_keys=True, allow_nan=False)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(raw + "\n", encoding="utf8", newline="\n")
    else:
        print(raw)


if __name__ == "__main__":
    main()
