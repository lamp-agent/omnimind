"""Verify BEIR and MTEB TeX data equality before summarizing a frozen results tree."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import median

from . import public_support_data as beir
from .mteb_snapshot import results

TASK = "CQADupstackTexRetrieval"
COMMIT = "b9df48520a98155dbc202d704c858a44e55c542d"
MANIFEST = "a05e24ba44f19b95c7338a680ae9f08d7c49490de15ab8f7cd82454bf0aa5348"
REVISION = "46989137a86843e03a6195de44b09deda022eec7"
FILES = {
    "queries.jsonl": "a5cda9e7e0479c2fe356f97edcc3056a778a120df47110154eb8145ef8d1ed74",
    "corpus.jsonl": "bd4de687fde897ccf6d69a75d6e48cb776f790b362d2791ed7ae4be316a03dc8",
    "qrels/test.jsonl": "972d17e0182e6d03b3aa92bc63665ecedab382d014920700c65a44adc11d09d5",
    "qrels/test.tsv": beir.FILES[beir.QRELS],
}
BASELINE = "results/mteb__baseline-bm25s/0_1_10/CQADupstackTexRetrieval.json"


def _jsonl(path):
    with path.open(encoding="utf8") as stream:
        for line in stream:
            yield json.loads(line)


def _match_rows(public, original, fields):
    def fingerprint(row):
        return tuple(hashlib.sha256(row[key].encode("utf8")).digest() for key in fields)

    pending = {}
    for row in public:
        if row["_id"] in pending:
            raise ValueError("Duplicate text ID")
        pending[row["_id"]] = fingerprint(row)
    count = len(pending)
    for row in original:
        if pending.pop(row["_id"], None) != fingerprint(row):
            raise ValueError("Unmatched ID or text")
    if pending:
        raise ValueError("Missing rows")
    return count


def _labels(rows):
    values = Counter((r["query-id"], r["corpus-id"], str(r["score"])) for r in rows)
    if any(k[2] != "1" or n != 1 for k, n in values.items()):
        raise ValueError("Expected unique, positive judgments")
    return values


def verify_data(data, mirror):
    for root, files in [(data, beir.FILES), (mirror, FILES)]:
        for name, digest in files.items():
            with (root / name).open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                    raise ValueError("Changed retrieval data")
    with (data / beir.QRELS).open(encoding="utf8", newline="") as stream:
        labels = _labels(csv.DictReader(stream, delimiter="\t"))
    if labels != _labels(_jsonl(mirror / "qrels/test.jsonl")):
        raise ValueError("Judgments differ")
    matches = {"positive_pairs": len(labels)}
    for key, name, fields in [
        ("queries", beir.QUERIES, ["text"]),
        ("corpus", beir.CORPUS, ["title", "text"]),
    ]:
        matches[key] = _match_rows(
            _jsonl(mirror / f"{key}.jsonl"),
            beir._parquet(data / name, ["_id", *fields]),
            fields,
        )
    if (matches["queries"], matches["corpus"], len(labels)) != (
        beir.N_QUERIES,
        beir.N_DOCS,
        beir.N_PAIRS,
    ):
        raise ValueError("Incomplete TeX data")
    return matches


def _row(path, blob, data):
    if data.get("dataset_revision") != REVISION:
        return "other_or_missing_revision"
    if not data.get("task_name") and "scores" not in data:
        return "legacy_format"
    if data["task_name"] != TASK:
        raise ValueError("Unexpected task name")
    (row,) = data["scores"]["test"]
    score = row["ndcg_at_10"]
    if (
        row["languages"] != ["eng-Latn"]
        or row["hf_subset"] != "default"
        or type(score) not in (float, int)
        or not 0 <= score <= 1
        or row["main_score"] != score
    ):
        raise ValueError("Invalid TeX test score")
    root, model, revision, *variant, filename = path.split("/")
    if root != "results" or filename != f"{TASK}.json":
        raise ValueError("Invalid task path")
    return {
        "experiment": "/".join(variant) or None,
        "model": model.replace("__", "/", 1),
        "revision": revision,
        "ndcg_at_10": score,
        "mteb_version": data.get("mteb_version"),
        "blob": blob,
        "url": f"https://github.com/embeddings-benchmark/results/blob/{COMMIT}/{path}",
    }


def summarize(rows):
    included = []
    exclusions = Counter()
    baseline = None
    for path, blob, record in rows:
        row = _row(path, blob, record)
        if isinstance(row, str):
            exclusions[row] += 1
        else:
            if path == BASELINE:
                baseline = row
            included.append(row)
    if baseline is None:
        raise ValueError("Missing reference baseline")
    included.sort(key=lambda r: (-r["ndcg_at_10"], r["url"]))
    return {
        "task_files": len(included) + sum(exclusions.values()),
        "excluded": dict(exclusions),
        "included": len(included),
        "experiment_files": sum(r["experiment"] is not None for r in included),
        "distinct_model_paths": len({r["model"] for r in included}),
        "median_ndcg_at_10": median(r["ndcg_at_10"] for r in included),
        "highest_recorded": included[0],
        "bm25s": baseline,
        "selection_sha256": beir._digest(included),
    }


def run(repo, data, mirror):
    return {
        "task": TASK,
        "metric": "test/default ndcg_at_10",
        "commit": COMMIT,
        "manifest_sha256": MANIFEST,
        "dataset": f"https://huggingface.co/datasets/mteb/cqadupstack-tex/tree/{REVISION}",
        "mteb_sha256": FILES,
        "beir_sha256": beir.FILES,
        "matched": verify_data(data, mirror),
        "references": summarize(results(repo, COMMIT, TASK, MANIFEST)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--data", type=Path, default=beir.DATA)
    parser.add_argument("--mirror", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and any(
        args.output.resolve().is_relative_to(root.resolve())
        for root in (args.repo, args.data, args.mirror)
    ):
        parser.error("Write the report outside the source directories")
    report = run(args.repo, args.data, args.mirror)
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8", newline="\n") as stream:
            stream.write(raw + "\n")
    else:
        print(raw)


if __name__ == "__main__":
    main()
