"""Replay Flickr8k text-to-image and image-to-text via the public Python engine.

No network access unless --download is set. See docs/vision.md for the protocol.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path

import httpx

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

REVISION = "56f58c967835f7c508d684f36bd7897cca9d7634"
SHA256 = "f3bc4c3548ec1d9bb3c445c871cfcd3aca6003e3d4786e404fc9356b5215410d"
N_BYTES = 136_773_352
URL = (
    f"https://huggingface.co/datasets/jxie/flickr8k/resolve/{REVISION}/"
    "data/test-00000-of-00001-42a2661d12c73e48.parquet"
)
PROTOCOL = "flickr8k-retrieval-v1"
DIRECTIONS = ("text-to-image", "image-to-text")
SPLIT_SIZE = 1000
KS = (1, 5, 10)


def _verify(path: Path) -> None:
    with path.open("rb") as f:
        if path.stat().st_size != N_BYTES or hashlib.file_digest(f, "sha256").hexdigest() != SHA256:
            raise ValueError("Unexpected Flickr8k test artifact. Check the revision and SHA-256.")


def _data_file(root: Path, download: bool) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    path = root / "flickr8k-test.parquet"
    if path.exists():
        _verify(path)
        return path
    if not download:
        raise FileNotFoundError(
            "Missing flickr8k-test.parquet. Run with --download or supply --root."
        )
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp) / "payload"
        try:
            with httpx.stream("GET", URL, timeout=60, follow_redirects=True) as response:
                response.raise_for_status()
                with stage.open("wb") as writer:
                    for data in response.iter_bytes(1 << 20):
                        if writer.tell() + len(data) > N_BYTES:
                            raise ValueError("Oversized Flickr8k artifact")
                        writer.write(data)
        except httpx.HTTPError:
            raise RuntimeError("Cannot download the pinned Flickr8k test artifact") from None
        _verify(stage)
        stage.replace(path)
    return path


@dataclass(frozen=True)
class Example:
    row: int
    photo: Path
    captions: tuple[str, ...]


def _key(kind: str, index: int) -> str:
    return hashlib.sha256(f"{PROTOCOL}:{kind}:{index}".encode()).hexdigest()


def _sample(n: int) -> list[int]:
    if n not in (100, SPLIT_SIZE):
        raise ValueError("Use the full 1,000 examples or the fixed 100-example smoke subset")
    return sorted(range(SPLIT_SIZE), key=lambda i: _key("select", i))[:n]


def _read(parquet: Path, scratch: Path, n: int) -> list[Example]:
    try:
        import pyarrow.parquet as pq
    except ImportError:
        raise RuntimeError(
            "Install the optional benchmark reader with pip install 'pyarrow>=20'"
        ) from None
    selected = set(_sample(n))
    photos = set()
    examples = []
    index = 0
    with pq.ParquetFile(parquet) as archive:
        if archive.metadata.num_rows != SPLIT_SIZE:
            raise ValueError("Unexpected Flickr8k test split length")
        for batch in archive.iter_batches(batch_size=16, use_threads=False):
            for row in batch.to_pylist():
                current = index
                index += 1
                if current not in selected:
                    continue
                data = row["image"]["bytes"]
                captions = tuple(row[f"caption_{i}"].strip() for i in range(5))
                digest = hashlib.sha256(data).digest()
                if digest in photos or not data.startswith(b"\xff\xd8") or not all(captions):
                    raise ValueError("Missing caption, invalid JPEG or repeated image")
                photos.add(digest)
                path = scratch / (_key("file", current) + ".jpg")
                path.write_bytes(data)
                examples.append(Example(current, path, captions))
    if len(examples) != n:
        raise ValueError("Incomplete test split")
    return examples


class _Raw:
    """Exclude OCR and generated descriptions even if the host has enabled enrichment."""

    name = "vision-raw"

    @staticmethod
    def enrich(batch):
        return batch


def _metrics(rankings: Iterable[tuple[int, list[int]]], gallery: int, relevant: int) -> dict:
    """Score first relevant result. Unreturned queries remain in the denominator."""
    hits = dict.fromkeys(KS, 0)
    nonempty = total = 0
    rr = 0.0
    for target, ranked in rankings:
        total += 1
        nonempty += bool(ranked)
        if target not in ranked[:10]:
            continue
        rank = ranked.index(target) + 1
        for k in KS:
            hits[k] += int(rank <= k)
        rr += 1.0 / rank
    if not total:
        raise ValueError("An empty benchmark is not a result")
    return {
        "queries": total,
        "gallery": gallery,
        "nonempty": nonempty,
        "relevant_per_query": relevant,
        "hits": {str(k): hits[k] for k in KS},
        **{f"R@{k}": round(hits[k] / total, 6) for k in KS},
        "MRR@10": round(rr / total, 6),
        "uniform_random_expectation": {
            f"R@{k}": round(
                1
                - math.comb(gallery - relevant, min(k, gallery))
                / math.comb(gallery, min(k, gallery)),
                6,
            )
            for k in KS
        },
    }


def _progress(event: str, i: int) -> None:
    if i and i % 500 == 0:
        print(f"{event} {i}", file=sys.stderr, flush=True)


def _evaluate(examples: list[Example], scratch: Path, direction: str) -> dict:
    if direction not in DIRECTIONS:
        raise ValueError("Unknown evaluation direction")
    gallery_images = direction == "text-to-image"
    # Every direction starts with an empty, independent catalog. Never reuse a user's index.
    home = scratch / direction
    home.mkdir(exist_ok=False)
    kb = KnowledgeBase(home / "index", enricher=_Raw())
    who = Principal("benchmark", frozenset({"gallery"}), write=True)
    if len({x.row for x in examples}) != len(examples) or any(
        len(x.captions) != 5 for x in examples
    ):
        raise ValueError("One unique row and five descriptions are required per photo")
    titles = [
        (_key("text", x.row * 5 + i), x.row, text)
        for x in examples
        for i, text in enumerate(x.captions)
    ]
    photos = [(_key("photo", x.row), x.row, x.photo) for x in examples]
    documents, queries = (photos, titles) if gallery_images else (titles, photos)
    owners = {}
    start = time.perf_counter()
    for i, (key, owner, item) in enumerate(sorted(documents), 1):
        if isinstance(item, Path):
            path = item
        else:
            path = home / "entry.txt"
            path.write_bytes(item.encode("utf-8"))
        doc = kb.ingest(who, path, "gallery", title="item", source=key)
        if doc["segments"] != 1 or doc["id"] in owners:
            raise RuntimeError("Expected exactly one distinct evidence record per gallery item")
        owners[doc["id"]] = owner
        _progress(f"{direction} indexed", i)
    indexed = time.perf_counter()

    def rankings() -> Iterator[tuple[int, list[int]]]:
        for i, (_, owner, item) in enumerate(sorted(queries), 1):
            args = {"media": item} if isinstance(item, Path) else {"query": item}
            results = kb.search(who, collection="gallery", limit=10, mode="dense", **args)
            yield owner, [owners[hit["document_id"]] for hit in results]
            _progress(f"{direction} queried", i)

    result = _metrics(rankings(), len(documents), 1 if gallery_images else 5)
    result["encoder"] = kb.encoder.name
    result["index_seconds"] = round(indexed - start, 3)
    result["query_seconds"] = round(time.perf_counter() - indexed, 3)
    return result


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/vision"))
    parser.add_argument(
        "--download", action="store_true", help="Fetch the pinned test set if absent"
    )
    parser.add_argument("--images", type=int, choices=(100, 1000), default=1000)
    parser.add_argument("--direction", choices=(*DIRECTIONS, "both"), default="both")
    parser.add_argument("--encoder", choices=("local", "gemma"), default="local")
    parser.add_argument("--output", type=Path, help="Write an aggregate JSON result")
    args = parser.parse_args(argv)
    os.environ["OMNIMIND_ENCODER"] = args.encoder
    os.environ["OMNIMIND_ANN"] = "exact"
    archive = _data_file(args.root, args.download)
    with tempfile.TemporaryDirectory(dir=args.root) as tmp:
        scratch = Path(tmp)
        examples = _read(archive, scratch, args.images)
        directions = DIRECTIONS if args.direction == "both" else (args.direction,)
        report = {
            "protocol": PROTOCOL,
            "dataset": "jxie/flickr8k",
            "revision": REVISION,
            "artifact_sha256": SHA256,
            "images": len(examples),
            "split": "test" if len(examples) == SPLIT_SIZE else "test-smoke-100",
            "retrieval": "KnowledgeBase.search / dense / exact / raw",
            "device": os.getenv("OMNIMIND_GEMMA_DEVICE", "cpu")
            if args.encoder == "gemma"
            else "cpu",
            "omnimind": __version__,
            "dependencies": {
                name: importlib.metadata.version(name)
                for name in ("numpy", "pillow", "pyarrow", "scipy")
            },
            "scores": {d: _evaluate(examples, scratch, d) for d in directions},
        }
    out = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(out, encoding="utf8")
    print(out, end="")


if __name__ == "__main__":
    main()
