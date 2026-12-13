"""Frozen Flickr8k English text-to-photo transfer test on original JPEG inputs."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import tempfile
from importlib.metadata import version
from pathlib import Path

import numpy as np

from benchmarks import gallery, vision
from benchmarks import xm3600_zh as zh
from omnimind import __version__, gemma, types
from omnimind.types import Segment

DATA = Path("work/vision/flickr8k-test.parquet")
ROOT = Path("work/gallery-transfer")
PROTOCOL = {
    "name": "flickr8k-original-gallery-transfer-v1",
    "dataset": "jxie/flickr8k",
    "split": "test",
    "direction": "English text to original JPEG",
    "revision": vision.REVISION,
    "shard_sha256": vision.SHA256,
    "images": 1000,
    "queries": 5000,
    "distinct_trimmed_queries": 4993,
    "images_sha256": "ca5e30e25cbc6722588d1d39a828c70666145d8bf61bee311c947580d442d919",
    "queries_and_qrels_sha256": "01c06045d3c45a1b82c777b4a2b449c20b53b4d94a5de903e5ce140430f1e246",
}
RULE = {
    "baseline": "cosine",
    "primary": "both_half",
    "diagnostics": ["query_quarter", "query_half"],
    "metric": "ndcg_at_10",
    "bootstrap_unit": "target photograph",
    "bootstrap_draws": 5000,
    "seed": 20261213,
}
METHODS = (RULE["baseline"], RULE["primary"], *RULE["diagnostics"])
WEIGHTS = "197a32965d4b1105faf060417baa899e193fb73cd401f42ec9295234d5553d79"


def _rows(path):
    import pyarrow.parquet as pq

    columns = ["image.bytes", *[f"caption_{i}" for i in range(5)]]
    with pq.ParquetFile(path) as archive:
        if archive.metadata.num_rows != PROTOCOL["images"]:
            raise ValueError("Unexpected number of photos")
        for batch in archive.iter_batches(batch_size=16, columns=columns, use_threads=False):
            yield from batch.to_pylist()


def _ids():
    return [vision._key("photo", i) for i in range(PROTOCOL["images"])]


def _load(rows, *, keep_images=True):
    """Keep every slot in source order. No catalog preview conversion or enrichment."""
    photos, questions, images, assignments = [], [], [], []
    seen = set()
    for doc, row in zip(_ids(), rows, strict=True):
        blob = (row["image"] or {}).get("bytes")
        if not isinstance(blob, bytes) or not blob.startswith(b"\xff\xd8"):
            raise ValueError("Missing or invalid JPEG")
        digest = hashlib.sha256(blob).hexdigest()
        if digest in seen:
            raise ValueError("Repeated JPEG")
        seen.add(digest)
        images.append((doc, digest))
        if keep_images:
            photos.append(blob)
        for i in range(5):
            caption = row[f"caption_{i}"]
            if not isinstance(caption, str) or not caption.strip():
                raise ValueError("Missing caption")
            text = caption.strip()
            assignments.append((vision._key("text", len(questions)), text, doc))
            questions.append(text)
    if (
        zh._digest(images) != PROTOCOL["images_sha256"]
        or zh._digest(assignments) != PROTOCOL["queries_and_qrels_sha256"]
        or len(questions) != PROTOCOL["queries"]
        or len(set(questions)) != PROTOCOL["distinct_trimmed_queries"]
    ):
        raise ValueError("Unexpected Flickr8k input fingerprint")
    return photos, questions


def _identity():
    return {
        "protocol": PROTOCOL,
        "rule": RULE,
        "encoder": zh.ENCODER,
        "weights_sha256": WEIGHTS,
        "batch_size": 4,
        "sources": {
            **zh._sources(),
            "transfer_sha256": zh._sha(Path(__file__)),
            "gallery_sha256": zh._sha(Path(gallery.__file__)),
            "vision_sha256": zh._sha(Path(vision.__file__)),
            "segments_sha256": zh._sha(Path(types.__file__)),
        },
    }


def _runtime():
    import torch

    device = os.environ.get("OMNIMIND_GEMMA_DEVICE", "cpu")
    return {
        "device": device,
        "gpu": torch.cuda.get_device_name(device) if device.startswith("cuda") else None,
        "python": platform.python_version(),
        "omnimind": __version__,
        "numpy": np.__version__,
        **{k: version(k) for k in ("pillow", "pyarrow", "torch", "torchvision", "transformers")},
    }


def _blocks(root, identity, kind, values=None, encoder=None):
    """Use a Flickr-specific namespace and validate cached blocks even on resume."""
    count, size = (PROTOCOL["images"], 32) if kind == "image" else (PROTOCOL["queries"], 128)
    parts = []
    for start in range(0, count, size):
        n = min(size, count - start)
        key = zh._digest([identity, kind, start, n]).encode()
        path = root / f"flickr8k-{kind}-{start:05}.npz"
        if path.exists():
            with np.load(path, allow_pickle=False) as cache:
                vectors, saved = cache["vectors"], cache["digest"].item()
            zh._check_vectors(vectors, n)
            if saved != hashlib.sha256(key + vectors.tobytes()).hexdigest():
                raise ValueError("Flickr8k checkpoint digest mismatch")
        else:
            if encoder is None:
                raise ValueError("Missing Flickr8k checkpoint")
            if (root / "pause").exists():
                raise SystemExit(75)
            segments = [
                Segment(modality="image", image=x)
                if kind == "image"
                else Segment(text=x, meta={"is_query": True})
                for x in values[start : start + n]
            ]
            vectors = encoder.encode(segments)
            zh._check_vectors(vectors, n)
            digest = hashlib.sha256(key + vectors.tobytes()).hexdigest()
            with tempfile.TemporaryDirectory(dir=root) as tmp:
                stage = Path(tmp) / "batch.npz"
                np.savez(stage, vectors=vectors, digest=digest)
                stage.replace(path)
            print(kind, start + n, "of", count, flush=True)
        parts.append(vectors)
    return np.concatenate(parts)


def _fingerprints(images, queries):
    return {
        "image_vectors_sha256": hashlib.sha256(images.tobytes()).hexdigest(),
        "query_vectors_sha256": hashlib.sha256(queries.tobytes()).hexdigest(),
    }


def _seal(path, data):
    if path.exists():
        if json.loads(path.read_bytes()) != data:
            raise ValueError("Refusing to replace a different seal")
        return
    zh._write(path, data)


def encode(root, path=DATA):
    vision._verify(path)
    if (root / "pause").exists():
        raise SystemExit(75)
    photos, questions = _load(_rows(path))
    root.mkdir(parents=True, exist_ok=True)
    os.environ.update(
        OMNIMIND_GEMMA_BATCH_SIZE="4",
        OMNIMIND_GEMMA_DTYPE="bfloat16",
        HF_HUB_OFFLINE="1",
    )
    encoder = gemma.GemmaEncoder()
    weights = Path(os.environ["OMNIMIND_GEMMA_PATH"]).expanduser() / "model.safetensors"
    if encoder.name != zh.ENCODER or zh._sha(weights) != WEIGHTS:
        raise ValueError("Unexpected EmbeddingGemma 2 snapshot")
    key = {"identity": _identity(), "runtime": _runtime()}
    seal = root / "flickr8k-encoded.json"
    if seal.exists():
        encoder = None
    images = _blocks(root, key, "image", photos, encoder)
    queries = _blocks(root, key, "query", questions, encoder)
    _seal(seal, {**key, **_fingerprints(images, queries)})


def _predictions(root):
    encoded = json.loads((root / "flickr8k-encoded.json").read_bytes())
    key = {"identity": _identity(), "runtime": encoded["runtime"]}
    if key["identity"] != encoded["identity"]:
        raise ValueError("Protocol, model or source mismatch")
    images = _blocks(root, key, "image")
    queries = _blocks(root, key, "query")
    if encoded != {**key, **_fingerprints(images, queries)}:
        raise ValueError("Encoded vector fingerprint mismatch")
    runs, hashes = {}, {}
    ids = _ids()
    for method in METHODS:
        runs[method], hashes[method] = zh._rank(
            ids, *gallery.representations(images, queries, method)
        )
    return runs, {**encoded, "rankings": hashes}


def _paired(ids, targets, primary, baseline):
    """Resample whole photographs, keeping their five descriptions paired across methods."""
    owners = {doc: i for i, doc in enumerate(ids)}
    gold = np.asarray([owners[doc] for doc in targets.values()])
    if len(owners) != len(ids) or not np.all(np.bincount(gold, minlength=len(ids)) == 5):
        raise ValueError("Expected five queries per unique photo")

    def gains(rankings):
        order = np.asarray(rankings)
        if (
            order.shape != (len(gold), 10)
            or not np.issubdtype(order.dtype, np.integer)
            or np.any(order < 0)
            or np.any(order >= len(ids))
            or np.any(np.diff(np.sort(order, axis=1), axis=1) == 0)
        ):
            raise ValueError("Expected complete, distinct top tens")
        hits = order == gold[:, None]
        rank = np.where(hits.any(axis=1), 1 + hits.argmax(axis=1), 11)
        ndcg = np.where(rank <= 10, 1 / np.log2(1 + rank), 0)
        return np.column_stack((ndcg, rank <= 1, rank <= 5, rank <= 10))

    delta = gains(primary) - gains(baseline)
    by_photo = np.zeros((len(ids), 4), dtype=np.float64)
    np.add.at(by_photo, gold, delta / 5)
    rng = np.random.default_rng(RULE["seed"])
    samples = []
    for _ in range(RULE["bootstrap_draws"] // 50):
        picks = rng.integers(len(ids), size=(50, len(ids)))
        samples.append(by_photo[picks].mean(axis=1))
    bounds = np.quantile(np.vstack(samples), [0.025, 0.975], axis=0)
    result = {"clusters": len(ids)}
    for j, name in enumerate(("ndcg_at_10", "recall_at_1", "recall_at_5", "recall_at_10")):
        result[name] = {
            "mean": float(by_photo[:, j].mean()),
            "ci95": bounds[:, j].tolist(),
            "improved_photos": int((by_photo[:, j] > 1e-12).sum()),
            "regressed_photos": int((by_photo[:, j] < -1e-12).sum()),
            "tied_photos": int((np.abs(by_photo[:, j]) <= 1e-12).sum()),
        }
    return result


def score(root):
    runs, seal = _predictions(root)
    if seal != json.loads((root / "flickr8k-rank.json").read_bytes()):
        raise ValueError("Ranking or protocol changed after sealing")
    ids = _ids()
    targets = {vision._key("text", i): ids[i // 5] for i in range(PROTOCOL["queries"])}
    metrics = {name: zh._evaluate(ids, run, targets, verify=True) for name, run in runs.items()}
    return {
        **seal,
        "pytrec_eval_terrier": version("pytrec-eval-terrier"),
        "metrics": metrics,
        "primary_minus_cosine": _paired(
            ids, targets, runs[RULE["primary"]], runs[RULE["baseline"]]
        ),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("audit", "encode", "rank", "score"))
    parser.add_argument("--data", type=Path, default=DATA)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    if args.phase == "encode":
        encode(args.root, args.data)
        return
    vision._verify(args.data)
    if args.phase == "audit":
        _load(_rows(args.data), keep_images=False)
        print(json.dumps({"identity": _identity()}, indent=2))
    elif args.phase == "rank":
        _, seal = _predictions(args.root)
        _seal(args.root / "flickr8k-rank.json", seal)
    else:
        report = score(args.root)
        _seal(args.root / "flickr8k-report.json", report)
        print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
