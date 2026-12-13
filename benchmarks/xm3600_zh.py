"""Pinned MTEB 2.13.1 XM3600T2IRetrieval Chinese test. See docs/xm3600-zh.md."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import tempfile
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
from PIL import Image

from benchmarks.vidore_score import _verify_trec, metrics_for_query
from omnimind import __version__, gemma
from omnimind.types import Segment

REVISION = "536cd45bbfe53de9b08c0483bb4a76a4bd3673fa"
FILE = "zh-00000-of-00001.parquet"
SIZE = 185_058_716
SHA256 = "9fee09b4ff70857c861bdd32b07ad2e888d6619468df2437590f47e6da65fb5d"
ENCODER = "gemma2:768:v1:bfloat16:2a23fb7c122e76b4d88de935"
PROTOCOL = {
    "task": "XM3600T2IRetrieval",
    "mteb_protocol": "2.13.1",
    "dataset": "mteb/xm3600",
    "revision": REVISION,
    "subset": "zh",
    "split": "test",
    "direction": "text-to-image",
    "shard_sha256": SHA256,
    "images_sha256": "94bc5965f14029fcc73a95bd011bdbccc73449477de5f0a03f5e0282e10bf77e",
    "queries_and_qrels_sha256": "9aeebafed1e740438ee4f8aebf64a3ec7b3917df32359823647e9eb2672a6ede",
    "images": 3600,
    "queries": 7174,
    "unique_trimmed_queries": 7165,
}


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _digest(obj):
    data = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(data.encode()).hexdigest()


def _write(path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stage = Path(tmp) / "metadata"
        stage.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        stage.replace(path)


def _rows(path):
    if path.stat().st_size != SIZE or _sha(path) != SHA256:
        raise ValueError("Unexpected XM3600 zh shard size or checksum")
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as archive:
        for batch in archive.iter_batches(
            batch_size=32, columns=["image_id", "image.bytes", "captions"], use_threads=False
        ):
            yield from batch.to_pylist()


@dataclass
class Inputs:
    images: dict[str, bytes]
    questions: dict[str, str]
    targets: dict[str, str]


def _load(rows, *, check_pixels=False):
    """Preserve row and caption slot order. Only the scorer needs the assignments."""
    images, questions, targets = {}, {}, {}
    fingerprints, pixels = set(), set()
    image_records, query_records = [], []
    for row in rows:
        key, captions = row["image_id"], row["captions"]
        blob = (row["image"] or {}).get("bytes")
        if not isinstance(key, str) or not key or not blob or not captions:
            raise ValueError("Missing image, identifier or captions")
        doc = "corpus-" + key
        sha = hashlib.sha256(blob).hexdigest()
        if doc in images or sha in fingerprints:
            raise ValueError("Repeated image ID or content")
        if check_pixels:
            with Image.open(io.BytesIO(blob)) as im:
                rgb = hashlib.sha256(str(im.size).encode() + im.convert("RGB").tobytes()).digest()
            if rgb in pixels:
                raise ValueError("Repeated RGB pixels")
            pixels.add(rgb)
        images[doc] = blob
        fingerprints.add(sha)
        image_records.append((doc, sha))
        for index, caption in enumerate(captions):
            query = f"query-{key}-{index}"
            if not isinstance(caption, str) or not caption.strip() or query in questions:
                raise ValueError("Empty description or repeated query identifier")
            questions[query] = caption
            targets[query] = doc
            query_records.append((query, caption, doc))
    checks = {
        "images": len(images),
        "queries": len(questions),
        "unique_trimmed_queries": len({q.strip() for q in questions.values()}),
        "images_sha256": _digest(image_records),
        "queries_and_qrels_sha256": _digest(query_records),
    }
    if any(PROTOCOL[key] != value for key, value in checks.items()):
        raise ValueError("XM3600 zh input fingerprint mismatch")
    return Inputs(images, questions, targets)


def _check_vectors(vectors, count):
    if (
        vectors.shape != (count, 768)
        or vectors.dtype != np.float32
        or not np.isfinite(vectors).all()
        or not np.allclose(np.linalg.norm(vectors, axis=1), 1, rtol=1e-5)
    ):
        raise ValueError("Expected finite, normalized float32 vectors of width 768")


def _blocks(root, model, kind, values, encoder=None):
    """Bound retries to one block. Bind each checkpoint to the protocol, model and position."""
    step = 32 if kind == "image" else 128
    parts = []
    for start in range(0, len(values), step):
        block = values[start : start + step]
        path = root / f"{kind}-{start:05}.npz"
        key = _digest([PROTOCOL, model, kind, start, len(block)])
        if path.exists():
            with np.load(path, allow_pickle=False) as cache:
                vectors = cache["vectors"]
                saved = cache["digest"].item()
            _check_vectors(vectors, len(block))
            if saved != hashlib.sha256(key.encode() + vectors.tobytes()).hexdigest():
                raise ValueError("Checkpoint does not match run or vector digest")
        else:
            if encoder is None:
                raise ValueError("Incomplete checkpoint set")
            if (root / "pause").exists():
                raise SystemExit(75)
            segments = [
                Segment(modality="image", image=value)
                if kind == "image"
                else Segment(text=value, meta={"is_query": True})
                for value in block
            ]
            vectors = encoder.encode(segments)
            _check_vectors(vectors, len(block))
            digest = hashlib.sha256(key.encode() + vectors.tobytes()).hexdigest()
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                stage = Path(tmp) / "block.npz"
                np.savez(stage, vectors=vectors, digest=digest)
                stage.replace(path)
            print(kind, start + len(block), "of", len(values), flush=True)
        parts.append(vectors)
    return np.concatenate(parts)


def _rank(ids, images, queries):
    """Exact signed cosine search, resolving ties by descending TREC document ID."""
    if len(ids) < 10 or len(set(ids)) != len(ids) or not len(queries):
        raise ValueError("Expected a unique gallery and at least one query")
    _check_vectors(images, len(ids))
    _check_vectors(queries, len(queries))
    ids = np.asarray(ids)
    result, ties = [], 0
    secondary = np.argsort(np.argsort(ids))
    for start in range(0, len(queries), 64):
        batch = queries[start : start + 64]
        for row in np.einsum("ij,kj->ik", images, batch, optimize=False).T:
            top = np.lexsort((secondary, row))[::-1]
            if len(top) > 10 and row[top[9]] == row[top[10]]:
                ties += 1
            result.append(top[:10].tolist())
    return result, {"top10_sha256": _digest(result), "boundary_ties": ties}


def _run(root, data, model, encoder=None):
    images = _blocks(root, model, "image", list(data.images.values()), encoder)
    queries = _blocks(root, model, "query", list(data.questions.values()), encoder)
    return _rank(list(data.images), images, queries)


def _evaluate(ids, rankings, targets, *, verify=False):
    if not targets or len(rankings) != len(targets) or not set(targets.values()).issubset(ids):
        raise ValueError("Incomplete query coverage or mismatched gallery")
    gold, run, rows = {}, {}, []
    for (qid, target), order in zip(targets.items(), rankings, strict=True):
        if len(set(order)) != 10 or len(order) != 10 or min(order) < 0 or max(order) >= len(ids):
            raise ValueError("Expected ten distinct in-range predictions")
        gold[qid] = {target: 1}
        run[qid] = [ids[index] for index in order]
        rows.append(metrics_for_query(run[qid], gold[qid]))
    metrics = {}
    for key, name in (
        ("ndcg_cut_10", "ndcg_at_10"),
        ("recall_1", "recall_at_1"),
        ("recall_5", "recall_at_5"),
        ("recall_10", "recall_at_10"),
    ):
        metrics[name] = round(sum(row[key] for row in rows) / len(rows), 5)
    if verify:
        _verify_trec(gold, run, list(targets), rows)
    return metrics


def _sources():
    return {
        "benchmark_sha256": _sha(Path(__file__)),
        "gemma_sha256": _sha(Path(gemma.__file__)),
        "scorer_sha256": _sha(Path(__file__).with_name("vidore_score.py")),
    }


def encode(root, data):
    os.environ.update(
        OMNIMIND_GEMMA_BATCH_SIZE="4",
        OMNIMIND_GEMMA_DTYPE="bfloat16",
        HF_HUB_OFFLINE="1",
    )
    encoder = gemma.GemmaEncoder()
    if encoder.name != ENCODER:
        raise ValueError("Wrong local EmbeddingGemma 2 snapshot")
    import torch

    device = os.environ.get("OMNIMIND_GEMMA_DEVICE", "cpu")
    model = {
        "encoder": encoder.name,
        "batch_size": 4,
        "device": device,
        "gpu": torch.cuda.get_device_name(device) if device.startswith("cuda") else None,
        "python": platform.python_version(),
        "omnimind": __version__,
        "numpy": np.__version__,
        **{
            name: version(name)
            for name in ("pillow", "pyarrow", "torch", "torchvision", "transformers")
        },
        **_sources(),
    }
    _, seal = _run(root, data, model, encoder)
    _write(root / "seal.json", {"model": model, "protocol": PROTOCOL, "ranking": seal})


def score(root, data):
    seal = json.loads((root / "seal.json").read_text(encoding="utf-8"))
    model = seal["model"]
    if (
        seal["protocol"] != PROTOCOL
        or model["encoder"] != ENCODER
        or model["batch_size"] != 4
        or any(model[k] != v for k, v in _sources().items())
    ):
        raise ValueError("Unexpected protocol, encoder or source files")
    rankings, checks = _run(root, data, model)
    if checks != seal["ranking"]:
        raise ValueError("Ranking checksum mismatch")
    metrics = _evaluate(list(data.images), rankings, data.targets, verify=True)
    return {
        "protocol": PROTOCOL,
        "model": model,
        "ranking": checks,
        "pytrec_eval_terrier": version("pytrec-eval-terrier"),
        "metrics": metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    stages = parser.add_subparsers(dest="stage", required=True)
    stages.add_parser("audit")
    stages.add_parser("encode")
    stages.add_parser("score").add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = _load(_rows(args.root / FILE), check_pixels=args.stage == "audit")
    if args.stage == "audit":
        print(json.dumps(PROTOCOL, indent=2))
    elif args.stage == "encode":
        encode(args.root, data)
    else:
        _write(args.output, score(args.root, data))


if __name__ == "__main__":
    main()
