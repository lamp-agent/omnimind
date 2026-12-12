"""Fail a build on regression using explicit, project-defined quality bounds."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path

from .compare import compare


def check(
    report: dict, mode: str, lower: list[str], upper: list[str], baseline: dict | None = None
) -> list[str]:
    if not lower and not upper:
        raise ValueError("Supply at least one limit")
    if report["details"]["all_queries"] != report["queries"]:
        raise ValueError("Use a complete query set for a release gate")
    scored = report["retrieval"][mode]
    if not scored["n"]:
        raise ValueError("Mode has no scored retrieval queries")
    metrics = dict(scored["overall"])
    metrics.update({f"qa.{k}": value for k, value in report["qa"]["overall"].items()})
    if baseline is not None:
        test = compare(report, baseline, mode, mode)
        for key, value in test["candidate_minus_reference"].items():
            metrics[f"delta.{key}"] = value["delta"]
            metrics[f"lower95.{key}"] = value["low"]
    failures = []
    for direction, specs in (("min", lower), ("max", upper)):
        for bound in specs:
            field, sep, expected = bound.partition("=")
            if not sep or field not in metrics:
                raise ValueError(f"Unknown or unmeasured metric: {field}")
            threshold = float(expected)
            value = float(metrics[field])
            if not math.isfinite(value) or not math.isfinite(threshold):
                raise ValueError(f"Non-finite metric or bound: {field}")
            if (direction == "min" and value < threshold) or (
                direction == "max" and value > threshold
            ):
                failures.append(f"{field}={value:g}, {direction} {threshold:g}")
    return failures


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--mode", default="hybrid")
    parser.add_argument("--min", action="append", default=[], metavar="METRIC=VALUE")
    parser.add_argument("--max", action="append", default=[], metavar="METRIC=VALUE")
    parser.add_argument("--baseline", type=Path, help="A matching --trace report")
    args = parser.parse_args()
    try:
        report = json.loads(args.report.read_text(encoding="utf-8"))
        baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
        failures = check(report, args.mode, args.min, args.max, baseline)
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))
    if failures:
        parser.exit(1, "\n".join(failures) + "\n")
    print(
        f"Passed {len(args.min) + len(args.max)} checks on {report['suite']} "
        f"({args.mode}, K={report['k']}, n={report['retrieval'][args.mode]['n']})."
    )


if __name__ == "__main__":
    main()
