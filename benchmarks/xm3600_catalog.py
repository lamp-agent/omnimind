"""Replay real photo ingestion and Chinese retrieval using input-verified vectors."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from omnimind import __version__, core, embeddings, retrieval, storage
from omnimind.types import Principal

from . import xm3600_zh as zh
from .gallery import _interval

READER = Principal("test", frozenset({"photos"}))
EDITOR = Principal("test", frozenset({"photos"}), True)
RULE = {
    "gallery": "all single-image originals, one file per source, neutral titles",
    "mode": "hybrid",
    "limit": 10,
    "ann": "exact",
    "encoder": zh.ENCODER,
    "ocr": False,
    "primary": "hybrid",
    "reference": "raw",
    "metric": "ndcg_at_10",
    "seed": 20261213,
    "draws": 5000,
    "unit": "photograph",
}


class _Recorded:
    """Verify each model input. Do not make query IDs or labels available to the search."""

    def __init__(self, rows, images, questions, queries):
        if len(rows) != len(images) or len(questions) != len(queries):
            raise ValueError("Missing vectors")
        self.rows, self.images = rows, images
        self.questions, self.queries = questions, queries
        self.i = self.q = 0

    def encode(self, items):
        if len(items) != 1:
            raise ValueError("Each call must describe one photo or one text query")
        item = items[0]
        if item.image:
            i = self.i
            if (
                self.q
                or i >= len(self.rows)
                or item.text
                or item.modality != "image"
                or hashlib.sha256(item.image).hexdigest() != self.rows[i]["jpeg_sha256"]
            ):
                raise ValueError("Catalog and recorded image bytes differ")
            self.i += 1
            return self.images[i : i + 1]
        q = self.q
        if (
            self.i != len(self.rows)
            or q >= len(self.questions)
            or not item.meta.get("is_query")
            or item.text != self.questions[q].strip()
            or item.frames
            or item.audio is not None
        ):
            raise ValueError("Unexpected query or query order")
        self.q += 1
        return self.queries[q : q + 1]


class _Replay(embeddings.Encoder):
    """Keep the public encoder's postprocessing, replacing only neural inference."""

    def __init__(self, recorded):
        self.name = zh.ENCODER
        self._backend = recorded
        self.similarities = None


def _catalog(root, blobs, rows, images, questions, queries, *, limit):
    source = _Recorded(rows, images, questions, queries)
    names = {}
    path = root / "photo.jpg"
    with closing(core.KnowledgeBase(root / "index", encoder=_Replay(source))) as kb:
        for i, (blob, row) in enumerate(zip(blobs, rows, strict=True)):
            if hashlib.sha256(blob).hexdigest() != row["raw_sha256"]:
                raise ValueError("Unexpected original")
            path.write_bytes(blob)
            doc = kb.ingest(EDITOR, path, "photos", source=f"item-{i}", title="—")
            if doc["segments"] != 1 or doc["modality"] != "image" or doc["id"] in names:
                raise ValueError("Expected a distinct, single-image document")
            names[doc["id"]] = i
            if (i + 1) % 300 == 0:
                print("Ingested", i + 1, file=sys.stderr, flush=True)
        output = []
        for i, question in enumerate(questions, 1):
            hits = kb.search(
                READER,
                question,
                collection="photos",
                modalities=["image"],
                mode=RULE["mode"],
                limit=limit,
            )
            order = [names[h["document_id"]] for h in hits]
            if (
                len(order) != limit
                or len(set(order)) != limit
                or any(
                    h["collection"] != "photos" or h["text"] or not h["is_current"] for h in hits
                )
            ):
                raise ValueError("Incomplete, duplicate or enriched catalog results")
            output.append(order)
            if i % 500 == 0:
                print("Retrieved", i, file=sys.stderr, flush=True)
    if source.i != len(images) or source.q != len(queries):
        raise ValueError("Missing catalog model calls")
    return output


def _identity(root):
    return {
        "protocol": zh.PROTOCOL,
        "method": RULE,
        "omnimind": __version__,
        "seals": {k: zh._sha(root / k) for k in ("ingested/seal.json", "seal.json")},
        "source_hashes": {
            Path(file).name: zh._sha(Path(file))
            for file in (
                __file__,
                core.__file__,
                embeddings.__file__,
                retrieval.__file__,
                storage.__file__,
            )
        },
    }


def run(root, out, scoring):
    from .xm3600_ingest import load_images

    if not scoring and out.exists():
        raise ValueError("Use an empty output location")
    meta = _identity(root)
    data = zh._load(zh._rows(root / zh.FILE))
    ids = list(data.images)
    seal = json.loads((root / "seal.json").read_bytes())
    model = seal["model"]
    if (
        seal["protocol"] != zh.PROTOCOL
        or model["encoder"] != zh.ENCODER
        or model["batch_size"] != 4
        or any(model[k] != v for k, v in zh._sources().items())
    ):
        raise ValueError("Original vector manifest mismatch")
    images, rows = load_images(root)
    zh._check_vectors(images, len(ids))
    queries = zh._blocks(root, model, "query", list(data.questions.values()))
    jpeg, jpeg_seal = zh._rank(ids, images, queries)
    if not scoring:
        out.mkdir(exist_ok=False)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
        env.update(
            OMNIMIND_ANN="exact",
            OMNIMIND_AUDIO_MODE="off",
            OMNIMIND_OCR="0",
            OMNIMIND_CACHE_MB="64",
        )
        with TemporaryDirectory(dir=out) as tmp, patch.dict(os.environ, env, clear=True):
            hybrid = _catalog(
                Path(tmp),
                list(data.images.values()),
                rows,
                images,
                list(data.questions.values()),
                queries,
                limit=RULE["limit"],
            )
        zh._write(out / "private.json", hybrid)
        zh._write(
            out / "manifest.json",
            {**meta, "jpeg_rank": jpeg_seal, "hybrid_sha256": zh._digest(hybrid)},
        )
        return
    hybrid = json.loads((out / "private.json").read_bytes())
    manifest = json.loads((out / "manifest.json").read_bytes())
    if manifest != {**meta, "jpeg_rank": jpeg_seal, "hybrid_sha256": zh._digest(hybrid)}:
        raise ValueError("Source hashes, protocol or predictions changed")
    raw, check = zh._run(root, data, model)
    if check != seal["ranking"]:
        raise ValueError("Original rankings changed")
    metrics = {
        k: zh._evaluate(ids, v, data.targets, verify=True)
        for k, v in (("raw", raw), ("jpeg", jpeg), ("hybrid", hybrid))
    }
    result = {
        **manifest,
        "metrics": metrics,
        "jpeg_vs_hybrid_different_top_ten": sum(a != b for a, b in zip(jpeg, hybrid, strict=True)),
        "raw_vs_hybrid_different_top_ten": sum(a != b for a, b in zip(raw, hybrid, strict=True)),
        "hybrid_minus_raw": _interval(ids, data.targets, hybrid, raw),
    }
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("rank", "score"))
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    run(args.root, args.out, args.step == "score")


if __name__ == "__main__":
    main()
