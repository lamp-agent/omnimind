"""Compare two scale runs with identical inputs, reporting ranking changes separately."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .scale import PROTOCOL


def _paired(old, new):
    for key in ("workers", "calls", "positives", "negatives"):
        if old[key] != new[key]:
            raise ValueError(f"Unpaired {key}")
    return {
        "workers": old["workers"],
        "calls": old["calls"],
        "same_rankings": old["rankings_sha256"] == new["rankings_sha256"],
        **{
            metric: [old[metric], new[metric]]
            for metric in (
                "top1_hits",
                "negative_empty",
                "p50_ms",
                "p95_ms",
                "calls_per_second",
                "cpu_seconds",
                "read_bytes",
                "written_bytes",
                "peak_rss_bytes_to_date",
            )
        },
    }


def compare(old, new):
    """Build a side-by-side report. Each pair is [first file, second file]."""
    fixture = old["fixture"]
    if fixture["protocol"] != PROTOCOL or fixture["synthetic"] is not True:
        raise ValueError("Expected a synthetic scale run")
    for key in (
        "protocol",
        "synthetic",
        "public_rows",
        "dimensions",
        "index_sha256",
        "corpus_sha256",
    ):
        if fixture[key] != new["fixture"][key]:
            raise ValueError(f"Unpaired fixture {key}")
    for key in ("platform", "sqlite", "python", "numpy", "limit", "targets_sha256"):
        if old[key] != new[key]:
            raise ValueError(f"Unpaired {key}")
    if not old["modes"] or old["modes"].keys() != new["modes"].keys():
        raise ValueError("Unpaired modes")
    pairs = {}
    for mode, first in old["modes"].items():
        second = new["modes"][mode]
        pairs[mode] = {
            "ann_before_first": [first["ann_before_first"], second["ann_before_first"]],
            "first": _paired(first["first"], second["first"]),
            "warm": [_paired(a, b) for a, b in zip(first["warm"], second["warm"], strict=True)],
        }
    return {
        "protocol": PROTOCOL,
        "public_rows": fixture["public_rows"],
        "spill_mb": [old.get("spill_mb", 0), new.get("spill_mb", 0)],
        "dimensions": fixture["dimensions"],
        "index_sha256": fixture["index_sha256"],
        "targets_sha256": old["targets_sha256"],
        "all_rankings_equal": all(
            item["same_rankings"]
            for pair in pairs.values()
            for item in [pair["first"], *pair["warm"]]
        ),
        **{
            k: [old[k], new[k]]
            for k in (
                "version",
                "retrieval_sha256",
                "lookup_sha256",
                "engine",
                "cache_mb",
                "ann_bytes",
            )
        },
        "modes": pairs,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("old", type=Path)
    parser.add_argument("new", type=Path)
    parser.add_argument(
        "--allow-rank-changes",
        action="store_true",
        help="Permit different ordered IDs, e.g. when switching to an ANN index",
    )
    args = parser.parse_args()
    result = compare(json.loads(args.old.read_bytes()), json.loads(args.new.read_bytes()))
    print(json.dumps(result, indent=2, allow_nan=False))
    if not result["all_rankings_equal"] and not args.allow_rank_changes:
        parser.exit(1, "Rankings changed. Inspect relevance before comparing latency.\n")


if __name__ == "__main__":
    main()
