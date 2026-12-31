"""Compare two trusted source trees on one frozen fixture and one USearch graph."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sqlite3
import subprocess
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from . import scale

_ROOT = Path(__file__).resolve().parents[1]
_ORDER = ("previous", "current", "current", "previous")
_WORKER = """
import sys
sys.path[:0] = sys.argv[1:3]
from benchmarks.ann_pair import _worker
_worker()
"""


def _graph(folder):
    files = sorted((folder / "ann-v1").glob("*/*.usearch"))
    if not files:
        raise RuntimeError("No USearch graph")
    return dict(
        shards=len(files),
        bytes=sum(f.stat().st_size for f in files),
        sha256=hashlib.sha256(scale._json([scale._sha(f) for f in files])).hexdigest(),
    )


def _worker():
    import usearch

    from omnimind import ann, retrieval

    source = Path(sys.argv[1])
    if not Path(retrieval.__file__).resolve().is_relative_to(source):
        raise RuntimeError("Loaded the wrong implementation")
    opts = json.load(sys.stdin)
    folder = Path(opts["folder"])
    rows = opts["rows"]
    targets = scale._schedule(rows, opts["calls"])
    engine = os.environ["OMNIMIND_ANN"]
    grouping = opts.get("group_by", "evidence")
    approx = engine == "usearch"
    measured = 0
    candidates = ann.candidates

    def require_graph(*args, **kwargs):
        nonlocal measured
        ids = candidates(*args, **kwargs)
        if ids is None:
            raise RuntimeError("Unexpected exact fallback")
        measured += 1
        return ids

    result = dict(
        version=scale.__version__,
        engine=engine,
        usearch=usearch.__version__,
        retrieval_sha256=scale._sha(Path(retrieval.__file__)),
        targets_sha256=hashlib.sha256(scale._json(targets)).hexdigest(),
        modes={},
    )
    with (
        closing(scale.KnowledgeBase(folder, encoder=scale._Encoder(opts["dim"]))) as kb,
        patch.object(ann, "candidates", require_graph),
    ):
        for mode in ("dense", "hybrid"):
            first = scale._measure(kb, mode, [0], rows, 1, approx, group_by=grouping)
            rankings = []
            warm = scale._measure(
                kb, mode, targets, rows, 1, approx, collect=rankings, group_by=grouping
            )
            result["modes"][mode] = dict(first=first, warm=warm, rankings=rankings)
    if measured != (2 * (1 + len(targets)) if approx else 0):
        raise RuntimeError("Unexpected candidate search count")
    result["graph_queries"] = measured
    print(json.dumps(result, allow_nan=False))


def _run(src, engine, opts, cache_mb):
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    env.update(
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
        OMNIMIND_CACHE_MB=str(cache_mb),
        OMNIMIND_ANN=engine,
        OMNIMIND_ANN_MIN_ROWS="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_AUDIO_MODE="off",
    )
    data = subprocess.run(
        [sys.executable, "-I", "-B", "-X", "utf8", "-c", _WORKER, str(src), str(_ROOT)],
        input=scale._json(opts),
        env=env,
        stdout=subprocess.PIPE,
        check=True,
    )
    return json.loads(data.stdout)


def _agreement(reference, candidate):
    if not reference or len(reference) != len(candidate):
        raise ValueError("Unpaired results")
    matched = possible = same = 0
    for a, b in zip(reference, candidate, strict=True):
        if len(set(a)) != len(a) or len(set(b)) != len(b):
            raise ValueError("Duplicate results")
        matched += len(set(a) & set(b))
        possible += len(a)
        same += a == b
    return dict(
        matching_ids=matched,
        exact_ids=possible,
        identical_lists=same,
        overlap=round(matched / possible, 6) if possible else None,
    )


def _summarize(trials):
    references = trials[0]["modes"]
    expected = trials[0]["targets_sha256"]
    for entry in trials:
        if (
            entry["targets_sha256"] != expected
            or entry["usearch"] != trials[0]["usearch"]
            or entry["modes"].keys() != references.keys()
        ):
            raise RuntimeError("Unpaired trial")
        for name, stats in entry["modes"].items():
            stats["vs_previous_exact"] = _agreement(references[name]["rankings"], stats["rankings"])
    for entry in trials:
        for stats in entry["modes"].values():
            del stats["rankings"]


def evaluate(root, previous_src, *, calls=32, cache_mb=320, exact_only=None):
    if exact_only not in {None, "evidence", "document"}:
        raise ValueError("Choose an exact retrieval grouping")
    if not 4 <= calls <= 4096 or not 0 <= cache_mb <= 65536:
        raise ValueError("Invalid call count or memory budget")
    sources = {"previous": previous_src.resolve(strict=True), "current": _ROOT / "src"}
    for src in sources.values():
        if not (src / "omnimind" / "retrieval.py").is_file():
            raise ValueError("Use a trusted checkout's src directory")
    trials = []
    graph = None
    with tempfile.TemporaryDirectory(prefix="ab-", dir=root.parent) as tmp:
        folder = Path(tmp)
        seal = scale._copy(root, folder)
        opts = dict(
            folder=str(folder), rows=seal["public_rows"], dim=seal["dimensions"], calls=calls
        )
        opts["group_by"] = exact_only or "evidence"
        engines = ("exact",) if exact_only else ("exact", "usearch")
        for engine in engines:
            for label in _ORDER:
                print(engine, label, flush=True, file=sys.stderr)
                result = _run(sources[label], engine, opts, cache_mb)
                if engine == "usearch":
                    fingerprint = _graph(folder)
                    if graph is None:
                        graph = fingerprint
                    elif graph != fingerprint:
                        raise RuntimeError("Graph changed between trials")
                trials.append({"source": label, **result})
                print(
                    [v["warm"]["p95_ms"] for v in result["modes"].values()],
                    flush=True,
                    file=sys.stderr,
                )
    _summarize(trials)
    return dict(
        protocol="omnimind-exact-pair-v1" if exact_only else "omnimind-ann-pair-v1",
        group_by=opts["group_by"],
        fixture=seal,
        cache_mb=cache_mb,
        limit=5,
        platform=platform.system(),
        python=platform.python_version(),
        numpy=scale.np.__version__,
        sqlite=sqlite3.sqlite_version,
        graph=graph,
        trials=trials,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("fixture", type=Path)
    parser.add_argument("--previous-src", required=True, type=Path, help="Executed as trusted code")
    parser.add_argument("--calls", type=int, default=32)
    parser.add_argument("--cache-mb", type=int, default=320)
    parser.add_argument(
        "--exact-only",
        choices=["evidence", "document"],
        help="Compare only the exact implementations for this grouping",
    )
    parser.add_argument("--output", required=True, type=Path)
    opts = parser.parse_args()
    if opts.output.exists():
        parser.error("Choose a new report path")
    report = evaluate(
        opts.fixture,
        opts.previous_src,
        calls=opts.calls,
        cache_mb=opts.cache_mb,
        exact_only=opts.exact_only,
    )
    opts.output.parent.mkdir(parents=True, exist_ok=True)
    with opts.output.open("x", encoding="utf8", newline="\n") as dest:
        dest.write(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
