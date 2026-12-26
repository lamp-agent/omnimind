"""Seal equal-weight image retrieval rankings on XM3600 zh, then score offline."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import tempfile
from functools import cache
from importlib.metadata import version
from pathlib import Path

import numpy as np

from benchmarks import photo_fusion
from benchmarks import xm3600_zh as zh
from omnimind import __version__
from omnimind.types import Segment

WIDTH = 3584
METHOD = {
    "image_batch_size": 4,
    "query_batch_size": 32,
    "dimension": WIDTH,
    "image_input": "original bytes",
    "query_input": "original caption with is_query",
    "fusion": "mean of signed float32 cosine scores across full gallery",
    "tie_break": "descending document ID",
    "draws": 5000,
    "seed": 20261213,
    "primary": ["fusion_minus_gemma", "fusion_minus_challenger"],
    "familywise_alpha": 0.05,
    "correction": "Bonferroni",
}
_DEPENDENCIES = ("pillow", "pyarrow", "torch", "torchvision", "transformers", "safetensors")


def _name():
    from omnimind.e5 import NAME

    return NAME


def _encoder():
    from omnimind.e5 import E5Encoder

    encoder = E5Encoder()
    if encoder.name != _name():
        raise ValueError("Unexpected E5 encoder identity")
    return encoder


def _sources():
    base = Path(zh.gemma.__file__).parent
    return {
        "encoder_sha256": zh._sha(base / "e5.py"),
        "stream_sha256": zh._sha(base / "_embeddings" / "e5_stream.py"),
        "driver_sha256": zh._sha(Path(__file__)),
    }


def _model():
    return {
        "encoder": _name(),
        "stream": os.environ.get("OMNIMIND_E5_STREAM", "0"),
        "resident_layers": str(int(os.environ.get("OMNIMIND_E5_RESIDENT_LAYERS", "0"))),
        **_sources(),
        "python": platform.python_version(),
        "omnimind": __version__,
        "numpy": np.__version__,
        **{pkg: version(pkg) for pkg in _DEPENDENCIES},
    }


def _gemma(root, data):
    seal = json.loads((root / "seal.json").read_bytes())
    model = seal["model"]
    if (
        set(seal) != {"protocol", "model", "ranking"}
        or seal["protocol"] != zh.PROTOCOL
        or model.get("encoder") != zh.ENCODER
        or model.get("batch_size") != 4
        or any(model.get(k) != v for k, v in zh._sources().items())
    ):
        raise ValueError("Unexpected Gemma protocol, encoder or source files")
    # Use the original manifest verbatim, including its recorded package versions.
    images = zh._blocks(root, model, "image", list(data.images.values()))
    queries = zh._blocks(root, model, "query", list(data.questions.values()))
    return seal, images, queries


def _check(vectors, count):
    if (
        not isinstance(vectors, np.ndarray)
        or vectors.shape != (count, WIDTH)
        or vectors.dtype != np.float32
        or not np.isfinite(vectors).all()
        or not np.allclose(np.linalg.norm(vectors, axis=1), 1, rtol=1e-5)
    ):
        raise ValueError("Expected normalized finite float32 E5 vectors of width 3584")


def _blocks(directory, model, kind, values, factory=None):
    """Group consecutive missing blocks for streaming. Never repair a sealed run."""
    if kind == "query" and any(len(q.encode()) > 512 for q in values):
        raise ValueError("XM3600 captions must use the short text batching path")
    ready = {}
    step = 32 if kind == "image" else 128
    matrix = np.empty((len(values), WIDTH), dtype=np.float32)
    for start in range(0, len(values), step):
        block = values[start : start + step]
        path = directory / f"{kind}-{start:05}.npz"
        key = zh._digest([zh.PROTOCOL, METHOD, model, kind, start, len(block)])
        cached = path.exists()
        if cached:
            with np.load(path, allow_pickle=False) as archive:
                vectors = archive["vectors"]
                saved = archive["digest"].item()
        else:
            if factory is None:
                raise ValueError("Incomplete E5 checkpoint set")
            if (directory / "pause").exists():
                raise SystemExit(75)
            if start not in ready:
                encoder = factory()
                count = 1
                if getattr(encoder, "streaming", False) is True:
                    # Preserve 4/32 inference minibatches and 32/128 checkpoint boundaries.
                    # Read each layer once for several adjacent, uncached checkpoints.
                    limit = 4 if kind == "image" else 8
                    while count < limit and start + count * step < len(values):
                        if (directory / f"{kind}-{start + count * step:05}.npz").exists():
                            break
                        count += 1
                segments = [
                    Segment(modality="image", image=value)
                    if kind == "image"
                    else Segment(text=value, meta={"is_query": True})
                    for value in values[start : start + count * step]
                ]
                group = encoder.encode(segments)
                _check(group, len(segments))
                ready = {start + j: group[j : j + step] for j in range(0, len(segments), step)}
            vectors = ready.pop(start)
        _check(vectors, len(block))
        digest = hashlib.sha256(key.encode() + vectors.tobytes()).hexdigest()
        if cached:
            if saved != digest:
                raise ValueError("E5 checkpoint identity or vector digest mismatch")
        else:
            with tempfile.TemporaryDirectory(dir=directory) as tmp:
                stage = Path(tmp) / "block.npz"
                np.savez(stage, vectors=vectors, digest=digest)
                stage.replace(path)
        matrix[start : start + len(block)] = vectors
        status = "verified" if cached else "encoded"
        print(status, kind, start + len(block), "of", len(values), flush=True)
    return matrix


def _rank(root, directory, data, *, encoding):
    if root.resolve() == directory.resolve():
        raise ValueError("Use a separate challenger directory")
    path = directory / "seal.json"
    saved = None
    if path.exists():
        saved = json.loads(path.read_bytes())
        if not isinstance(saved, dict) or "model" not in saved:
            raise ValueError("Malformed E5 seal")
    if not encoding and saved is None:
        raise ValueError("Seal E5 rankings with encode before scoring")
    ids = list(data.images)
    gemma, images, queries = _gemma(root, data)
    if saved is None:
        print("Checking frozen Gemma ranking", flush=True)
        if zh._rank(ids, images, queries)[1] != gemma["ranking"]:
            raise ValueError("Gemma ranking checksum mismatch")
        model = _model()
        directory.mkdir(parents=True, exist_ok=True)
        factory = cache(_encoder)
    else:
        model = saved["model"]
        if (
            not isinstance(model, dict)
            or set(model)
            != {
                "encoder",
                "python",
                "omnimind",
                "numpy",
                "stream",
                "resident_layers",
                *_DEPENDENCIES,
                *_sources(),
            }
            or any(model[k] != value for k, value in _sources().items())
            or model["stream"] not in ("0", "1")
            or model["resident_layers"] not in tuple(str(i) for i in range(29))
            or (model["stream"] == "0" and model["resident_layers"] != "0")
            or model.get("encoder") != _name()
            or any(
                not isinstance(value, str) or "/" in value or "\\" in value
                for key, value in model.items()
                if key != "encoder"
            )
        ):
            raise ValueError("Unexpected sealed E5 encoder identity")
        factory = None
    ci = _blocks(directory, model, "image", list(data.images.values()), factory)
    cq = _blocks(directory, model, "query", list(data.questions.values()), factory)
    if factory is not None:
        factory.cache_clear()
    if any(model[k] != value for k, value in _sources().items()):
        raise ValueError("Encoder source changed during the run")
    print("Ranking three full galleries", flush=True)
    matrices = (images, queries, ci, cq)
    rankings, checks = photo_fusion.rank_matrices(*matrices, document_ids=ids)
    if checks["gemma"] != gemma["ranking"]:
        raise ValueError("Gemma ranking checksum mismatch")
    seal = {
        "protocol": zh.PROTOCOL,
        "gemma_seal_sha256": zh._sha(root / "seal.json"),
        "method": METHOD,
        "model": model,
        "source_sha256": {
            "driver": zh._sha(Path(__file__)),
            "fusion": zh._sha(Path(photo_fusion.__file__)),
        },
        "vectors_sha256": {
            kind: hashlib.sha256(matrix).hexdigest()
            for kind, matrix in zip(("images", "queries"), (ci, cq), strict=True)
        },
        "rankings": checks,
    }
    if saved is None:
        zh._write(path, seal)
    elif saved != seal:
        raise ValueError("Sealed protocol, source, vectors or rankings changed")
    return seal, rankings, matrices


def encode(root, directory, data):
    os.environ["HF_HUB_OFFLINE"] = "1"
    _rank(root, directory, data, encoding=True)
    print("Sealed all three rankings", flush=True)


def score(root, directory, data):
    """Revalidate each sealed ranking before evaluating any target assignments."""
    seal, rankings, matrices = _rank(root, directory, data, encoding=False)
    ids = list(data.images)
    if list(data.questions) != list(data.targets) or not set(data.targets.values()).issubset(ids):
        raise ValueError("Misaligned XM3600 questions and target photos")
    owner = {doc: index for index, doc in enumerate(ids)}
    targets = [owner[doc] for doc in data.targets.values()]
    result = photo_fusion.evaluate(
        *matrices, targets, document_ids=ids, draws=METHOD["draws"], seed=METHOD["seed"]
    )
    for name, rows in rankings.items():
        metrics = result["systems"][name]
        if any(metrics[key] != value for key, value in seal["rankings"][name].items()):
            raise ValueError("Scored rankings differ from sealed predictions")
        # The standalone XM3600 scorer verifies every query against pytrec_eval
        # before reporting aggregate values at the MTEB precision of five places.
        checked = zh._evaluate(ids, rows, data.targets, verify=True)
        if any(round(metrics[key], 5) != value for key, value in checked.items()):
            raise ValueError("Fusion metrics disagree with the TREC-verified XM3600 scorer")
    return {
        **seal,
        "gemma_encoder": zh.ENCODER,
        "pytrec_eval_terrier": version("pytrec-eval-terrier"),
        **result,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--challenger", type=Path, default=Path("work/e5/encoded"))
    stages = parser.add_subparsers(dest="stage", required=True)
    stages.add_parser("encode")
    stages.add_parser("score").add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    data = zh._load(zh._rows(args.root / zh.FILE))
    if args.stage == "encode":
        encode(args.root, args.challenger, data)
    else:
        if (
            args.output.resolve()
            in {(args.root / "seal.json").resolve(), (args.challenger / "seal.json").resolve()}
            or args.output.suffix.lower() != ".json"
        ):
            parser.error("Use a separate .json output file")
        zh._write(args.output, score(args.root, args.challenger, data))


if __name__ == "__main__":
    main()
