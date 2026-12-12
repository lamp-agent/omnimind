"""Replay Flickr8k text-to-image and image-to-text via the public Python engine.

No network access unless --download is set. See docs/vision.md for the protocol.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import sys
import tempfile
import time
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

import httpx
import numpy as np

from omnimind import __version__, media
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.retrieval import _score_block
from omnimind.types import Principal, Segment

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


def _gallery(examples: list[Example]):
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
    return sorted(photos), sorted(titles)


class _VisionEncoder(Protocol):
    """The subset of the encoder contract shared by the service and research adapters."""

    name: str

    @property
    def similarities(self) -> Callable | None: ...

    def encode(self, segments: list[Segment], /) -> np.ndarray: ...


def _evaluate(
    examples: list[Example],
    scratch: Path,
    direction: str,
    encoder: _VisionEncoder | None = None,
    *,
    ranks: list[list[int]] | None = None,
) -> dict:
    if direction not in DIRECTIONS:
        raise ValueError("Unknown evaluation direction")
    # Every direction starts with an empty, independent catalog. Never reuse a user's index.
    home = scratch / direction
    home.mkdir(exist_ok=False)
    # Release the preceding KB/Retriever cycle before loading the next model.
    gc.collect()
    with closing(KnowledgeBase(home / "index", enricher=_Raw(), encoder=encoder)) as kb:
        return _score_catalog(kb, examples, home, direction, ranks)


def _score_catalog(
    kb: KnowledgeBase,
    examples: list[Example],
    home: Path,
    direction: str,
    ranks: list[list[int]] | None,
) -> dict:
    gallery_images = direction == "text-to-image"
    who = Principal("benchmark", frozenset({"gallery"}), write=True)
    photos, titles = _gallery(examples)
    documents, queries = (photos, titles) if gallery_images else (titles, photos)
    owners = {}
    positions = {}
    start = time.perf_counter()
    for i, (key, owner, item) in enumerate(documents, 1):
        if isinstance(item, Path):
            path = item
        else:
            path = home / "entry.txt"
            path.write_bytes(item.encode("utf-8"))
        doc = kb.ingest(who, path, "gallery", title="item", source=key)
        if doc["segments"] != 1 or doc["id"] in owners:
            raise RuntimeError("Expected exactly one distinct evidence record per gallery item")
        owners[doc["id"]] = owner
        positions[doc["id"]] = i - 1
        _progress(f"{direction} indexed", i)
    indexed = time.perf_counter()

    def rankings() -> Iterator[tuple[int, list[int]]]:
        for i, (_, owner, item) in enumerate(queries, 1):
            args = {"media": item} if isinstance(item, Path) else {"query": item}
            results = kb.search(who, collection="gallery", limit=10, mode="dense", **args)
            if ranks is not None:
                ranks.append([positions[hit["document_id"]] for hit in results])
            yield owner, [owners[hit["document_id"]] for hit in results]
            _progress(f"{direction} queried", i)

    result = _metrics(rankings(), len(documents), 1 if gallery_images else 5)
    result["encoder"] = kb.encoder.name
    result["index_seconds"] = round(indexed - start, 3)
    result["query_seconds"] = round(time.perf_counter() - indexed, 3)
    return result


class _ReplayEncoder:
    """Replay embeddings only for identical in-memory inputs. Never store pair labels."""

    def __init__(self, encoder: _VisionEncoder):
        self.name = encoder.name
        self.similarities = encoder.similarities
        self.rows: dict[bytes, list[np.ndarray]] = defaultdict(list)
        self.used: Counter[bytes] = Counter()

    @staticmethod
    def _key(segment: Segment) -> bytes:
        if segment.image is not None and not segment.text:
            return b"i" + hashlib.sha256(segment.image).digest()
        if segment.text and segment.image is None:
            role = b"q" if segment.meta.get("is_query") else b"d"
            return role + hashlib.sha256(segment.text.encode("utf8")).digest()
        raise ValueError("Replay requires single-modality inputs")

    def remember(self, batch: list[Segment], vectors: np.ndarray) -> None:
        for segment, vector in zip(batch, vectors, strict=True):
            self.rows[self._key(segment)].append(vector)

    def encode(self, batch: list[Segment]) -> np.ndarray:
        output = []
        for segment in batch:
            key = self._key(segment)
            offset = self.used[key]
            # Duplicate caption strings stay in gallery order. Batching can affect
            # their floating-point representations even for identical input text.
            if offset >= len(self.rows.get(key, ())):
                raise ValueError("Catalog replay encountered an unmatched encoder input")
            output.append(self.rows[key][offset])
            self.used[key] += 1
        return np.stack(output)


def _vectors(
    encoder: _VisionEncoder, items, role: str, replay: _ReplayEncoder | None = None
) -> np.ndarray:
    """Encode images once. The two caption roles have different model prompts."""
    size = 16 if role == "photos" else 64
    blocks = []
    for i in range(0, len(items), size):
        batch = []
        for _, _, value in items[i : i + size]:
            if isinstance(value, Path):
                (segment,) = media.extract(value)
            else:
                segment = Segment(text=value.strip(), meta={"is_query": role == "query"})
            batch.append(segment)
        blocks.append(encoder.encode(batch))
        if replay is not None:
            replay.remember(batch, blocks[-1])
        if (i + size) % (size * 8) == 0 or i + size >= len(items):
            print(f"{role} encoded {min(i + size, len(items))}", file=sys.stderr, flush=True)
    return np.vstack(blocks)


def _rank_vectors(gallery: np.ndarray, queries: np.ndarray, measure) -> Iterator[list[int]]:
    """Match the engine's 1024-row dense blocks and its 60-candidate pool at k=10."""
    ids = np.arange(len(gallery))
    blocks = [(ids[i : i + 1024], gallery[i : i + 1024]) for i in range(0, len(gallery), 1024)]
    for q in queries:
        pairs = [
            result for block in blocks for result in _score_block(block, q[None, :], 60, measure)
        ]
        pairs.sort(key=lambda pair: (-pair[1], pair[0]))
        # Match hit_view rounding before the final stable sort, including sub-ULP ties.
        top = sorted(pairs[:60], key=lambda pair: (-round(min(pair[1], 1.0), 7), pair[0]))
        yield [index for index, _ in top[:10]]


def _batched(
    examples: list[Example],
    directions: tuple[str, ...],
    replay_dir: Path | None = None,
    *,
    use_clip: bool = False,
) -> dict:
    """Model-path measurement. Explicitly separate it from raw catalog measurements."""
    photos, titles = _gallery(examples)
    encoder: _VisionEncoder
    if use_clip:
        from .clip_baseline import make_encoder

        encoder = make_encoder()
    else:
        encoder = Encoder()
    replay = _ReplayEncoder(encoder) if replay_dir else None
    started = time.perf_counter()
    visual = _vectors(encoder, photos, "photos", replay)
    visual_time = time.perf_counter() - started
    scores = {}
    expected = {}
    for direction in directions:
        gallery_images = direction == "text-to-image"
        started = time.perf_counter()
        texts = _vectors(encoder, titles, "query" if gallery_images else "document", replay)
        text_time = time.perf_counter() - started
        if gallery_images:
            docs, targets, matrix, queries = photos, titles, visual, texts
        else:
            docs, targets, matrix, queries = titles, photos, texts, visual
        started = time.perf_counter()
        indices = list(_rank_vectors(matrix, queries, encoder.similarities))
        if replay:
            expected[direction] = indices
        rows = (
            (item[1], [docs[index][1] for index in ranking])
            for item, ranking in zip(targets, indices, strict=True)
        )
        result = _metrics(rows, len(docs), 1 if gallery_images else 5)
        result.update(
            encoder=encoder.name,
            shared_photo_seconds=round(visual_time, 3),
            text_seconds=round(text_time, 3),
            ranking_seconds=round(time.perf_counter() - started, 3),
        )
        scores[direction] = result
    if replay and replay_dir:
        print("Pre-replay aggregate", json.dumps(scores), file=sys.stderr, flush=True)
        del encoder
        gc.collect()
        for direction in directions:
            replay.used.clear()
            actual = []
            catalog = _evaluate(examples, replay_dir, direction, encoder=replay, ranks=actual)
            if actual != expected[direction]:
                # Save anonymous positions and counts for diagnosis. Never persist pixels,
                # text, embeddings, gallery keys or direct document identifiers here.
                positions = [
                    i
                    for i, (wanted, got) in enumerate(zip(expected[direction], actual, strict=True))
                    if wanted != got
                ]
                with tempfile.NamedTemporaryFile(
                    mode="w",
                    encoding="utf8",
                    dir=replay_dir.parent,
                    prefix="vision-mismatch-",
                    suffix=".json",
                    delete=False,
                ) as log:
                    json.dump(
                        {
                            "direction": direction,
                            "mismatched_query_ordinals": positions,
                            "catalog": catalog,
                            "batch": scores,
                        },
                        log,
                        indent=2,
                    )
                raise RuntimeError(
                    f"Catalog replay disagrees on {len(positions)} top-10 lists. "
                    f"See {Path(log.name).name} in the benchmark cache."
                )
            if sum(replay.used.values()) != len(examples) * 6:
                raise RuntimeError("Catalog did not consume every embedding exactly once")
            target = scores[direction]
            for field, value in catalog.items():
                if field.endswith("_seconds"):
                    target[f"catalog_{field}"] = value
                elif target[field] != value:
                    raise RuntimeError(f"Catalog replay disagrees on {direction} {field}")
            target["catalog_replay_verified"] = True
            target["matching_top10_lists"] = len(actual)
    return scores


def _dependencies(encoder: str) -> dict[str, str]:
    packages = ["numpy", "pillow", "pyarrow", "scipy"]
    if encoder in {"gemma", "clip"}:
        packages.extend(("torch", "torchvision", "transformers"))
    versions = {"python": platform.python_version()}
    for name in packages:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "unavailable"
    return versions


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/vision"))
    parser.add_argument(
        "--download", action="store_true", help="Fetch the pinned test set if absent"
    )
    parser.add_argument(
        "--batched",
        action="store_true",
        help="Batch model calls and score in memory, bypassing catalog I/O",
    )
    parser.add_argument(
        "--replay-dense",
        action="store_true",
        help="Use batch encoding, then verify metrics via ingest and search",
    )
    parser.add_argument("--images", type=int, choices=(100, 1000), default=1000)
    parser.add_argument("--direction", choices=(*DIRECTIONS, "both"), default="both")
    parser.add_argument("--encoder", choices=("local", "gemma", "clip"), default="local")
    parser.add_argument("--output", type=Path, help="Write an aggregate JSON result")
    args = parser.parse_args(argv)
    if args.replay_dense:
        args.batched = True
    if args.encoder == "clip":
        if not args.batched:
            parser.error("CLIP is a research baseline. Use --batched or --replay-dense.")
    else:
        os.environ["OMNIMIND_ENCODER"] = args.encoder
    os.environ["OMNIMIND_ANN"] = "exact"
    archive = _data_file(args.root, args.download)
    if args.output and args.output.exists() and args.output.samefile(archive):
        parser.error("Do not overwrite the Flickr8k artifact with the report")
    if args.encoder == "clip":
        settings = {
            "clip_batch_size": os.getenv("OMNIMIND_CLIP_BATCH_SIZE", "4"),
            "device": os.getenv("OMNIMIND_CLIP_DEVICE", "cpu"),
            "clip_dtype": os.getenv("OMNIMIND_CLIP_DTYPE", "float32"),
        }
    elif args.encoder == "gemma":
        settings = {"device": os.getenv("OMNIMIND_GEMMA_DEVICE", "cpu")}
        if args.batched:
            settings["gemma_batch_size"] = os.getenv("OMNIMIND_GEMMA_BATCH_SIZE", "1")
    else:
        settings = {"device": "cpu"}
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
            "retrieval": "batched + KnowledgeBase catalog replay / dense / exact / raw"
            if args.replay_dense
            else "batched / _score_block / dense / exact / raw"
            if args.batched
            else "KnowledgeBase.search / dense / exact / raw",
            **settings,
            "omnimind": __version__,
            "dependencies": _dependencies(args.encoder),
            "scores": _batched(
                examples,
                directions,
                scratch if args.replay_dense else None,
                use_clip=args.encoder == "clip",
            )
            if args.batched
            else {d: _evaluate(examples, scratch, d) for d in directions},
        }
    out = json.dumps(report, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(out, encoding="utf8")
    print(out, end="")


if __name__ == "__main__":
    main()
