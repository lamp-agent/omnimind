"""Frozen gallery centering experiment on Chinese text-to-photo retrieval."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from benchmarks import xm3600_zh as zh

PRIMARY = "query_half"
METHODS = ("cosine", PRIMARY, "query_quarter", "both_half")
RULE = {
    "primary": PRIMARY,
    "baseline": "cosine",
    "metric": "ndcg_at_10",
    "diagnostics": ["query_quarter", "both_half"],
    "bootstrap_draws": 5000,
    "bootstrap_unit": "target photograph",
    "seed": 20261213,
}


def _shift(vectors, offset):
    result = vectors - offset
    norms = np.linalg.norm(result, axis=1, keepdims=True)
    if not np.isfinite(norms).all() or (norms < 1e-6).any():
        raise ValueError("Invalid centered vectors")
    return result / norms


def representations(images, queries, method):
    """Compute a background vector using authorized gallery images only."""
    zh._check_vectors(images, len(images))
    zh._check_vectors(queries, len(queries))
    if len(images) == 0 or not len(queries) or method not in METHODS:
        raise ValueError("Empty population or unknown method")
    if method == "cosine":
        return images, queries
    center = np.mean(images, axis=0, dtype=np.float64).astype(np.float32)
    offset = center * (0.25 if method == "query_quarter" else 0.5)
    corrected = _shift(queries, offset)
    return _shift(images, offset) if method == "both_half" else images, corrected


def _interval(ids, targets, a, b):
    """Compare paired changes across whole images, retaining all caption slots."""
    lookup = {doc: i for i, doc in enumerate(ids)}
    if len(lookup) != len(ids) or not targets or set(targets.values()) != set(ids):
        raise ValueError("Mismatched gallery and queries")
    totals = np.zeros((len(ids), 2), dtype=np.float64)
    counts = {"improved": 0, "regressed": 0, "tied": 0}

    def gain(row, index):
        if len(row) != 10 or len(set(row)) != 10 or min(row) < 0 or max(row) >= len(ids):
            raise ValueError("Invalid top ten")
        return 1 / np.log2(2 + row.index(index)) if index in row else 0.0

    for doc, x, y in zip(targets.values(), a, b, strict=True):
        i = lookup[doc]
        delta = gain(x, i) - gain(y, i)
        totals[i] += delta, 1.0
        counts["improved" if delta > 0 else "regressed" if delta < 0 else "tied"] += 1
    rng = np.random.default_rng(RULE["seed"])
    draws = []
    for _ in range(RULE["bootstrap_draws"] // 50):
        sample = totals[rng.integers(len(ids), size=(50, len(ids)))].sum(axis=1)
        draws.extend(sample[:, 0] / sample[:, 1])
    return {
        **counts,
        "clusters": len(ids),
        "mean": float(totals[:, 0].sum() / len(targets)),
        "ci95": np.quantile(draws, [0.025, 0.975]).tolist(),
    }


def _predictions(root, ids):
    seal = json.loads((root / "seal.json").read_bytes())
    model = seal["model"]
    if (
        seal["protocol"] != zh.PROTOCOL
        or model["encoder"] != zh.ENCODER
        or model["batch_size"] != 4
        or any(model[k] != v for k, v in zh._sources().items())
    ):
        raise ValueError("Baseline inputs changed")
    images = zh._blocks(root, model, "image", [None] * zh.PROTOCOL["images"])
    queries = zh._blocks(root, model, "query", [None] * zh.PROTOCOL["queries"])
    runs, hashes = {}, {}
    for method in METHODS:
        runs[method], hashes[method] = zh._rank(ids, *representations(images, queries, method))
    if hashes["cosine"] != seal["ranking"]:
        raise ValueError("Baseline ranking mismatch")
    return runs, {
        "protocol": zh.PROTOCOL,
        "rule": RULE,
        "rankings": hashes,
        "baseline_sha256": zh._digest(seal),
        "script_sha256": zh._sha(Path(__file__)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("rank", "score"))
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--seal", type=Path, required=True)
    args = parser.parse_args()
    if args.phase == "rank" and args.seal.exists():
        raise ValueError("Choose a new seal file")
    data = zh._load(zh._rows(args.root / zh.FILE))
    ids = list(data.images)
    runs, sealed = _predictions(args.root, ids)
    if args.phase == "rank":
        args.seal.parent.mkdir(exist_ok=True, parents=True)
        with args.seal.open("x", encoding="utf-8") as fp:
            json.dump(sealed, fp, indent=2)
        return
    if sealed != json.loads(args.seal.read_bytes()):
        raise ValueError("Ranking or method changed")
    metrics = {
        name: zh._evaluate(ids, run, data.targets, verify=True) for name, run in runs.items()
    }
    delta = _interval(ids, data.targets, runs[PRIMARY], runs["cosine"])
    print(
        json.dumps(
            {**sealed, "metrics": metrics, "primary_minus_cosine": delta}, indent=2, allow_nan=False
        )
    )


if __name__ == "__main__":
    main()
