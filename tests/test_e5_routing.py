"""Route synthetic E5 vectors through the normal catalog without loading weights."""

from contextlib import closing
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from PIL import Image

from omnimind import ann, e5, media
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.retrieval import _score_block
from omnimind.types import Principal, Segment

WHO = Principal("local", frozenset({"gallery"}), True)
VECTORS = {"north": (2, 0), "east": (0, 2), "south": (-2, 0), "diagonal": (-3, 4)}


class _Stub:
    name = e5.NAME

    def __init__(self):
        self.seen = []

    def encode(self, items):
        self.seen.extend(items)
        matrix = np.zeros((len(items), e5.DIMENSION), dtype=np.float32)
        for i, item in enumerate(items):
            matrix[i, :2] = VECTORS.get(item.text, (1, 0))
        return matrix


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    for key in (
        "ASR_MODEL",
        "OCR",
        "VLM_MODEL",
        "VLM_URL",
        "RERANK_MODEL",
        "TRANSLATION_PATH",
        "ENRICH_QUERIES",
        "ACCESS_FILE",
        "LAMP_CONFIG",
        "TENANT",
        "MAX_UPLOAD_MB",
    ):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "jpeg")
    monkeypatch.setenv("OMNIMIND_CACHE_MB", "1")
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_ENCODER", "e5")
    monkeypatch.setattr(e5, "E5Encoder", _Stub)


def _seed(kb, tmp_path):
    path = tmp_path / "sample.txt"
    for label in VECTORS:
        path.write_text(label, encoding="utf-8")
        kb.ingest(WHO, path, "gallery", source=label)


@pytest.mark.parametrize("name", ["e5+signal", "e5+gemma+signal", "gemma+e5"])
def test_reject_unknown_combinations(monkeypatch, name):
    monkeypatch.setenv("OMNIMIND_ENCODER", name)
    with pytest.raises(ValueError, match="OMNIMIND_ENCODER"):
        Encoder()


def test_explicit_profile_cannot_fall_back(monkeypatch):
    def missing():
        raise ValueError("Missing test snapshot")

    monkeypatch.setattr(e5, "E5Encoder", missing)
    with pytest.raises(ValueError, match="Missing test snapshot"):
        Encoder()


def test_rgb_ingest_media_query_and_index_identity(tmp_path, monkeypatch):
    path = tmp_path / "photo.png"
    Image.new("RGB", (11, 7), (25, 11, 97)).save(path)
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    root = tmp_path / "catalog"
    with closing(KnowledgeBase(root)) as kb:
        assert kb.encoder.name == "e5-omni:3584:v1:bfloat16:e7679b8ddcc20bf351811bed"
        kb.ingest(WHO, path, "gallery")
        (hit,) = kb.search(WHO, media=path, mode="dense")
        indexed, query = kb.encoder._backend.seen
        (expected,) = media.extract(path, rgb_images=True)
        assert expected.encoder_image and indexed.image == query.image == expected.encoder_image
        assert query.meta["is_query"] is True
        assert kb.preview(WHO, hit["id"]) == expected.image
        assert kb.photo_status(WHO) == {"mode": "rgb", "jpeg": 0, "rgb": 1}
    with closing(KnowledgeBase(root, encoder=_Stub())) as reopened:
        assert reopened.search(WHO, "probe", mode="dense")[0]["score"] == 1.0
    unknown = _Stub()
    unknown.name += "-other"
    with pytest.raises(ValueError, match="IMAGE_INPUT"):
        KnowledgeBase(tmp_path / "unsupported", encoder=unknown)
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "jpeg")
    with pytest.raises(ValueError, match="Encoder mismatch"):
        KnowledgeBase(root, encoder=unknown)


def test_signed_dense_only_with_cached_and_ann_candidates(tmp_path, monkeypatch):
    with closing(KnowledgeBase(tmp_path / "catalog")) as kb:
        _seed(kb, tmp_path)
        for mode in ("dense", "hybrid", "dense"):
            hits = kb.search(WHO, "probe", mode=mode)
            expected = [1, 0, -0.6, -1] if mode == "dense" else [1]
            assert [h["score"] for h in hits] == pytest.approx(expected)
            assert [h["scores"]["dense"] for h in hits] == pytest.approx(expected)
        assert kb.search(WHO, "probe", mode="lexical") == []
        assert kb.encoder._backend.seen[-1].meta["is_query"] is True
        assert kb._retriever._size > 0
        hits = kb.search(WHO, evidence_id=hits[0]["id"], mode="dense", group_by="document")
        assert [h["source"] for h in hits] == ["east", "diagonal", "south"]
        kb.sound = SimpleNamespace(mode="hybrid", score=lambda *a, **kw: ({}, {}))
        assert len(kb.search(WHO, "probe", mode="dense")) == 1
        monkeypatch.setenv("OMNIMIND_ANN", "usearch")
        monkeypatch.setattr(ann, "candidates", lambda *a: [3, 4])
        reranked = kb.search(WHO, "probe", modalities=["text"], mode="dense")
        assert [h["score"] for h in reranked] == pytest.approx([-0.6, -1])


def test_existing_encoder_and_nonfinite_scores(tmp_path):
    other = _Stub()
    other.name = "gemma2:768:v1:fixture"
    with closing(KnowledgeBase(tmp_path / "catalog", encoder=other)) as kb:
        _seed(kb, tmp_path)
        assert [h["source"] for h in kb.search(WHO, "probe", mode="dense")] == ["north"]
    with pytest.raises(RuntimeError, match="Nonfinite"):
        _score_block(([1], np.array([[np.nan]])), np.ones((1, 1)), 1, signed=True)


def test_nonpositive_scores_never_form_moments(tmp_path, monkeypatch):
    def windows(_path):
        for i, name in enumerate(("east", "south")):
            yield Segment(modality="video", text=name, start=i, end=i + 1)

    path = tmp_path / "video.mp4"
    path.write_bytes(b"test windows")
    monkeypatch.setattr(media, "extract", windows)
    with closing(KnowledgeBase(tmp_path / "catalog")) as kb:
        kb.ingest(WHO, path, "gallery")
        assert [h["score"] for h in kb.search(WHO, "probe", mode="dense")] == [0, -1]
        assert kb.moments(WHO, "probe") == []
        assert kb.moments(WHO, "probe", min_query_score=0.2) == []


@pytest.mark.asyncio
async def test_http_search_preserves_signed_scores(tmp_path):
    from omnimind.server import create_app

    with closing(KnowledgeBase(tmp_path / "catalog")) as kb:
        _seed(kb, tmp_path)
        transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 42))
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
            result = await client.post("/api/search", json={"query": "probe", "mode": "dense"})
            assert result.status_code == 200
            assert [h["score"] for h in result.json()] == pytest.approx([1, 0, -0.6, -1])
