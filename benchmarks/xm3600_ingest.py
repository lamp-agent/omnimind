"""Build the XM3600 zh gallery from OmniMind's JPEG segments for catalog replay."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import tempfile
from importlib.metadata import version
from pathlib import Path

import numpy as np
from PIL import Image

from benchmarks import xm3600_zh as zh
from omnimind import __version__, gemma, media
from omnimind._media import common, documents

PROTOCOL = "xm3600-zh-media-extract-jpeg-v1"


def _photos(path):
    if path.stat().st_size != zh.SIZE or zh._sha(path) != zh.SHA256:
        raise ValueError("Unexpected XM3600 zh shard size or checksum")
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as archive:
        for batch in archive.iter_batches(
            batch_size=32, columns=["image_id", "image.bytes"], use_threads=False
        ):
            for row in batch.to_pylist():
                yield row["image_id"], row["image"]["bytes"]


def _validate(rows):
    if len(rows) != zh.PROTOCOL["images"]:
        raise ValueError("Unexpected photo count")
    for key in ("raw_sha256", "jpeg_sha256"):
        if len({row[key] for row in rows}) != len(rows):
            raise ValueError("Duplicate image before or after extraction")


def _extract(photos, folder):
    """Use the same one-file iterator as catalog ingestion, without enrichment."""
    rows, inputs, identities, pixels = [], [], [], set()
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        path = Path(tmp) / "photo.jpg"
        for key, raw in photos:
            path.write_bytes(raw)
            segments = list(media.extract(path))
            if len(segments) != 1:
                raise ValueError("Expected one segment per photo")
            item = segments[0]
            if (
                item.modality != "image"
                or item.meta.get("format") != "JPEG"
                or item.text
                or not item.image
            ):
                raise ValueError("Unexpected extracted image content")
            with Image.open(io.BytesIO(item.image)) as im:
                if im.format != "JPEG" or im.mode != "RGB":
                    raise ValueError("Expected an RGB JPEG preview")
                rgb = hashlib.sha256(str(im.size).encode() + im.tobytes()).digest()
            if rgb in pixels:
                raise ValueError("Repeated preview pixels")
            pixels.add(rgb)
            original = hashlib.sha256(raw).hexdigest()
            jpeg = hashlib.sha256(item.image).hexdigest()
            identities.append(("corpus-" + key, original))
            rows.append({"raw_sha256": original, "jpeg_sha256": jpeg})
            inputs.append(item.image)
    _validate(rows)
    if zh._digest(identities) != zh.PROTOCOL["images_sha256"]:
        raise ValueError("Wrong photo membership or order")
    return inputs, rows


def _model():
    import torch

    device = os.environ.get("OMNIMIND_GEMMA_DEVICE", "cpu")
    return {
        "encoder": zh.ENCODER,
        "batch_size": 4,
        "device": device,
        "gpu": torch.cuda.get_device_name(device) if device.startswith("cuda") else None,
        "python": platform.python_version(),
        "omnimind": __version__,
        "numpy": np.__version__,
        **{k: version(k) for k in ("pillow", "pyarrow", "torch", "torchvision", "transformers")},
        "source_sha256": {
            name: zh._sha(Path(source))
            for name, source in (
                ("driver", __file__),
                ("baseline", zh.__file__),
                ("gemma", gemma.__file__),
                ("media", media.__file__),
                ("documents", documents.__file__),
                ("common", common.__file__),
            )
        },
    }


def encode(root: Path):
    out = root / "ingested"
    out.mkdir(exist_ok=True)
    inputs, rows = _extract(_photos(root / zh.FILE), out)
    os.environ.update(
        OMNIMIND_GEMMA_BATCH_SIZE="4",
        OMNIMIND_GEMMA_DTYPE="bfloat16",
        HF_HUB_OFFLINE="1",
    )
    encoder = gemma.GemmaEncoder()
    if encoder.name != zh.ENCODER:
        raise ValueError("Wrong local EmbeddingGemma 2 snapshot")
    key = {"protocol": PROTOCOL, "inputs_sha256": zh._digest(rows), "model": _model()}
    path = out / "inputs.json"
    if path.exists() and json.loads(path.read_text(encoding="utf-8")) != rows:
        raise ValueError("Extracted previews changed. Use a fresh run directory.")
    zh._write(path, rows)
    vectors = zh._blocks(out, key, "image", inputs, encoder)
    digest = hashlib.sha256(vectors.tobytes()).hexdigest()
    zh._write(out / "seal.json", {**key, "images": len(rows), "vectors_sha256": digest})


def load_images(root: Path) -> tuple[np.ndarray, list[dict[str, str]]]:
    """Verify the sealed gallery and return vectors and corresponding private input digests."""
    folder = Path(root) / "ingested"
    seal = json.loads((folder / "seal.json").read_text(encoding="utf-8"))
    rows = json.loads((folder / "inputs.json").read_text(encoding="utf-8"))
    _validate(rows)
    if (
        seal["protocol"] != PROTOCOL
        or seal["model"]["encoder"] != zh.ENCODER
        or seal["model"]["batch_size"] != 4
        or seal["inputs_sha256"] != zh._digest(rows)
        or seal["images"] != len(rows)
    ):
        raise ValueError("Wrong extraction protocol, model or image manifest")
    key = {name: seal[name] for name in ("protocol", "inputs_sha256", "model")}
    vectors = zh._blocks(folder, key, "image", [None] * len(rows))
    if hashlib.sha256(vectors.tobytes()).hexdigest() != seal["vectors_sha256"]:
        raise ValueError("Preview vector checksum mismatch")
    return vectors, rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/xm3600-zh"))
    encode(parser.parse_args().root)


if __name__ == "__main__":
    main()
