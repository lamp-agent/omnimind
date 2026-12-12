"""Exercise the client-side MCP protocol against a fresh server process."""

import base64
import hashlib
import io
import json
import socket
import sys
import threading
import time
import wave
from pathlib import Path

import av
import numpy as np
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image

from omnimind.config import Access
from omnimind.mcp_remote import Remote, _endpoint
from omnimind.mcp_server import _citation, _current_grant, configured_principal, create_server
from omnimind.types import Principal


@pytest.mark.parametrize(
    ("tenant", "collections"),
    [("", "manuals"), ("team", ""), ("team", "*"), ("team", "manuals,*"), ("team", ",")],
)
def test_explicit_grant_required(monkeypatch, tenant, collections):
    monkeypatch.setenv("OMNIMIND_MCP_TENANT", tenant)
    monkeypatch.setenv("OMNIMIND_MCP_COLLECTIONS", collections)
    with pytest.raises(ValueError, match="OMNIMIND_MCP_TENANT"):
        configured_principal()


def test_reject_writable_principal():
    with pytest.raises(ValueError):
        create_server(None, Principal("team", frozenset({"manuals"}), True))


def _grant_file(path, *, tenant="team"):
    record = {
        "sha256": hashlib.sha256(b"test-only").hexdigest(),
        "tenant": tenant,
        "subject": "client",
        "collections": ["manuals", "training"],
        "write": True,
    }
    path.write_text(json.dumps({"tokens": [record]}), encoding="utf-8")


def test_current_grant_checks_scope(monkeypatch, tmp_path):
    path = tmp_path / "access.json"
    _grant_file(path)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(path))
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "test-only")
    access = Access()
    scope = Principal("team", frozenset({"manuals", "private"}))
    grant = _current_grant(scope, access)
    assert grant == Principal("team", frozenset({"manuals"}), write=False, subject="client")
    _grant_file(path, tenant="different")
    with pytest.raises(PermissionError):
        _current_grant(scope, access)
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE")
    with pytest.raises(PermissionError):
        _current_grant(scope, Access())


def test_bounded_citations():
    hit = {
        "id": "abc",
        "title": "A guide",
        "text": "甲" * 4000 + "乙",
        "meta": {"full_path": "private"},
        "source": "private",
    }
    page = _citation(hit, 4000)
    assert page["next_offset"] == 4000
    assert len(page["text"]) == 4000 and "private" not in json.dumps(page)
    page = _citation(hit, 4000, page["next_offset"])
    assert page["text"] == "乙" and page["next_offset"] is None


def _movie(path):
    with av.open(str(path), mode="w") as stream:
        video = stream.add_stream("mpeg4", rate=4)
        codec = video.codec_context
        codec.width, codec.height, codec.pix_fmt = 96, 64, "yuv420p"
        sound = stream.add_stream("aac", rate=16000)
        sound.codec_context.layout = "mono"
        for n in range(8):
            frame = av.VideoFrame.from_image(Image.new("RGB", (96, 64), (228, 40, 40)))
            frame.pts = n
            stream.mux(video.encode(frame))
        stream.mux(video.encode())
        values = 0.5 * np.sin(2 * np.pi * 440 * np.arange(32000) / 16000)
        audio = av.AudioFrame.from_ndarray(
            values[None, :].astype("f4"), format="fltp", layout="mono"
        )
        audio.sample_rate = 16000
        audio.pts = 0
        stream.mux(sound.encode(audio))
        stream.mux(sound.encode())


def _fixture_corpus(home: Path, tmp_path: Path):
    from omnimind.core import KnowledgeBase

    db = KnowledgeBase(home)
    owner = Principal("team", frozenset({"manuals", "private"}), True)
    other = Principal("elsewhere", frozenset({"manuals"}), True)
    product = tmp_path / "lantern.txt"
    product.write_text("North lantern. 北站的灯笼是红色。", encoding="utf-8")
    public = db.ingest(owner, product, "manuals", tags=["lamp-a"])
    product.write_text("North lantern. Private revision.", encoding="utf-8")
    db.ingest(owner, product, "private", tags=["lamp-a"])
    db.ingest(other, product, "manuals", tags=["lamp-a"])
    restricted = db.search(owner, "lantern", collection="private")[0]["id"]
    foreign = db.search(other, "lantern", collection="manuals")[0]["id"]

    image = tmp_path / "red.png"
    Image.new("RGB", (900, 300), (228, 40, 40)).save(image)
    photo = db.ingest(owner, image, "manuals", tags=["lamp-a"])

    tone = tmp_path / "chime.wav"
    with wave.open(str(tone), "wb") as fp:
        fp.setparams((1, 2, 16000, 0, "NONE", ""))
        values = np.sin(2 * np.pi * 440 * np.arange(16000 * 7) / 16000)
        fp.writeframes((values * 16000).astype("<i2").tobytes())
    db.ingest(owner, tone, "manuals")
    movie = tmp_path / "film.mp4"
    _movie(movie)
    db.ingest(owner, movie, "manuals")
    return public, restricted, foreign, image, photo


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://example.com",
        "http://127.0.0.1.tld",
        "https://a.example/path",
        "https://a.example?q=1",
        "https://user@a.example",
        "file:///index",
    ],
)
def test_remote_rejects_untrusted_origins(value):
    with pytest.raises(ValueError):
        _endpoint(value)


def test_remote_requires_token(monkeypatch):
    monkeypatch.delenv("OMNIMIND_MCP_TOKEN", raising=False)
    with pytest.raises(ValueError, match="read-only"):
        Remote("https://kb.example")
    assert _endpoint("https://kb.example:8443/") == "https://kb.example:8443/api/mcp/tools"
    assert _endpoint("http://[::1]:9300") == "http://[::1]:9300/api/mcp/tools"


@pytest.fixture
def live_service(tmp_path, monkeypatch):
    """Only remote tests start an actual loopback listener."""
    import uvicorn

    from omnimind.core import KnowledgeBase
    from omnimind.server import create_app

    servers = []

    def launch(home, grant_path):
        monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(grant_path))
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        app = create_app(KnowledgeBase(home))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        runner = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        servers.append((server, runner, listener))
        runner.start()
        deadline = time.monotonic() + 20
        while not server.started:
            if not runner.is_alive() or time.monotonic() >= deadline:
                pytest.fail("Loopback OmniMind server did not start")
            time.sleep(0.01)
        return origin

    yield launch

    for server, runner, listener in servers:
        server.should_exit = True
        runner.join(timeout=20)
        listener.close()
        assert not runner.is_alive()


@pytest.mark.parametrize("remote", [False, True], ids=["embedded", "http"])
@pytest.mark.asyncio
async def test_mcp_stdio_round_trip(tmp_path, monkeypatch, live_service, remote):
    home = tmp_path / "index"
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    public, forbidden, foreign, image, photo = _fixture_corpus(home, tmp_path)
    path = tmp_path / "access.json"
    _grant_file(path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omnimind.mcp_server"],
        cwd=tmp_path,
        env={
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "OMNIMIND_HOME": str(home),
            "OMNIMIND_ENCODER": "local",
            "OMNIMIND_MCP_TENANT": "team",
            "OMNIMIND_MCP_COLLECTIONS": "manuals,private",
            "OMNIMIND_ACCESS_FILE": str(path),
            "OMNIMIND_MCP_TOKEN": "test-only",
        },
    )
    if remote:
        config = json.loads(path.read_bytes())
        config["tokens"][0]["write"] = False
        path.write_text(json.dumps(config), encoding="utf-8")
        params.env.update(
            {
                "OMNIMIND_MCP_URL": live_service(home, path),
                "OMNIMIND_MCP_COLLECTIONS": "training,manuals",
                # The bridge must not initialize a second data store or encoder.
                "OMNIMIND_HOME": str(tmp_path / "unused"),
                "OMNIMIND_ENCODER": "deliberately-missing",
            }
        )
        del params.env["OMNIMIND_ACCESS_FILE"]
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        info = await client.initialize()
        assert "untrusted" in info.instructions
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {
            "kb_collections",
            "kb_search",
            "kb_search_media",
            "kb_evidence",
            "kb_preview",
            "kb_related",
        }
        assert all(tool.annotations.readOnlyHint for tool in tools)
        assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)

        async def request(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.isError, result.content
            assert json.loads(result.content[0].text) == result.structuredContent
            return result

        collections = (await request("kb_collections")).structuredContent["collections"]
        assert len(collections) == 1
        assert collections[0]["name"] == "manuals" and collections[0]["documents"] == 4
        result = await request("kb_search", query="North lantern", modalities=["text"])
        hits = result.structuredContent["hits"]
        assert {row["document_id"] for row in hits} == {public["id"]}
        citation = await request("kb_evidence", evidence_id=hits[0]["id"])
        assert "北站" in citation.structuredContent["text"]
        linked = await request("kb_related", evidence_id=hits[0]["id"])
        neighbors = linked.structuredContent["hits"]
        assert [row["document_id"] for row in neighbors] == [photo["id"]]
        assert "lamp-a" in neighbors[0]["links"]

        data = base64.b64encode(image.read_bytes()).decode("ascii")
        result = await request(
            "kb_search_media", mime_type="image/png", data_base64=data, modalities=["image"]
        )
        top = result.structuredContent["hits"][0]
        assert top["document_id"] == photo["id"]
        again = await request("kb_search_media", evidence_id=top["id"], modalities=["video"])
        video_hit = again.structuredContent["hits"][0]
        assert video_hit["modality"] == "video" and video_hit["id"] != top["id"]
        raw_video = base64.b64encode((tmp_path / "film.mp4").read_bytes()).decode("ascii")
        by_clip = await request(
            "kb_search_media", mime_type="video/mp4", data_base64=raw_video, modalities=["video"]
        )
        assert by_clip.structuredContent["hits"][0]["id"] == video_hit["id"]
        by_frame = await request(
            "kb_search_media", evidence_id=video_hit["id"], kind="image", modalities=["image"]
        )
        assert by_frame.structuredContent["hits"][0]["id"] == top["id"]
        shot = await request("kb_preview", evidence_id=video_hit["id"])
        assert shot.content[1].type == "image"
        assert 0 <= shot.structuredContent["frame_time"] < video_hit["end"]
        audio_track = await request("kb_preview", evidence_id=video_hit["id"], kind="audio")
        assert audio_track.content[1].type == "audio"
        assert 1.9 <= audio_track.structuredContent["preview_end"] <= 2.1
        preview = await request("kb_preview", evidence_id=top["id"])
        frame = preview.content[1]
        assert frame.type == "image" and frame.mimeType == "image/jpeg"
        with Image.open(io.BytesIO(base64.b64decode(frame.data))) as img:
            assert max(img.size) <= 768

        audio = base64.b64encode((tmp_path / "chime.wav").read_bytes()).decode("ascii")
        result = await request(
            "kb_search_media", mime_type="audio/wav", data_base64=audio, modalities=["audio"]
        )
        hit = result.structuredContent["hits"][0]
        preview = await request("kb_preview", evidence_id=hit["id"])
        clip = preview.content[1]
        assert clip.type == "audio" and clip.mimeType == "audio/wav"
        with wave.open(io.BytesIO(base64.b64decode(clip.data))) as wav:
            assert wav.getframerate() == 16000
            assert 0 < wav.getnframes() <= 5 * 16000

        for name, payload in (
            ("kb_search", {"query": "lantern", "collection": "private"}),
            ("kb_search", {"query": "lantern", "tenant": "elsewhere"}),
            ("kb_search", {"query": "lantern", "limit": 11}),
            ("kb_evidence", {"evidence_id": forbidden}),
            ("kb_preview", {"evidence_id": foreign}),
            ("kb_related", {"evidence_id": forbidden}),
            ("kb_search_media", {"evidence_id": forbidden}),
            ("kb_search_media", {"mime_type": "image/png", "data_base64": audio}),
            ("kb_search_media", {"path": str(image)}),
        ):
            error = await client.call_tool(name, payload)
            assert error.isError
            message = error.content[0].text
            assert "Private revision." not in message
            assert str(tmp_path) not in message and audio[:80] not in message
        assert collections == (await request("kb_collections")).structuredContent["collections"]
        if remote:
            assert not (tmp_path / "unused").exists()
            for change in (
                {"tenant": "elsewhere"},
                {"collections": ["manuals"]},
                {"collections": ["manuals", "training", "private"]},
                {"collections": ["*"]},
                {"write": True},
            ):
                grant = {**config["tokens"][0], **change}
                path.write_text(json.dumps({"tokens": [grant]}), encoding="utf-8")
                denied = await client.call_tool("kb_collections", {})
                assert denied.isError
        path.write_text('{"tokens":[]}', encoding="utf-8")
        denied = await client.call_tool("kb_evidence", {"evidence_id": hits[0]["id"]})
        assert denied.isError
        assert "北站" not in denied.content[0].text
