"""Compare two --trace reports on exactly the same scored retrieval questions."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .metrics import paired_delta


def compare(
    candidate: dict,
    reference: dict,
    candidate_mode: str = "hybrid",
    reference_mode: str = "hybrid",
    samples: int = 1000,
    seed: int = 42,
) -> dict:
    for key in ("fingerprint", "k", "candidates", "rank_unit", "min_tiou", "suite"):
        if candidate[key] != reference[key]:
            raise ValueError(f"Incompatible {key}")
    if samples <= 0:
        raise ValueError("Bootstrap sample count must be positive")

    def rows(report: dict, mode: str) -> dict:
        if "trace" not in report:
            raise ValueError("Both reports need --trace")
        records = report["trace"]["retrieval"][mode]
        scores = {row["id"]: row["scores"] for row in records}
        if not scores or len(scores) != len(records):
            raise ValueError("Missing or duplicate records")
        return scores

    lhs, rhs = rows(candidate, candidate_mode), rows(reference, reference_mode)
    if lhs.keys() != rhs.keys():
        raise ValueError("Scored query sets differ")
    ids = sorted(lhs)
    return {
        "n": len(ids),
        "suite": candidate["suite"],
        "fingerprint": candidate["fingerprint"],
        "k": candidate["k"],
        "bootstrap_samples": samples,
        "seed": seed,
        "candidate_mode": candidate_mode,
        "reference_mode": reference_mode,
        "candidate_minus_reference": {
            metric: paired_delta(
                [lhs[q][metric] for q in ids],
                [rhs[q][metric] for q in ids],
                samples,
                seed,
            )
            for metric in ("hit@1", "recall@k", "mrr@k", "ndcg@k")
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("reference", type=Path)
    parser.add_argument("--candidate-mode", default="hybrid")
    parser.add_argument("--reference-mode", default="hybrid")
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    result = compare(
        json.loads(args.candidate.read_text(encoding="utf-8")),
        json.loads(args.reference.read_text(encoding="utf-8")),
        args.candidate_mode,
        args.reference_mode,
        args.bootstrap,
        args.seed,
    )
    print(json.dumps(result, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
