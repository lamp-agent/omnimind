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

from omnimind import __version__, core, embeddings, gemma, media, retrieval, storage, types
from omnimind._media import common, documents
from omnimind.types import Principal

from . import gallery, xm3600_ingest
from . import xm3600_zh as zh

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
    "seed": gallery.RULE["seed"],
    "draws": gallery.RULE["bootstrap_draws"],
    "unit": "photograph",
}


class _Recorded:
    """Verify each model input. Do not make query IDs or labels available to the search."""

    def __init__(self, rows, images, questions, queries, *, originals=None):
        self.originals = originals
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
                or item.frames
                or item.audio is not None
                or item.encoder_image is not None
                or item.meta.get("is_query")
            ):
                raise ValueError("Catalog and recorded image bytes differ")
            if self.originals is None:
                if hashlib.sha256(item.image).hexdigest() != self.rows[i]["jpeg_sha256"]:
                    raise ValueError("Catalog and recorded JPEG differ")
            else:
                # Gemma decodes both containers through this exact function.
                a, b = gemma._rgb(item.image), gemma._rgb(self.originals[i])
                if a.size != b.size or a.tobytes() != b.tobytes():
                    raise ValueError("Catalog and original RGB pixels differ")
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


def _catalog(root, blobs, rows, images, questions, queries, *, limit, rgb=False):
    source = _Recorded(rows, images, questions, queries, originals=blobs if rgb else None)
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
        with kb.connection() as db:
            count = 0
            for doc_id, preview in db.execute(
                "SELECT c.doc, p.jpeg FROM chunks c JOIN previews p ON p.seq=c.seq"
            ):
                if hashlib.sha256(preview).hexdigest() != rows[names[doc_id]]["jpeg_sha256"]:
                    raise ValueError("Stored JPEG differs from the preview used for the baseline")
                count += 1
            if count != len(rows):
                raise ValueError("Incomplete preview coverage")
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


def _identity(root, rgb):
    method = dict(RULE)
    if rgb:
        method.update(primary="rgb", reference="hybrid", model_input_check="size and RGB bytes")
    return {
        "protocol": zh.PROTOCOL,
        "method": method,
        "omnimind": __version__,
        "seals": {k: zh._sha(root / k) for k in ("ingested/seal.json", "seal.json")},
        "source_hashes": {
            Path(file).name: zh._sha(Path(file))
            for file in (
                __file__,
                gallery.__file__,
                zh.__file__,
                xm3600_ingest.__file__,
                common.__file__,
                documents.__file__,
                gemma.__file__,
                media.__file__,
                types.__file__,
                core.__file__,
                embeddings.__file__,
                retrieval.__file__,
                storage.__file__,
            )
        },
    }


def run(root, out, scoring, *, rgb=False):
    if not scoring and out.exists():
        raise ValueError("Use an empty output location")
    meta = _identity(root, rgb)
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
    images, rows = xm3600_ingest.load_images(root)
    processed_model = json.loads((root / "ingested/seal.json").read_bytes())["model"]
    hashes = processed_model["source_sha256"]
    if (
        hashes["baseline"] != model["benchmark_sha256"]
        or hashes["gemma"] != model["gemma_sha256"]
        or hashes["driver"] != meta["source_hashes"]["xm3600_ingest.py"]
        or any(
            processed_model[k] != model[k]
            for k in ("pillow", "torch", "torchvision", "transformers", "device", "gpu")
        )
    ):
        raise ValueError("Encoder, driver or dependency changed between vector runs")
    meta["vector_versions"] = {"raw": model["omnimind"], "jpeg": processed_model["omnimind"]}
    zh._check_vectors(images, len(ids))
    queries = zh._blocks(root, model, "query", list(data.questions.values()))
    jpeg, jpeg_seal = zh._rank(ids, images, queries)

    def manifest(orders):
        return {
            **meta,
            "jpeg_rank": jpeg_seal,
            **{f"{key}_sha256": zh._digest(value) for key, value in orders.items()},
        }

    if not scoring:
        out.mkdir(exist_ok=False)
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
        env.update(
            OMNIMIND_ANN="exact",
            OMNIMIND_AUDIO_MODE="off",
            OMNIMIND_OCR="0",
            OMNIMIND_CACHE_MB="64",
        )
        orders = {}
        for name in ["rgb", "hybrid"] if rgb else ["hybrid"]:
            lossless = name == "rgb"
            env["OMNIMIND_IMAGE_INPUT"] = "rgb" if lossless else "jpeg"
            print("Model input", env["OMNIMIND_IMAGE_INPUT"], file=sys.stderr, flush=True)
            inputs = zh._blocks(root, model, "image", [None] * len(ids)) if lossless else images
            with TemporaryDirectory(dir=out) as tmp, patch.dict(os.environ, env, clear=True):
                orders[name] = _catalog(
                    Path(tmp),
                    list(data.images.values()),
                    rows,
                    inputs,
                    list(data.questions.values()),
                    queries,
                    limit=RULE["limit"],
                    rgb=lossless,
                )
        zh._write(out / "private.json", orders)
        zh._write(out / "manifest.json", manifest(orders))
        return
    orders = json.loads((out / "private.json").read_bytes())
    saved = json.loads((out / "manifest.json").read_bytes())
    if not isinstance(orders, dict) or set(orders) != ({"hybrid", "rgb"} if rgb else {"hybrid"}):
        raise ValueError("Unexpected results format. Rerun rank in a new output directory.")
    if saved != manifest(orders):
        raise ValueError("Source hashes, protocol or predictions changed")
    raw, check = zh._run(root, data, model)
    if check != seal["ranking"]:
        raise ValueError("Original rankings changed")
    hybrid = orders["hybrid"]
    metrics = {
        k: zh._evaluate(ids, v, data.targets, verify=True)
        for k, v in {"raw": raw, "jpeg": jpeg, **orders}.items()
    }
    result = {
        **saved,
        "metrics": metrics,
        "jpeg_vs_hybrid_different_top_ten": sum(a != b for a, b in zip(jpeg, hybrid, strict=True)),
        "raw_vs_hybrid_different_top_ten": sum(a != b for a, b in zip(raw, hybrid, strict=True)),
        "hybrid_minus_raw": gallery._interval(ids, data.targets, hybrid, raw),
    }
    if rgb:
        result["rgb_vs_raw_different_top_ten"] = sum(
            a != b for a, b in zip(orders["rgb"], raw, strict=True)
        )
        result["rgb_minus_hybrid"] = gallery._interval(ids, data.targets, orders["rgb"], hybrid)
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("step", choices=("rank", "score"))
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare-rgb", action="store_true", help="Replay both image inputs")
    args = parser.parse_args()
    run(args.root, args.out, args.step == "score", rgb=args.compare_rgb)


if __name__ == "__main__":
    main()
