"""Optional RGB photo input stays separate from previews and enrichment."""

import hashlib
import json
import os
from dataclasses import replace
from io import BytesIO

import httpx
import numpy as np
import pytest
from PIL import Image
from PIL.PngImagePlugin import PngInfo

from omnimind.core import KnowledgeBase
from omnimind.media import Limits, MediaError, extract
from omnimind.types import Principal

WHO = Principal("museum", frozenset({"hall"}), True)
GEMMA = "gemma2:768:v1:fixture"
JOINT = "joint-v1:" + GEMMA + ":local-v2"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for key in ("IMAGE_INPUT", "ENRICH_QUERIES", "ANN", "RERANK_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")


@pytest.fixture
def photo(tmp_path):
    path = tmp_path / "autumn.png"
    image = Image.new("RGBA", (3, 2))
    image.putdata(
        [
            (255, 0, 0, 255),
            (17, 40, 220, 0),
            (0, 0, 0, 128),
            (0, 255, 0, 255),
            (0, 0, 255, 255),
            (216, 7, 43, 255),
        ]
    )
    exif = Image.Exif()
    exif[274] = 6
    exif[315] = "private-artist"
    tags = PngInfo()
    tags.add_text("Comment", "private-note")
    image.save(path, exif=exif, pnginfo=tags)
    return path


def test_rgb_pixels_are_oriented_composited_and_clean(photo):
    (normal,) = extract(photo)
    (rgb,) = extract(photo, rgb_images=True)
    assert normal.encoder_image is None
    assert normal.image == rgb.image
    with Image.open(BytesIO(rgb.image)) as preview:
        assert preview.format == "JPEG" and preview.size == (2, 3)
    assert isinstance(rgb.encoder_image, bytes)
    with Image.open(BytesIO(rgb.encoder_image)) as image:
        assert image.mode == "RGB" and image.size == (2, 3)
        assert not image.getexif() and "Comment" not in image.info
        assert np.asarray(image).tolist() == [
            [[0, 255, 0], [255, 0, 0]],
            [[0, 0, 255], [255, 255, 255]],
            [[216, 7, 43], [127, 127, 127]],
        ]


def test_source_jpeg_is_decoded_without_another_lossy_round_trip(tmp_path):
    path = tmp_path / "grid.jpg"
    pixels = np.random.default_rng(42).integers(0, 256, size=(23, 29, 3), dtype=np.uint8)
    Image.fromarray(pixels).save(path, quality=97)
    (seg,) = extract(path, rgb_images=True)
    with (
        Image.open(path) as original,
        Image.open(BytesIO(seg.encoder_image)) as rgb,
        Image.open(BytesIO(seg.image)) as preview,
    ):
        assert rgb.mode == "RGB"
        assert rgb.tobytes() == original.convert("RGB").tobytes()
        assert rgb.tobytes() != preview.tobytes()


def test_downsampling_keeps_preview_and_input_limits(tmp_path):
    path = tmp_path / "wide.png"
    image = Image.new("P", (1600, 20))
    image.putpalette([70, 0, 120, 255, 0, 0])
    image.save(path, transparency=0)
    (normal,) = extract(path)
    (rgb,) = extract(path, rgb_images=True)
    assert normal.image == rgb.image
    with Image.open(BytesIO(rgb.encoder_image)) as out:
        assert out.mode == "RGB" and out.size == (1280, 16)
        assert out.getpixel((0, 0)) == (255, 255, 255)
    with pytest.raises(MediaError):
        list(extract(path, limits=Limits(pixels=100), rgb_images=True))


class Encoder:
    def __init__(self, name):
        self.name = name
        self.seen = []

    def encode(self, segments):
        matrix = np.zeros((len(segments), 768), dtype="<f4")
        for i, s in enumerate(segments):
            assert s.encoder_image is None
            self.seen.append(replace(s, meta=s.meta.copy()))
            matrix[i, 0] = 1
        return matrix


class Enricher:
    name = "fixture"

    def __init__(self):
        self.seen = []

    def enrich(self, segments):
        result = []
        for s in segments:
            assert s.encoder_image is None
            if s.image:
                with Image.open(BytesIO(s.image)) as im:
                    assert im.format == "JPEG"
                self.seen.append(s.image)
                s = replace(s, text="Autumn exhibit", meta={**s.meta, "caption": "Autumn exhibit"})
            result.append(s)
        return result


def library(root, name=GEMMA):
    return KnowledgeBase(root, encoder=Encoder(name), enricher=Enricher())


@pytest.mark.parametrize("name", [GEMMA, JOINT])
@pytest.mark.parametrize("enrich", [False, True])
def test_encoder_alone_gets_rgb_for_ingest_and_file_query(
    tmp_path, photo, monkeypatch, name, enrich
):
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    monkeypatch.setenv("OMNIMIND_ENRICH_QUERIES", str(int(enrich)))
    kb = library(tmp_path / "library", name)
    (raw,) = extract(photo, rgb_images=True)
    doc = kb.ingest(WHO, photo, "hall")
    (hit,) = kb.search(WHO, media=photo)
    indexed, query = kb.encoder.seen
    assert indexed.image == query.image == raw.encoder_image
    assert indexed.text == hit["text"] == "Autumn exhibit"
    assert query.text == ("Autumn exhibit" if enrich else "")
    assert query.meta["is_query"] is True
    assert kb.enricher.seen == [raw.image] * (1 + enrich)
    assert kb.preview(WHO, hit["id"]) == raw.image
    assert kb.content(WHO, doc["id"]).read_bytes() == photo.read_bytes()
    assert "encoder_image" not in hit and "encoder_image" not in hit["meta"]


def test_multi_page_query_preserves_page_alignment_across_batches(tmp_path, monkeypatch):
    path = tmp_path / "album.tiff"
    pages = [Image.new("RGB", (10 + i, 8), (i * 24, 40, 120)) for i in range(10)]
    pages[0].save(path, save_all=True, append_images=pages[1:])
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    monkeypatch.setenv("OMNIMIND_ENRICH_QUERIES", "1")
    kb = library(tmp_path / "library")
    raw = list(extract(path, rgb_images=True))
    assert len(raw) == len(pages)
    for seg, original in zip(raw, pages, strict=True):
        with Image.open(BytesIO(seg.encoder_image)) as image:
            assert image.size == original.size and image.tobytes() == original.tobytes()
    kb.ingest(WHO, path, "hall")
    kb.search(WHO, media=path)
    assert [s.image for s in kb.encoder.seen] == [r.encoder_image for r in raw] * 2
    assert kb.enricher.seen == [r.image for r in raw] * 2


def test_switches_version_photos_only_and_keep_old_citations(tmp_path, photo, monkeypatch):
    from docx import Document
    from reportlab.pdfgen.canvas import Canvas

    root = tmp_path / "library"
    pdf = tmp_path / "page.pdf"
    canvas = Canvas(str(pdf))
    canvas.drawString(40, 700, "Autumn exhibit")
    canvas.save()
    office = tmp_path / "album.docx"
    doc = Document()
    doc.add_paragraph("Autumn exhibit")
    doc.add_picture(str(photo))
    doc.save(office)
    embedded = list(extract(office, rgb_images=True))
    assert any(s.modality == "image" for s in embedded)
    assert all(s.encoder_image is None for s in embedded)
    assert all(s.encoder_image is None for s in extract(pdf, rgb_images=True))

    kb = library(root)
    first = kb.ingest(WHO, photo, "hall")
    (old,) = kb.segments(WHO, first["id"])
    (regular,) = extract(photo)
    kb.search(WHO, media=photo)
    assert [s.image for s in kb.encoder.seen] == [regular.image, regular.image]
    others = [kb.ingest(WHO, p, "hall")["id"] for p in (pdf, office)]
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "jpeg")
    explicit = library(root)
    assert explicit.ingest(WHO, photo, "hall")["id"] == first["id"]
    assert not explicit.encoder.seen

    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    rgb = library(root)
    assert [rgb.ingest(WHO, p, "hall")["id"] for p in (pdf, office)] == others
    assert not rgb.encoder.seen
    second = rgb.ingest(WHO, photo, "hall")
    assert second["id"] != first["id"] and second["version"] == 2
    assert rgb.ingest(WHO, photo, "hall")["id"] == second["id"]
    assert len(rgb.encoder.seen) == 1
    assert not rgb.evidence(WHO, old["id"])["is_current"]
    assert rgb.preview(WHO, old["id"]) == regular.image
    assert rgb.content(WHO, first["id"]).read_bytes() == photo.read_bytes()
    hits = rgb.search(WHO, media=photo, as_of=first["created_at"])
    assert [h["id"] for h in hits] == [old["id"]]

    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "jpeg")
    again = library(root)
    third = again.ingest(WHO, photo, "hall")
    assert third["version"] == 3
    assert [d["id"] for d in again.versions(WHO, third["id"])] == [
        third["id"],
        second["id"],
        first["id"],
    ]


@pytest.mark.parametrize(
    ("mode", "name"),
    [
        ("raw", GEMMA),
        ("rgb", "local-v2"),
        ("rgb", "wemm:fixture"),
        ("rgb", "gemma2:768:v2:fixture"),
        ("rgb", "other:" + GEMMA),
    ],
)
def test_unsupported_input_or_encoder_fails_at_startup(tmp_path, monkeypatch, mode, name):
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", mode)
    with pytest.raises(ValueError):
        library(tmp_path / "library", name)


@pytest.mark.asyncio
async def test_photo_counts_only_include_current_visible_files(tmp_path, photo, monkeypatch):
    from omnimind.server import create_app

    root = tmp_path / "catalog"
    kb = library(root)
    kb.ingest(WHO, photo, "hall", source="first")
    kb.ingest(WHO, photo, "hall", source="second")
    assert kb.photo_status(WHO) == {"mode": "jpeg", "jpeg": 2, "rgb": 0}
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    active = library(root)
    active.ingest(WHO, photo, "hall", source="first")
    active.ingest(Principal("museum", frozenset({"*"}), True), photo, "other")
    active.ingest(Principal("other", frozenset({"*"}), True), photo, "hall")
    text = tmp_path / "notes.txt"
    text.write_text("Autumn", encoding="utf-8")
    active.ingest(WHO, text, "hall")
    grant = dict(
        tenant="museum",
        subject="desk",
        collections=["hall"],
        write=False,
        sha256=hashlib.sha256(b"reader").hexdigest(),
    )
    access = tmp_path / "grants.json"
    access.write_text(json.dumps({"tokens": [grant]}), encoding="utf-8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    transport = httpx.ASGITransport(app=create_app(active), client=("127.0.0.1", 42))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert (await client.get("/api/status")).status_code == 401
        client.headers["authorization"] = "Bearer reader"
        status = (await client.get("/api/status")).raise_for_status().json()
        assert status["photo_input"] == {"mode": "rgb", "jpeg": 1, "rgb": 1}
        assert status["documents"] == 3
        access.write_text('{"tokens":[]}', encoding="utf-8")
        assert (await client.get("/api/status")).status_code == 401


@pytest.mark.skipif(not os.getenv("OMNIMIND_GEMMA_TEST_PATH"), reason="Needs local Gemma weights")
@pytest.mark.asyncio
async def test_rgb_workspace_with_local_model(tmp_path, monkeypatch):
    """Run real model inference for both file and Chinese text queries over HTTP."""
    from omnimind.server import create_app

    weights = os.environ["OMNIMIND_GEMMA_TEST_PATH"]
    device = os.getenv("OMNIMIND_GEMMA_DEVICE", "cpu")
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    for key, value in {
        "HF_HUB_OFFLINE": "1",
        "OMNIMIND_ENCODER": "gemma+signal",
        "OMNIMIND_GEMMA_PATH": weights,
        "OMNIMIND_GEMMA_DEVICE": device,
        "OMNIMIND_IMAGE_INPUT": "rgb",
        "OMNIMIND_HOME": str(tmp_path / "index"),
    }.items():
        monkeypatch.setenv(key, value)
    transport = httpx.ASGITransport(app=create_app(), client=("127.0.0.1", 41))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        files = []
        for i, color in enumerate(("red", "blue")):
            data = BytesIO()
            Image.new("RGB", (128, 128), color).save(data, "JPEG", quality=96)
            content = {"file": (f"sample-{i}.jpg", data.getvalue())}
            files.append(content)
            (
                await api.post("documents", data={"collection": "test"}, files=content)
            ).raise_for_status()
        status = (await api.get("status")).raise_for_status().json()
        assert status["photo_input"] == {"mode": "rgb", "rgb": 2, "jpeg": 0}
        for i, query in enumerate(("纯红色的正方形", "纯蓝色的正方形")):
            by_text = (await api.post("search", json={"query": query})).raise_for_status().json()
            by_image = (await api.post("search/media", files=files[i])).raise_for_status().json()
            assert by_text[0]["title"] == f"sample-{i}.jpg"
            assert by_image[0]["id"] == by_text[0]["id"]
