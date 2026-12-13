"""Compare sealed E5-Omni XM3600 zh rankings with a fresh RGB hybrid catalog."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from contextlib import redirect_stdout
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from benchmarks import photo_fusion
from benchmarks import xm3600_catalog as catalog
from benchmarks import xm3600_fusion as fusion
from benchmarks import xm3600_zh as zh
from omnimind import (
    __version__,
    audio_index,
    core,
    e5,
    embeddings,
    enrich,
    gemma,
    lexical,
    media,
    retrieval,
    storage,
    types,
)
from omnimind._media import common, documents

RULE = {
    "gallery": catalog.RULE["gallery"],
    "encoder": e5.NAME,
    "primary": "rgb",
    "reference": "raw",
    "mode": "hybrid",
    "ann": "exact",
    "limit": 10,
    "cache_mib": 128,
    "ocr": False,
    "model_input_check": "size, decoded RGB bytes and exact caption in original slot order",
    "preview_check": "SHA-256 of every stored JPEG against a preview of the original RGB",
    "metric": "ndcg_at_10",
    "unit": "query",
}


class _Replay(catalog._Replay):
    """Select the E5 product profile while replaying verified model outputs."""

    def __init__(self, recorded):
        super().__init__(recorded)
        self.name = e5.NAME


def _inputs(blobs):
    """Compute each expected preview independently, without holding a second gallery."""
    rows = []
    for blob in blobs:
        with gemma._rgb(blob) as image:
            jpeg = common.preview(image)
        rows.append(
            {
                "raw_sha256": hashlib.sha256(blob).hexdigest(),
                "jpeg_sha256": hashlib.sha256(jpeg).hexdigest(),
            }
        )
    return rows


def _catalog(root, blobs, rows, images, questions, queries):
    if any(not text or text.strip() != text for text in questions):
        raise ValueError("Empty query or leading/trailing whitespace changes E5 input")
    if catalog.RULE["mode"] != RULE["mode"]:
        raise ValueError("Catalog replay no longer uses hybrid search")
    env = {key: value for key, value in os.environ.items() if not key.startswith("OMNIMIND_")}
    env.update(
        OMNIMIND_ENCODER="e5",
        OMNIMIND_IMAGE_INPUT="rgb",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_ANN=RULE["ann"],
        OMNIMIND_CACHE_MB=str(RULE["cache_mib"]),
    )
    # Swap only the benchmark adapter. The product still ingests each file, normalizes
    # vectors, persists previews and invokes the production search for every question.
    with patch.dict(os.environ, env, clear=True), patch.object(catalog, "_Replay", _Replay):
        return catalog._catalog(
            root, blobs, rows, images, questions, queries, limit=RULE["limit"], rgb=True
        )


def _manifest(challenger, seal, rows, rgb):
    modules = (
        catalog,
        fusion,
        photo_fusion,
        zh,
        audio_index,
        core,
        e5,
        embeddings,
        enrich,
        gemma,
        lexical,
        media,
        retrieval,
        storage,
        types,
        common,
        documents,
    )
    paths = [Path(__file__), *(Path(module.__file__) for module in modules)]
    return {
        "protocol": zh.PROTOCOL,
        "method": RULE,
        "omnimind": __version__,
        "numpy": np.__version__,
        "pillow": version("pillow"),
        "source_hashes": {path.name: zh._sha(path) for path in paths},
        "fusion_seal_sha256": zh._sha(challenger / "seal.json"),
        "gemma_seal_sha256": seal["gemma_seal_sha256"],
        "vectors_sha256": seal["vectors_sha256"],
        "inputs_sha256": zh._digest(rows),
        "raw_rank": seal["rankings"]["challenger"],
        "rgb_sha256": zh._digest(rgb),
    }


def _paired(ids, targets, rgb, raw):
    lookup = {doc: i for i, doc in enumerate(ids)}
    labels = np.array([lookup[doc] for doc in targets.values()])
    delta = photo_fusion._metrics(rgb, labels)[1] - photo_fusion._metrics(raw, labels)[1]
    return {
        "mean": float(delta.mean()),
        "improved": int((delta > 0).sum()),
        "regressed": int((delta < 0).sum()),
        "tied": int((delta == 0).sum()),
    }


def _validate(rgb, n, m):
    if (
        not isinstance(rgb, list)
        or len(rgb) != n
        or any(
            not isinstance(row, list)
            or len(row) != RULE["limit"]
            or any(type(i) is not int or not 0 <= i < m for i in row)
            or len(set(row)) != RULE["limit"]
            for row in rgb
        )
    ):
        raise ValueError("Expected complete, distinct in-range RGB top tens")


def run(root, challenger, out, scoring):
    if not scoring and out.exists():
        raise ValueError("Use a fresh output directory")
    data = zh._load(zh._rows(root / zh.FILE))
    questions = list(data.questions.values())
    if any(text.strip() != text for text in questions):
        raise ValueError("Leading/trailing whitespace would change a query during search")
    # Keep rank validation progress off stdout for machine-readable score reports.
    with redirect_stdout(sys.stderr):
        seal, rankings, matrices = fusion._rank(root, challenger, data, encoding=False)
    if seal["model"]["encoder"] != e5.NAME or seal["method"]["dimension"] != e5.DIMENSION:
        raise ValueError("Unexpected E5 replay identity")
    raw = rankings["challenger"]
    images, queries = matrices[2:]
    del matrices, rankings
    ids, blobs = list(data.images), list(data.images.values())
    rows = _inputs(blobs)
    private, manifest = out / "private.json", out / "manifest.json"
    if not scoring:
        out.mkdir(parents=True, exist_ok=False)
        with TemporaryDirectory(dir=out) as tmp:
            rgb = _catalog(Path(tmp), blobs, rows, images, questions, queries)
        _validate(rgb, len(questions), len(ids))
        zh._write(private, {"rgb": rgb})
        zh._write(manifest, _manifest(challenger, seal, rows, rgb))
        return None

    orders = json.loads(private.read_bytes())
    if not isinstance(orders, dict) or set(orders) != {"rgb"}:
        raise ValueError("Unexpected catalog rankings")
    rgb = orders["rgb"]
    _validate(rgb, len(questions), len(ids))
    saved = json.loads(manifest.read_bytes())
    if saved != _manifest(challenger, seal, rows, rgb):
        raise ValueError("Source, protocol, input or rankings changed")
    if list(data.questions) != list(data.targets):
        raise ValueError("Misaligned questions and targets")
    metrics = {
        name: zh._evaluate(ids, run, data.targets, verify=True)
        for name, run in (("raw", raw), ("rgb", rgb))
    }
    return {
        **saved,
        "pytrec_eval_terrier": version("pytrec-eval-terrier"),
        "metrics": metrics,
        "rgb_vs_raw_different_top_ten": sum(a != b for a, b in zip(rgb, raw, strict=True)),
        "rgb_minus_raw": _paired(ids, data.targets, rgb, raw),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("rank", "score"))
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--challenger", type=Path, default=Path("work/e5/encoded"))
    parser.add_argument("--out", type=Path, required=True, help="Private ranking directory")
    parser.add_argument("--output", type=Path, help="Aggregate score JSON (default stdout)")
    args = parser.parse_args()
    if args.output and (
        args.step != "score"
        or args.output.suffix.lower() != ".json"
        or args.output.resolve()
        in {
            (args.out / "private.json").resolve(),
            (args.out / "manifest.json").resolve(),
            (args.root / "seal.json").resolve(),
            (args.challenger / "seal.json").resolve(),
        }
    ):
        parser.error("Use --output only with score and a separate aggregate JSON file")
    report = run(args.root, args.challenger, args.out, args.step == "score")
    if report is not None:
        if args.output:
            zh._write(args.output, report)
        else:
            print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
