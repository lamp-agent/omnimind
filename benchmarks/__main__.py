"""Run from a developer checkout, e.g. python -m benchmarks --suite synthetic."""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path
from tempfile import TemporaryDirectory

from .adapters import beir, esc50, esc50_taxonomy
from .run import run


def summary(report: dict) -> str:
    k = report["k"]
    lines = [
        f"{report['suite']}: {report['documents']} files, {report['queries']} probes",
        f"| mode | n | Hit@1 | R@{k} | all@{k} | MRR@{k} | nDCG@{k} | p95 ms |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, data in report["retrieval"].items():
        scores = data["overall"]
        if scores:
            cells = [
                f"{scores[metric]:.4f}"
                for metric in ("hit@1", "recall@k", "all@k", "mrr@k", "ndcg@k", "p95_ms")
            ]
            lines.append(f"| {mode} | {data['n']} | " + " | ".join(cells) + " |")
        else:
            lines.append(f"| {mode} | 0 | — | — | — | — | — | — |")
    if report["qa"]["n"]:
        lines.append("Answer probes: " + json.dumps(report["qa"]["overall"], sort_keys=True))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--suite", choices=["synthetic", "transfer", "beir", "esc50"], default="synthetic"
    )
    parser.add_argument("--data", type=Path, help="Local BEIR or ESC-50 dataset root")
    parser.add_argument("--split", default="test")
    parser.add_argument("--fold", type=int, choices=range(1, 6), default=1)
    parser.add_argument(
        "--text-to-audio",
        action="store_true",
        help="ESC-50 class prompts instead of waveform queries",
    )
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--min-tiou", default=0.5, type=float)
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--bootstrap", type=int, default=1000)
    parser.add_argument(
        "--max-queries", type=int, help="Sample from queries, never from the corpus"
    )
    parser.add_argument("--modes", nargs="+", choices=["lexical", "dense", "hybrid", "bm25"])
    parser.add_argument("--no-qa", action="store_true")
    parser.add_argument("--trace", action="store_true", help="Include diagnosis IDs and locations")
    parser.add_argument(
        "--index-dir", type=Path, help="Fresh path for a persistent benchmark-only index"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.suite in {"beir", "esc50"} and not args.data:
        parser.error("--data required for external suite")
    if args.text_to_audio and args.suite != "esc50":
        parser.error("--text-to-audio requires --suite esc50")
    if args.max_queries is not None and args.max_queries < 1:
        parser.error("--max-queries must be positive")
    with TemporaryDirectory(prefix="omnimind-eval-") as tmp:
        root = Path(tmp)
        details = {}
        index_queries = None
        if args.suite == "synthetic":
            from .synthetic import synthetic

            docs, queries = synthetic(root)
        elif args.suite == "transfer":
            from .transfer import transfer

            docs, queries = transfer(root)
        elif args.suite == "beir":
            docs, queries = beir(args.data, root, args.split)
            details.update(split=args.split)
        else:
            docs, queries = esc50(args.data, root, args.fold)
            details.update(fold=args.fold)
            if args.text_to_audio:
                index_queries = queries
                queries = esc50_taxonomy(args.data, docs)
                details.update(task="text_to_audio", prompt="the sound of {category}")
        details["all_queries"] = len(queries)
        if args.max_queries and args.max_queries < len(queries):
            queries = random.Random(args.seed).sample(queries, args.max_queries)
        modes = args.modes or (
            ["dense", "hybrid"] if args.suite == "esc50" else ["bm25", "lexical", "dense", "hybrid"]
        )
        report = run(
            args.index_dir or root / "kb",
            docs,
            queries,
            modes=list(dict.fromkeys(modes)),
            suite=args.suite,
            k=args.k,
            threshold=args.min_tiou,
            seed=args.seed,
            bootstrap=args.bootstrap,
            qa=not args.no_qa,
            trace=args.trace,
            details=details,
            index_queries=index_queries,
        )
    print(summary(report))
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )


if __name__ == "__main__":
    main()
