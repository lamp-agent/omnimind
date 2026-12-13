"""Exercise the photo replay without a model, network, or real photographs."""

import hashlib
import json
import os
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from benchmarks import xm3600_catalog as catalog
from benchmarks import xm3600_ingest as ingestion
from benchmarks import xm3600_zh as zh
from omnimind.types import Segment


def _photo(i, fmt="JPEG"):
    out = BytesIO()
    Image.new("RGB", (60 + i, 55), (i * 22, 15, 67)).save(out, format=fmt, quality=98)
    return str(i), out.getvalue()


@pytest.fixture
def samples(monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    items = [_photo(i) for i in range(3)]
    ids = [("corpus-" + k, hashlib.sha256(b).hexdigest()) for k, b in items]
    monkeypatch.setitem(zh.PROTOCOL, "images", 3)
    monkeypatch.setitem(zh.PROTOCOL, "images_sha256", zh._digest(ids))
    return items


def test_real_catalog_checks_the_exact_input_and_order(tmp_path, samples):
    processed, rows = ingestion._extract(samples, tmp_path)
    assert len(processed) == 3
    assert all(
        hashlib.sha256(b).hexdigest() == r["jpeg_sha256"]
        for b, r in zip(processed, rows, strict=True)
    )
    queries = ["  绿色的草  ", " 蓝色天幕 "]
    images = np.zeros((3, 768), np.float32)
    images[:, :3] = np.eye(3, dtype=np.float32)
    vectors = np.array([[0.9, 0.1, 0.3], [0.1, 0.5, 0.8]], dtype=np.float32)
    results = catalog._catalog(
        tmp_path, [b for _, b in samples], rows, images, queries, vectors @ images, limit=3
    )
    assert results == [[0, 2, 1], [2, 1, 0]]
    assert not (tmp_path / "photo.jpg").is_symlink()


def test_rgb_replay_compares_decoded_input_and_checks_stored_jpeg(tmp_path, samples, monkeypatch):
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    _, rows = ingestion._extract(samples, tmp_path)
    blobs = [blob for _, blob in samples]
    images = np.eye(3, 768, dtype=np.float32)
    questions = ["one", "two"]
    vectors = np.array([[0.9, 0.1, 0.3], [0.1, 0.5, 0.8]], dtype=np.float32) @ images
    assert catalog._catalog(
        tmp_path, blobs, rows, images, questions, vectors, limit=3, rgb=True
    ) == [[0, 2, 1], [2, 1, 0]]
    recorded = catalog._Recorded(rows, images, questions, vectors, originals=blobs)
    with pytest.raises(ValueError, match="pixels differ"):
        recorded.encode([Segment(modality="image", image=blobs[1])])
    altered = [dict(rows[0], jpeg_sha256="incorrect"), *rows[1:]]
    fresh = tmp_path / "reject"
    fresh.mkdir()
    with pytest.raises(ValueError, match="Stored JPEG"):
        catalog._catalog(fresh, blobs, altered, images, questions, vectors, limit=3, rgb=True)


def test_extraction_rejects_duplicate_nonjpeg_and_reordered_inputs(tmp_path, samples):
    for bad in (
        samples[::-1],
        samples[:2],
        samples[:2] + samples[:1],
        [_photo(0, "PNG"), *samples[1:]],
    ):
        with pytest.raises(ValueError):
            ingestion._extract(bad, tmp_path)
    with pytest.raises(ValueError):
        ingestion._validate([{"raw_sha256": str(i), "jpeg_sha256": "same"} for i in range(3)])


def test_replay_rejects_unexpected_modality_and_query_order():
    row = {"jpeg_sha256": hashlib.sha256(b"pixels").hexdigest()}
    vector = np.ones((1, 768), np.float32)
    recorded = catalog._Recorded([row], vector, ["hello"], vector)
    item = Segment(modality="image", image=b"pixels")
    query = Segment(text="hello", meta={"is_query": True})
    for invalid in (
        [],
        [query],
        [Segment(modality="image", image=b"other")],
        [Segment(modality="image", image=b"pixels", text="leak")],
    ):
        with pytest.raises(ValueError):
            recorded.encode(invalid)
    recorded.encode([item])
    for invalid in (
        [item],
        [Segment(text="hello")],
        [Segment(text="other", meta={"is_query": True})],
    ):
        with pytest.raises(ValueError):
            recorded.encode(invalid)
    recorded.encode([query])
    with pytest.raises(ValueError):
        recorded.encode([query])


def test_manifest_binds_jpegs_and_vector_bytes(tmp_path, samples):
    folder = tmp_path / "ingested"
    folder.mkdir()
    batch, rows = ingestion._extract(samples, tmp_path)
    model = {"encoder": zh.ENCODER, "batch_size": 4}
    key = {"model": model, "protocol": ingestion.PROTOCOL, "inputs_sha256": zh._digest(rows)}

    class Fake:
        def encode(self, items):
            return np.eye(len(items), 768, dtype=np.float32)

    vectors = zh._blocks(folder, key, "image", batch, Fake())
    digest = hashlib.sha256(vectors.tobytes()).hexdigest()
    zh._write(folder / "inputs.json", rows)
    zh._write(folder / "seal.json", {**key, "images": len(rows), "vectors_sha256": digest})
    restored, inputs = ingestion.load_images(tmp_path)
    np.testing.assert_array_equal(restored, vectors)
    assert rows == inputs
    zh._write(folder / "inputs.json", rows[::-1])
    with pytest.raises(ValueError):
        ingestion.load_images(tmp_path)
    zh._write(folder / "inputs.json", rows)
    data = json.loads((folder / "seal.json").read_bytes())
    zh._write(folder / "seal.json", {**data, "vectors_sha256": "not-matched"})
    with pytest.raises(ValueError):
        ingestion.load_images(tmp_path)
