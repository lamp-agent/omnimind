"""Optional, CPU-only multimodal round trip with offline weights and real ASGI routes."""

import os
from pathlib import Path

import httpx
import pytest

from benchmarks.synthetic import _pdf, _video
from omnimind.server import create_app

_INPUTS = (
    "OMNIMIND_GEMMA_TEST_PATH",
    "OMNIMIND_TEST_OCR_IMAGE",
    "OMNIMIND_TEST_OCR_EXPECT",
    "OMNIMIND_TEST_ASR_AUDIO",
    "OMNIMIND_TEST_ASR_MODEL",
    "OMNIMIND_TEST_ASR_EXPECT",
)


@pytest.mark.skipif(
    not all(os.getenv(k) for k in _INPUTS), reason="See docs/local.md for offline inputs"
)
@pytest.mark.asyncio
async def test_neural_workspace(tmp_path, monkeypatch):
    model, picture, printed, recording, whisper, spoken = (os.environ[key] for key in _INPUTS)
    language = os.getenv("OMNIMIND_TEST_ASR_LANGUAGE", "")
    sound_path = os.getenv("OMNIMIND_CLAP_TEST_PATH")
    translate_path = os.getenv("OMNIMIND_TEST_TRANSLATION_PATH")
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    for key, value in {
        "HF_HUB_OFFLINE": "1",
        "OMNIMIND_HOME": str(tmp_path / "library"),
        "OMNIMIND_ENCODER": "gemma+signal",
        "OMNIMIND_GEMMA_DEVICE": "cpu",
        "OMNIMIND_GEMMA_PATH": model,
        "OMNIMIND_OCR": "1",
        "OMNIMIND_ASR_MODEL": whisper,
        "OMNIMIND_ASR_LANGUAGE": language,
    }.items():
        monkeypatch.setenv(key, value)
    if sound_path:
        monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "hybrid")
        monkeypatch.setenv("OMNIMIND_CLAP_PATH", sound_path)
        if translate_path:
            monkeypatch.setenv("OMNIMIND_TRANSLATION_PATH", translate_path)
    video = tmp_path / "film.avi"
    _video(video, 0)
    pdf = tmp_path / "report.pdf"
    _pdf(pdf, ["Orchid group uses beacon J447"])
    text = tmp_path / "venue.txt"
    text.write_text("潮汐声音展在二层北厅开放。", encoding="utf-8")
    files = [
        (text, "text", "潮汐声音展"),
        (Path(picture), "image", printed),
        (Path(recording), "audio", spoken),
        (video, "video", "red circle"),
        (pdf, "pdf", "J447"),
    ]
    transport = httpx.ASGITransport(app=create_app(), client=("127.0.0.1", 4242))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        for i, (file, _, _) in enumerate(files):
            upload = {"file": (f"example-{i}{file.suffix}", file.read_bytes())}
            (
                await api.post("documents", data={"collection": "sample"}, files=upload)
            ).raise_for_status()
        assert (await api.get("status")).json()["documents"] == len(files)
        for _, kind, query in files:
            body = {"query": query, "modalities": [kind]}
            hits = (await api.post("search", json=body)).raise_for_status().json()
            hit = hits[0]
            assert hit["modality"] == kind
            resolved = (await api.get("evidence/" + hit["id"])).raise_for_status().json()
            assert resolved["document_id"] == hit["document_id"]
            if kind == "video":
                assert hit["end"] > hit["start"] >= 0
            else:
                assert any(query.casefold() in row["text"].casefold() for row in hits)
        if sound_path:
            stats = (await api.get("status")).raise_for_status().json()["sound_index"]
            assert stats["mode"] == "hybrid" and stats["pending"] == 0
            assert stats["audible"] >= 1 and stats["translation"] == bool(translate_path)
            for query in ["speech", "有人在说话"] if translate_path else ["speech"]:
                body = {"query": query, "modalities": ["audio"]}
                hits = (await api.post("search", json=body)).raise_for_status().json()
                assert hits and "audio" in hits[0]["scores"]
        reply = (
            (await api.post("answer", json={"query": "潮汐声音展在哪里？"}))
            .raise_for_status()
            .json()
        )
        assert reply["grounded"] and reply["citations"] and "二层北厅" in reply["answer"]
