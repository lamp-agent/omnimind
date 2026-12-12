import os

import av
import httpx
import pytest
from PIL import Image

from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal


def _film(path, colors):
    with av.open(str(path), "w", format="avi") as mux:
        video = mux.add_stream("mpeg4", rate=8)
        video.codec_context.width = 192
        video.codec_context.height = 144
        video.codec_context.pix_fmt = "yuv420p"
        for i, color in enumerate(colors):
            picture = Image.new("RGB", (192, 144), color)
            for j in range(24):
                frame = av.VideoFrame.from_image(picture)
                frame.pts = 24 * i + j
                for packet in video.encode(frame):
                    mux.mux(packet)
        for packet in video.encode(None):
            mux.mux(packet)


owner = Principal("local", frozenset({"*"}), True)


def _library(tmp_path):
    kb = KnowledgeBase(tmp_path / "library")
    for name, colors in [("a", ("red", "blue")), ("b", ("blue", "red"))]:
        path = tmp_path / (name + ".avi")
        _film(path, colors)
        kb.ingest(owner, path, "movies")
    return kb


def _check_both_orders(kb):
    for first, then, target in [("red", "blue", "a.avi"), ("blue", "red", "b.avi")]:
        matches = kb.sequence(owner, first, then, max_gap=0.2)
        assert matches and matches[0]["first"]["source"] == target
        assert len(matches) == 1
        pair = matches[0]
        assert pair["first"]["document_id"] == pair["then"]["document_id"]
        assert pair["first"]["end"] <= pair["then"]["start"] + 1e-6
        assert abs(pair["then"]["start"] - 3) < 0.5


@pytest.mark.asyncio
async def test_sequence_scope_and_order(tmp_path, monkeypatch):
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE", raising=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    kb = _library(tmp_path)
    _check_both_orders(kb)
    assert not kb.sequence(Principal("other", frozenset({"*"})), "red", "blue")
    assert not kb.sequence(Principal("local", frozenset({"private"})), "red", "blue")
    with pytest.raises(PermissionError):
        kb.sequence(Principal("local", frozenset({"private"})), "red", "blue", collection="movies")
    with pytest.raises(ValueError):
        kb.sequence(owner, " Red ", "red")
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 43))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as api:
        body = {"first": "red", "then": "blue", "max_gap": 0.5}
        pairs = (await api.post("/api/search/sequence", json=body)).raise_for_status().json()
        assert pairs[0]["first"]["source"] == "a.avi"
        body["max_gap"] = -1
        assert (await api.post("/api/search/sequence", json=body)).status_code == 422


@pytest.mark.skipif(
    not os.getenv("OMNIMIND_GEMMA_TEST_PATH"), reason="Requires the pinned Gemma snapshot"
)
def test_native_sequence(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", os.environ["OMNIMIND_GEMMA_TEST_PATH"])
    monkeypatch.setenv("OMNIMIND_ENCODER", "gemma")
    monkeypatch.setenv("OMNIMIND_GEMMA_DEVICE", "cpu")
    _check_both_orders(_library(tmp_path))
