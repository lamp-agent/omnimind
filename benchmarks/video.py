"""PE-Video test prefix: 32 human-reviewed captions against 32 unlabeled clips."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import random
import re
import sys
import tarfile
import time
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

from .metrics import Target, aggregate, rank_scores

REVISION = "43a297dde47e2036721f259397df04b3c338d002"
URL = f"https://huggingface.co/datasets/facebook/PE-Video/resolve/{REVISION}/test/000000.tar"
SHARD_SIZE = 836_741_120
PREFIX_BYTES = 56_796_160
PREFIX_SHA256 = "94248e3594687ea6d5a98febaaf1fdf86d82bd28452cf485fdae5679e1710a3a"
COUNT = 32
SEED = 42
LIMIT = 100


def _verify(data: bytes) -> None:
    if len(data) != PREFIX_BYTES or hashlib.sha256(data).hexdigest() != PREFIX_SHA256:
        raise ValueError(
            "Expected the pinned PE-Video test prefix. Check the byte range and SHA-256."
        )


def _range(client: httpx.Client, start: int, end: int) -> bytes:
    headers = {"Range": f"bytes={start}-{end}", "Accept-Encoding": "identity"}
    with client.stream("GET", URL, headers=headers) as response:
        if (
            response.status_code != 206
            or response.headers.get("Content-Range") != f"bytes {start}-{end}/{SHARD_SIZE}"
        ):
            raise ValueError("PE-Video shard did not return the expected byte range")
        piece = bytearray()
        for block in response.iter_raw(chunk_size=65536):
            piece.extend(block)
            if len(piece) > end - start + 1:
                raise ValueError("Unexpectedly large PE-Video response")
        if len(piece) != end - start + 1:
            raise ValueError("Incomplete PE-Video range")
        return bytes(piece)


def fetch(destination: Path) -> None:
    """Explicit opt-in only. Never retrieve a full shard or replace an existing file."""
    if destination.exists():
        raise FileExistsError("Prefix already exists. Run without --fetch to verify and use it.")
    prefix = bytearray()
    with httpx.Client(timeout=45, follow_redirects=True) as client:
        step = 4 * 1024**2
        for start in range(0, PREFIX_BYTES, step):
            for attempt in range(4):
                try:
                    prefix.extend(_range(client, start, min(start + step, PREFIX_BYTES) - 1))
                    break
                except httpx.TransportError:
                    if attempt == 3:
                        raise RuntimeError("PE-Video transport failed after 4 attempts") from None
                    time.sleep(2**attempt)
    _verify(prefix)
    destination.parent.mkdir(exist_ok=True, parents=True)
    with destination.open("xb") as out:
        out.write(prefix)


def read_pairs(data: bytes, scratch: Path) -> list[tuple[Path, str]]:
    """Only process verified archive members. Never use member paths for disk IO."""
    _verify(data)
    seen_ids: set[str] = set()
    seen_captions: set[str] = set()
    pairs = []
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        for _ in range(COUNT):
            label = archive.next()
            if (
                label is None
                or not label.isfile()
                or not re.fullmatch(r"[0-9]+\.json", label.name)
                or not 0 < label.size <= 64 * 1024
            ):
                raise ValueError("Unexpected annotation in PE-Video prefix")
            record = json.load(archive.extractfile(label))
            key = label.name[:-5]
            text = record.get("human_caption")
            if (
                str(record.get("video_id")) != key
                or key in seen_ids
                or not isinstance(text, str)
                or not text.strip()
                or text.strip() in seen_captions
            ):
                raise ValueError("Missing, duplicate or misaligned PE-Video caption")
            seen_ids.add(key)
            seen_captions.add(text.strip())
            clip = archive.next()
            if (
                clip is None
                or not clip.isfile()
                or clip.name != f"{key}.mp4"
                or not 0 < clip.size <= 16 * 1024**2
            ):
                raise ValueError("Unexpected video in PE-Video prefix")
            content = archive.extractfile(clip).read()
            path = scratch / (hashlib.sha256(content).hexdigest() + ".mp4")
            with path.open("xb") as out:
                out.write(content)
            pairs.append((path, text.strip()))
        if archive.offset != PREFIX_BYTES:
            raise ValueError("PE-Video selection does not end on a member boundary")
    return pairs


def _rank(results: list[dict], target: str) -> dict:
    # One unit of credit per source video. Several hits in the same clip share a rank.
    ids = dict.fromkeys(row["document_id"] for row in results)
    hits = [{"doc": key} for key in ids]
    scores = rank_scores(hits, (Target(target),), 10, 0.5)
    return {
        "recall@1": scores["hit@1"],
        "recall@5": float(target in list(ids)[:5]),
        "recall@10": scores["recall@k"],
        "mrr@10": scores["mrr@k"],
        "ndcg@10": scores["ndcg@k"],
        "empty": float(not hits),
    }


def evaluate(data: Path) -> dict:
    """Run OmniMind ingestion and search in an isolated, disposable local index."""
    if os.getenv("OMNIMIND_ENCODER", "local") not in {"local", "gemma", "gemma+signal"}:
        raise ValueError("Video evaluation requires an on-device encoder")
    for name in ("VLM_URL", "ASR_MODEL", "OCR", "RERANK_MODEL"):
        if os.getenv("OMNIMIND_" + name, "").lower() not in {"", "false", "off", "0"}:
            raise ValueError("Disable enrichment and reranking for this encoder benchmark")
    if data.stat().st_size != PREFIX_BYTES:
        raise ValueError("Incorrect PE-Video prefix length")
    with TemporaryDirectory(prefix="omnimind-pe-") as tmp:
        root = Path(tmp)
        pairs = read_pairs(data.read_bytes(), root)
        rng = random.Random(SEED)
        rng.shuffle(pairs)
        principal = Principal("video-benchmark", frozenset({"clips"}), True)
        start = time.perf_counter()
        kb = KnowledgeBase(root / "index")
        queries = []
        segments = 0
        scores = []
        try:
            for n, (path, caption) in enumerate(pairs, 1):
                # A content digest is the only title and filename the knowledge base receives.
                doc = kb.ingest(principal, path, "clips", title=path.stem, source=path.name)
                segments += doc["segments"]
                queries.append((caption, doc["id"]))
                print(f"Indexing clip {n}/{len(pairs)}", file=sys.stderr, flush=True)
            indexing_seconds = time.perf_counter() - start
            rng.shuffle(queries)
            for caption, target in queries:
                start = time.perf_counter()
                results = kb.search(
                    principal, caption, mode="dense", collection="clips", limit=LIMIT
                )
                elapsed = time.perf_counter() - start
                scores.append({**_rank(results, target), "ms": elapsed * 1000})
            encoder = kb.encoder.name
        finally:
            kb.close()

    return {
        "protocol": 1,
        "suite": "pe-video-test-prefix",
        "dataset": "facebook/PE-Video",
        "revision": REVISION,
        "prefix_sha256": PREFIX_SHA256,
        "queries": len(queries),
        "documents": len(pairs),
        "segments": segments,
        "mode": "dense",
        "rank_unit": "video",
        "evidence_limit": LIMIT,
        "query_field": "human_caption",
        "seed": SEED,
        "encoder": encoder,
        "indexing_seconds": round(indexing_seconds, 3),
        "retrieval": aggregate(scores),
        "empty_rankings": sum(int(score["empty"]) for score in scores),
        "uniform_random_expected": {f"recall@{k}": min(1, k / len(pairs)) for k in (1, 5, 10)},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True, help="Path to the pinned tar prefix")
    parser.add_argument("--output", type=Path, help="Aggregate report, no clips or captions")
    parser.add_argument(
        "--fetch", action="store_true", help="Fetch the CC BY-NC 4.0 prefix before evaluation"
    )
    args = parser.parse_args()
    if args.output and args.output.resolve() == args.data.resolve():
        parser.error("Choose a separate report path")
    if args.fetch:
        fetch(args.data)
    report = json.dumps(evaluate(args.data), indent=2, sort_keys=True, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(report + "\n", encoding="utf-8")
    print(report)


if __name__ == "__main__":
    main()
