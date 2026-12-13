"""Rebuild the pinned XM3600 Chinese public references from an offline Git checkout.

Run python -m benchmarks.xm3600_references --repo /path/to/embeddings-benchmark-results
with an optional --output report.json. The checkout must contain the commit, its trees
and all matching blobs. Neither the working tree nor the current branch is used.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
from collections import Counter
from pathlib import Path

REPOSITORY = "embeddings-benchmark/results"
COMMIT = "b9df48520a98155dbc202d704c858a44e55c542d"
TASK = "XM3600T2IRetrieval"
REVISION = "536cd45bbfe53de9b08c0483bb4a76a4bd3673fa"
# SHA-256 over all matching raw git ls-tree -r -z records, byte-sorted, including NULs.
MANIFEST_SHA256 = "5e32b9049ec7ad47da88ecc5917c7700167f5604b92c9522f397f90a2a1548f7"
METRICS = ("ndcg_at_10", "recall_at_1", "recall_at_5", "recall_at_10")


def _git(repo: Path, *args: str) -> bytes:
    # Do not follow ambient Git overrides, replace refs or fetch missing promisor objects.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CEILING_DIRECTORIES=str(repo.resolve().parent),
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_TERMINAL_PROMPT="0",
    )
    try:
        return subprocess.run(
            ["git", "-C", str(repo.resolve()), *args],
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("Git could not read the pinned commit, trees or blobs offline") from None


def _manifest(listing: bytes) -> list[tuple[str, str]]:
    filename = f"{TASK}.json".encode()
    records = sorted(
        line
        for line in listing.split(b"\0")
        if line.partition(b"\t")[2].rsplit(b"/", 1)[-1] == filename
    )
    signature = hashlib.sha256(b"\0".join(records) + b"\0").hexdigest()
    if not listing.endswith(b"\0") or signature != MANIFEST_SHA256:
        raise ValueError("Incomplete or changed task manifest")
    pairs = []
    for record in records:
        header, path = record.decode("ascii").split("\t")
        pairs.append((path, header.split()[2]))
    return pairs


def _read_result(blob: str, raw: bytes) -> dict:
    header = f"blob {len(raw)}\0".encode()
    if hashlib.sha1(header + raw, usedforsecurity=False).hexdigest() != blob:
        raise ValueError("Git blob checksum mismatch")
    data = json.loads(raw)
    if data.get("task_name") != TASK or not data.get("dataset_revision"):
        raise ValueError("Invalid task or dataset revision")
    return data


def _reference(path: str, blob: str, data: dict) -> dict:
    _, model_dir, revision, _ = path.split("/")
    model = model_dir.replace("__", "/", 1)
    zh = [r for r in data["scores"]["test"] if r.get("hf_subset") == "zh"]
    if len(zh) != 1 or zh[0].get("languages") != ["zho-Hans"]:
        raise ValueError("Expected exactly one test/zh score for Simplified Chinese")
    scores = {key: zh[0].get(key) for key in METRICS}
    if not all(type(value) in (int, float) and 0 <= value <= 1 for value in scores.values()):
        raise ValueError("Invalid Chinese retrieval metrics")
    if scores["ndcg_at_10"] != zh[0].get("main_score"):
        raise ValueError("Unexpected main score for XM3600")
    row = {
        "model": model,
        "model_revision": revision,
        "mteb_version": data["mteb_version"],
        **scores,
        "url": f"https://raw.githubusercontent.com/{REPOSITORY}/{COMMIT}/{path}",
        "git_blob": blob,
    }
    if model == "dnotitia/DNA-VL-STEER-2B":
        row["calibration"] = {
            "disclosure": "Calibrated on all 36 XM3600 languages, including Chinese.",
            "source": f"https://huggingface.co/{model}/blob/{revision}/README.md",
        }
    return row


def summarize(repo: Path) -> dict:
    pairs = _manifest(_git(repo, "ls-tree", "-r", "-z", COMMIT))
    excluded = Counter()
    rows = []
    for path, blob in pairs:
        data = _read_result(blob, _git(repo, "cat-file", "blob", blob))
        if data["dataset_revision"] != REVISION:
            excluded[data["dataset_revision"]] += 1
            continue
        rows.append(_reference(path, blob, data))
    rows.sort(key=lambda row: (-row["ndcg_at_10"], row["model"], row["model_revision"]))
    return {
        "source": {
            "repository": f"https://github.com/{REPOSITORY}",
            "commit": COMMIT,
            "manifest_sha256": MANIFEST_SHA256,
        },
        "protocol": {
            "task": TASK,
            "dataset": "mteb/xm3600",
            "revision": REVISION,
            "split": "test",
            "subset": "zh",
        },
        "counts": {
            "task_files": len(pairs),
            "included": len(rows),
            "excluded": excluded.total(),
            "excluded_by_dataset_revision": dict(sorted(excluded.items())),
        },
        "scope": (
            "Public scores at this commit only. MTEB versions differ. "
            "Training overlap has not been independently assessed."
        ),
        "results": rows,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True, help="Local results Git repository")
    parser.add_argument("--output", type=Path, help="Write JSON here (default stdout)")
    args = parser.parse_args(argv)
    try:
        report = summarize(args.repo)
    except ValueError as exc:
        parser.error(str(exc))
    except OSError:
        parser.error("Could not access the local Git repository")
    content = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if args.output:
        try:
            args.output.write_text(content, encoding="utf-8", newline="\n")
        except OSError:
            parser.error("Could not write the JSON report")
    else:
        print(content, end="")


if __name__ == "__main__":
    main()
