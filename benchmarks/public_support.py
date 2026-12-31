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
from time import perf_counter, perf_counter_ns
from unittest.mock import patch

import numpy as np
from filelock import FileLock

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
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


def _rank(kb, allowed, query, mode):
    t = perf_counter_ns()
    hits = kb.search(READER, query, collection="tex", mode=mode, limit=K, group_by="document")
    duration = perf_counter_ns() - t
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
):
    if max_new is not None and (not index_only or max_new < 1):
        raise ValueError("Use --max-new with --index-only and a positive count")
    if type(cache_mb) is not int or not 0 <= cache_mb <= 65536:
        raise ValueError("Expected a vector cache in 0..65536 MiB")
    config = _configuration(encoder, gemma_path, device, dtype)
    config["OMNIMIND_CACHE_MB"] = str(cache_mb)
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
            report.update(_measure(kb, panel, allowed))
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
    mode = parser.add_mutually_exclusive_group()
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
    raw = json.dumps(evaluate(**args), indent=2, sort_keys=True, allow_nan=False)
    if output:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(raw + "\n", encoding="utf8", newline="\n")
    else:
        print(raw)


if __name__ == "__main__":
    main()
