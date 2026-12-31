"""Run the bundled gallery through the normal workspace and installed command."""

import json
import os
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from typer.testing import CliRunner

from omnimind import _tour, support_demo
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app


@pytest.fixture
def local(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    with closing(KnowledgeBase(tmp_path / "gallery")) as kb:
        yield kb


def test_offline_command_preserves_existing_settings(tmp_path, monkeypatch):
    old = tmp_path / "unrelated"
    old.mkdir()
    (old / "notes.txt").write_text("keep", encoding="utf8")
    monkeypatch.setattr(support_demo.tempfile, "tempdir", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    for name in ("HOME", "ACCESS_FILE", "LAMP_CONFIG", "ASR_MODEL", "GEMMA_PATH"):
        monkeypatch.setenv(f"OMNIMIND_{name}", str(old))
    monkeypatch.setenv("OMNIMIND_ENCODER", "missing")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "unknown")
    result = CliRunner().invoke(app, ["tour", "--check"])
    assert result.exit_code == 0, result.exception
    assert json.loads(result.stdout) == {
        "collection": "tide",
        "modalities": ["text", "pdf", "image", "audio", "video"],
        "attachments": 3,
        "page": 2,
        "subtitle_seconds": [4.25, 7.75],
        "languages": ["zh", "en"],
        "ok": True,
    }
    assert os.environ["OMNIMIND_ENCODER"] == "missing"
    assert [old] == list(tmp_path.iterdir())
    assert [old / "notes.txt"] == list(old.iterdir())
    assert (old / "notes.txt").read_text() == "keep"


@pytest.mark.asyncio
async def test_tour_uses_a_separate_read_only_workspace(local):
    def client(tour=False):
        transport = httpx.ASGITransport(app=create_app(local, tour=tour))
        return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1")

    with pytest.raises(ValueError, match="temporary catalog"):
        create_app(tour=True)
    _tour.seed(local)
    async with client(True) as viewer:
        status = (await viewer.get("/api/status")).raise_for_status().json()
        assert status["tour"] and not status["write"] and status["documents"] == 5
        assert status["encoder"] == "local-v2"
        request = {"query": "声音展览", "limit": 1, "attachment_limit": 3}
        found = (
            (await viewer.post("/api/search/attachments", json=request)).raise_for_status().json()
        )
        (guide,) = found["hits"]
        assert guide["source"] == "tide.txt"
        assets = Path(_tour.__file__).parent / "assets"
        linked = found["attachments"]
        assert [h["source"] for h in linked] == ["poster.png", "chime.wav", "tide.webm"]
        for item in linked:
            assert item["scores"]["binding"]["text_id"] == guide["id"]
            assert item["scores"]["anchor_text"] in guide["text"]
            content = f"/api/documents/{item['document_id']}/content"
            original = await viewer.get(content, headers={"Range": "bytes=32-95"})
            assert original.status_code == 206
            assert original.content == (assets / item["source"]).read_bytes()[32:96]
            assert original.headers["content-type"].startswith(item["modality"] + "/")
        query = {"phrase": "Teal ripples", "channel": "subtitle"}
        (cue,) = (
            (await viewer.post("/api/search/quotes", json=query)).raise_for_status().json()["hits"]
        )
        assert cue["document_id"] == linked[2]["document_id"]
        assert (cue["start"], cue["end"]) == (4.25, 7.75)
        assert (await viewer.post("/api/documents")).status_code == 403
        assert (await viewer.delete(f"/api/documents/{guide['document_id']}")).status_code == 403
        assert (await viewer.get("/api/status")).json()["documents"] == 5
    async with client() as service:
        regular = (await service.get("/api/status")).raise_for_status().json()
        assert regular["write"] and "tour" not in regular


@pytest.mark.parametrize("port", ["0", "-1", "65536", "all"])
def test_invalid_port_is_rejected_before_starting_the_tour(port):
    assert CliRunner().invoke(app, ["tour", "--port", port]).exit_code == 2
