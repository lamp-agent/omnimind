"""Replay both sealed XM3600 zh vector streams through the production dual encoder."""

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

from benchmarks import xm3600_catalog as catalog
from benchmarks import xm3600_e5_catalog as single
from benchmarks import xm3600_fusion as fusion
from benchmarks import xm3600_zh as zh
from omnimind import e5, embeddings, gemma
from omnimind._embeddings import dual
from omnimind._embeddings.dual import DualEncoder, dual_name

RULE = {
    **single.RULE,
    "encoder": dual_name(zh.ENCODER),
    "channels": [e5.NAME, zh.ENCODER],
    "dimension": e5.DIMENSION + gemma.DIMENSION,
    "raw": "equal-weight signed cosine fusion of original-image and query vectors",
    "rgb": "production dual encoder and exact RGB hybrid catalog search",
}


def _expected(images, queries):
    return {
        "e5": {"images": images, "queries": queries},
        "gemma": {"images": images, "queries": queries},
        "dual": {"images": images, "queries": queries},
        "full_gallery_queries": queries,
        "scored_pairs": images * queries,
    }


class _Replay(embeddings.Encoder):
    """Observe both backend inputs, combined vectors and production similarity calls."""

    def __init__(self, e5_source, gemma_source):
        e5_source.name, gemma_source.name = e5.NAME, zh.ENCODER
        self.sources = {"e5": e5_source, "gemma": gemma_source}
        self._backend = DualEncoder(e5_source, gemma_source)
        self.name = self._backend.name
        if self.name != RULE["encoder"]:
            raise ValueError("Unexpected dual encoder identity")
        self.combined = {"images": 0, "queries": 0}
        self.scored = np.zeros(len(e5_source.questions), dtype=np.int64)

    def encode(self, segments):
        result = super().encode(segments)
        key = "images" if segments[0].image else "queries"
        index = self.combined[key]
        expected = np.concatenate(
            [getattr(source, key)[index] for source in self.sources.values()]
        ) / np.sqrt(2.0)
        if result.shape != (1, RULE["dimension"]) or not np.allclose(
            result[0], expected, rtol=2e-5, atol=1e-7
        ):
            raise ValueError("Combined vector differs from equal-weight E5 and Gemma inputs")
        self.combined[key] += 1
        return result

    def similarities(self, vectors, queries):
        q = self.combined["queries"]
        if not q or len(queries) != 1 or any(source.q != q for source in self.sources.values()):
            raise ValueError("Unexpected dual query coverage or order")
        scores = self._backend.similarities(vectors, queries)
        self.scored[q - 1] += len(vectors)
        return scores

    def coverage(self):
        counts = {
            key: {"images": source.i, "queries": source.q} for key, source in self.sources.items()
        }
        return {
            **counts,
            "dual": dict(self.combined),
            "full_gallery_queries": int((self.scored == self.combined["images"]).sum()),
            "scored_pairs": int(self.scored.sum()),
        }


def _catalog(root, blobs, rows, matrices, questions):
    gi, gq, ci, cq = matrices
    second = catalog._Recorded(rows, gi, questions, gq, originals=blobs)
    adapter = None

    def build(first):
        nonlocal adapter
        adapter = _Replay(first, second)
        return adapter

    if any(not text or text.strip() != text for text in questions):
        raise ValueError("Empty query or leading/trailing whitespace changes the model input")
    if catalog.RULE["mode"] != RULE["mode"]:
        raise ValueError("Expected hybrid catalog search")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    env.update(
        OMNIMIND_ANN=RULE["ann"],
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_CACHE_MB=str(RULE["cache_mib"]),
        OMNIMIND_IMAGE_INPUT="rgb",
    )
    # The common benchmark creates the first _Recorded and checks every stored JPEG.
    # Replace its adapter factory only. Both backends receive the same real segments.
    with patch.dict(os.environ, env, clear=True), patch.object(catalog, "_Replay", build):
        rgb = catalog._catalog(root, blobs, rows, ci, questions, cq, limit=RULE["limit"], rgb=True)
    coverage = adapter.coverage()
    if coverage != _expected(len(blobs), len(questions)):
        raise ValueError("Incomplete dual vector or full-gallery similarity coverage")
    return rgb, coverage


def _manifest(challenger, seal, rows, rgb, matrices, coverage):
    meta = single._manifest(challenger, seal, rows, rgb)
    paths = [Path(__file__), Path(dual.__file__)]
    meta["source_hashes"].update({p.name: zh._sha(p) for p in paths})
    gi, gq, _, _ = matrices
    return {
        **meta,
        "method": RULE,
        "raw_rank": seal["rankings"]["fusion"],
        "vectors_sha256": {
            "e5": seal["vectors_sha256"],
            "gemma": {
                "images": hashlib.sha256(gi).hexdigest(),
                "queries": hashlib.sha256(gq).hexdigest(),
            },
        },
        "coverage": coverage,
    }


def run(root, challenger, out, scoring):
    if not scoring and out.exists():
        raise ValueError("Use a fresh dual catalog output directory")
    data = zh._load(zh._rows(root / zh.FILE))
    questions = list(data.questions.values())
    if any(text.strip() != text for text in questions):
        raise ValueError("Leading/trailing whitespace would change a query during search")
    with redirect_stdout(sys.stderr):
        seal, rankings, matrices = fusion._rank(root, challenger, data, encoding=False)
    raw = rankings["fusion"]
    if seal["model"]["encoder"] != e5.NAME or seal["method"]["dimension"] != e5.DIMENSION:
        raise ValueError("Unexpected E5 replay identity")
    ids, blobs = list(data.images), list(data.images.values())
    rows = single._inputs(blobs)
    private, manifest = out / "private.json", out / "manifest.json"
    if not scoring:
        out.mkdir(parents=True, exist_ok=False)
        with TemporaryDirectory(dir=out) as tmp:
            rgb, coverage = _catalog(Path(tmp), blobs, rows, matrices, questions)
        single._validate(rgb, len(questions), len(ids))
        zh._write(private, {"rgb": rgb})
        zh._write(manifest, _manifest(challenger, seal, rows, rgb, matrices, coverage))
        return None

    orders = json.loads(private.read_bytes())
    if not isinstance(orders, dict) or set(orders) != {"rgb"}:
        raise ValueError("Unexpected dual catalog rankings")
    rgb = orders["rgb"]
    single._validate(rgb, len(questions), len(ids))
    saved = json.loads(manifest.read_bytes())
    expected = _expected(len(blobs), len(questions))
    if saved != _manifest(challenger, seal, rows, rgb, matrices, expected):
        raise ValueError("Source, protocol, input, coverage or rankings changed")
    if list(data.questions) != list(data.targets):
        raise ValueError("Misaligned questions and targets")
    metrics = {
        name: zh._evaluate(ids, result, data.targets, verify=True)
        for name, result in (("raw", raw), ("rgb", rgb))
    }
    return {
        **saved,
        "pytrec_eval_terrier": version("pytrec-eval-terrier"),
        "metrics": metrics,
        "rgb_vs_raw_different_top_ten": sum(a != b for a, b in zip(rgb, raw, strict=True)),
        "rgb_minus_raw": single._paired(ids, data.targets, rgb, raw),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("rank", "score"))
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--challenger", type=Path, default=Path("work/e5/measured"))
    parser.add_argument("--out", type=Path, required=True, help="Private dual ranking directory")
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
