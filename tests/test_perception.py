"""Real catalog, generated media and an inspectable loopback Chat Completions peer."""

from __future__ import annotations

import base64
import io
import json
import os
import threading
import wave
from fractions import Fraction
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import av
import numpy as np
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.perception import perceive
from omnimind.types import Principal

WHO = Principal("demo", frozenset({"events"}), True)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)


@pytest.fixture
def kb(tmp_path):
    return KnowledgeBase(tmp_path / "db")


@pytest.fixture
def peer(monkeypatch):
    state = SimpleNamespace(
        requests=[],
        status=200,
        content={"claims": [{"text": "A blue panel.", "refs": ["m1"]}]},
    )

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            state.requests.append((self.path, self.headers["Authorization"], json.loads(body)))
            self.send_response(state.status)
            self.end_headers()
            content = state.content if isinstance(state.content, str) else json.dumps(state.content)
            self.wfile.write(json.dumps({"choices": [{"message": {"content": content}}]}).encode())

    with HTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        worker.start()
        monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "sight-and-sound")
        monkeypatch.setenv("OMNIMIND_PERCEPTION_API_KEY", "loopback-fixture")
        monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image,audio")
        monkeypatch.setenv(
            "OMNIMIND_PERCEPTION_URL", f"http://127.0.0.1:{server.server_port}/v1/chat/completions"
        )
        try:
            yield state
        finally:
            server.shutdown()
            worker.join(timeout=2)


def _parts(peer):
    [(path, key, payload)] = peer.requests
    assert path == "/v1/chat/completions" and key == "Bearer loopback-fixture"
    assert payload["model"] == "sight-and-sound"
    content = payload["messages"][1]["content"]
    assert json.loads(content[0]["text"])["question"]
    return [
        (json.loads(p["text"]), attachment)
        for p, attachment in zip(content[1::2], content[2::2], strict=True)
    ]


def _jpeg(attachment):
    assert attachment["type"] == "image_url"
    prefix, data = attachment["image_url"]["url"].split(",", 1)
    assert prefix == "data:image/jpeg;base64"
    return Image.open(io.BytesIO(base64.b64decode(data, validate=True)))


def _pcm(attachment):
    assert attachment["type"] == "input_audio"
    part = attachment["input_audio"]
    assert part["format"] == "wav"
    with wave.open(io.BytesIO(base64.b64decode(part["data"], validate=True))) as reader:
        assert (reader.getframerate(), reader.getsampwidth(), reader.getnchannels()) == (
            16000,
            2,
            1,
        )
        return np.frombuffer(reader.readframes(reader.getnframes()), dtype="<i2")


def _image(kb, tmp_path, color="blue", principal=WHO, collection="events"):
    path = tmp_path / "sensitive-filename.png"
    exif = Image.Exif()
    exif[270] = "private caption"
    Image.new("RGB", (900, 450), color).save(path, exif=exif)
    doc = kb.ingest(principal, path, collection)
    return kb.segments(principal, doc["id"])[0]["id"]


def test_unconfigured_provider_never_searches(monkeypatch):
    # A remote encoder could have its own network boundary. Decline even before retrieval.
    def unexpected(*args, **kwargs):
        pytest.fail("Unconfigured perception must not search or make a request")

    with pytest.raises(RuntimeError):
        perceive(SimpleNamespace(search=unexpected), WHO, "Inspect")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "https://example.com/chat/completions")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "example")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
    with pytest.raises(RuntimeError):
        perceive(SimpleNamespace(search=unexpected), WHO, "Inspect")


@pytest.mark.parametrize(
    ("key", "value"),
    [
        ("SECONDS", "15"),
        ("IMAGE_EDGE", "2048"),
        ("FRAMES", "0"),
        ("MAX_MIB", "20"),
        ("INPUTS", "video"),
        ("INPUTS", ""),
        ("URL", "http://example.org/chat/completions"),
    ],
)
def test_fail_closed_configuration(kb, peer, monkeypatch, key, value):
    monkeypatch.setenv("OMNIMIND_PERCEPTION_" + key, value)
    with pytest.raises(RuntimeError):
        perceive(kb, WHO, "Inspect")
    assert not peer.requests


def test_image_probe_retrieves_scoped_image_and_omits_original_metadata(
    kb, tmp_path, peer, monkeypatch
):
    image_id = _image(kb, tmp_path)
    probe = tmp_path / "test.png"
    Image.new("RGB", (120, 80), "green").save(probe)
    monkeypatch.setenv("OMNIMIND_PERCEPTION_IMAGE_EDGE", "256")
    result = perceive(kb, WHO, "Color?", collection="events", media=probe, limit=1)
    assert result["answer"] == "A blue panel. [1]" and result["grounded"]
    assert result["citations"][0]["id"] == image_id
    [(label, attachment)] = _parts(peer)
    assert label["kind"] == "image"
    with _jpeg(attachment) as img:
        assert img.size == (256, 128) and img.getpixel((50, 50))[2] > 245 and not img.getexif()
    serialized = str(peer.requests)
    assert all(x not in serialized for x in [image_id, "sensitive-filename", "private caption"])
    assert "reviewed" not in kb.evidence(WHO, image_id)["meta"]


def test_authorized_original_revision_and_pinned_page(kb, tmp_path, peer):
    path = tmp_path / "sheet.pdf"
    canvas = Canvas(str(path), pagesize=(140, 80))
    for color in [(1, 0, 0), (0, 0, 1)]:
        canvas.setFillColorRGB(*color)
        canvas.rect(0, 0, 140, 80, fill=1, stroke=0)
        canvas.showPage()
    canvas.save()
    first = kb.ingest(WHO, path, "events")
    target = kb.segments(WHO, first["id"])[1]["id"]
    canvas = Canvas(str(path), pagesize=(140, 80))
    canvas.drawString(10, 20, "New revision")
    canvas.save()
    kb.ingest(WHO, path, "events")
    result = perceive(kb, WHO, "Inspect this page", evidence_id=target)
    [citation] = result["citations"]
    assert citation["version"] == 1 and citation["page"] == 2
    [(label, attachment)] = _parts(peer)
    assert label["page"] == 2 and label["kind"] == "pdf"
    with _jpeg(attachment) as page:
        assert page.getpixel((10, 10))[2] > 245 and page.getpixel((10, 10))[0] < 5


def test_cross_tenant_and_collection_selection_never_sends_content(kb, tmp_path, peer):
    image_id = _image(kb, tmp_path)
    outsider = Principal("different", frozenset({"*"}))
    restricted = Principal("demo", frozenset({"other"}))
    broad = Principal("demo", frozenset({"*"}))
    for user in (outsider, restricted):
        with pytest.raises(KeyError):
            perceive(kb, user, "Inspect", evidence_id=image_id)
        assert not perceive(kb, user, "Inspect")["grounded"]
    with pytest.raises(KeyError):
        perceive(kb, broad, "Inspect", collection="other", evidence_id=image_id)
    with pytest.raises(PermissionError):
        perceive(kb, restricted, "Inspect", collection="events")
    assert not peer.requests


@pytest.mark.parametrize(
    "args", [{"limit": 7}, {"limit": 0}, {"media": "test", "evidence_id": "x"}, {"evidence_id": ""}]
)
def test_invalid_selection(kb, peer, args):
    with pytest.raises(ValueError):
        perceive(kb, WHO, "Inspect", **args)
    assert not peer.requests


def _tone(hz, duration):
    return (np.sin(np.arange(16000 * duration) * np.pi * 2 * hz / 16000) * 25000).astype("<i2")


def _movie(path):
    with av.open(str(path), "w") as container:
        visual = container.add_stream("mpeg4", rate=8)
        visual.codec_context.width = 112
        visual.codec_context.height = 80
        visual.codec_context.pix_fmt = "yuv420p"
        sound = container.add_stream("pcm_s16le", rate=16000)
        sound.codec_context.layout = "mono"
        for second in range(5):
            tone = 220 if second < 2 else 660
            scene = Image.new("RGB", (112, 80), "red" if second < 2 else "blue")
            for i in range(8):
                frame = av.VideoFrame.from_image(scene)
                frame.pts = 8 * second + i
                container.mux(visual.encode(frame))
            frame = av.AudioFrame.from_ndarray(_tone(tone, 1)[None, :], format="s16", layout="mono")
            frame.sample_rate = 16000
            frame.time_base = Fraction(1, 16000)
            frame.pts = second * 16000
            container.mux(sound.encode(frame))
        container.mux(visual.encode())
        container.mux(sound.encode())


def test_synced_video_review_only_reads_the_selected_segment(kb, tmp_path, peer, monkeypatch):
    path = tmp_path / "film.mkv"
    _movie(path)
    doc = kb.ingest(WHO, path, "events")
    _, second = kb.segments(WHO, doc["id"])
    monkeypatch.setenv("OMNIMIND_PERCEPTION_SECONDS", "1")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_FRAMES", "2")
    peer.content = {"claims": [{"text": "蓝色画面伴有音调。", "refs": ["m2", "m3", "m1"]}]}
    result = perceive(kb, WHO, "这一段有什么？", evidence_id=second["id"])
    assert result["answer"] == "蓝色画面伴有音调。 [1]"
    [cited] = result["citations"]
    assert cited["id"] == second["id"] and len(cited["meta"]["reviewed"]) == 3
    first, later, sound = _parts(peer)
    for label, attachment in (first, later):
        assert label["kind"] == "frame" and 2 <= label["time"] < 3
        with _jpeg(attachment) as img:
            assert img.getpixel((30, 20))[2] > 240
    assert first[0]["time"] < later[0]["time"]
    label, attachment = sound
    assert label["kind"] == "audio" and label["start"] == 2 and label["end"] == 3
    pcm = _pcm(attachment)
    assert pcm.size == 16000
    assert np.argmax(np.abs(np.fft.rfft(pcm))) == 660


@pytest.mark.parametrize("channel", ["image", "audio"])
def test_explicit_channel_selection(kb, tmp_path, peer, monkeypatch, channel):
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", channel)
    path = tmp_path / "audio.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(_tone(330, 8).tobytes())
    doc = kb.ingest(WHO, path, "events")
    item = kb.segments(WHO, doc["id"])[0]["id"]
    result = perceive(kb, WHO, "Any sound?", evidence_id=item)
    if channel == "image":
        assert not result["grounded"] and not peer.requests
    else:
        [(label, attachment)] = _parts(peer)
        assert label["kind"] == "audio" and _pcm(attachment).size == 8 * 16000


def test_media_budget_stops_before_post(kb, tmp_path, peer, monkeypatch):
    monkeypatch.setenv("OMNIMIND_PERCEPTION_IMAGE_EDGE", "1536")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_MAX_MIB", "1")
    path = tmp_path / "noise.png"
    noise = np.random.default_rng(3).integers(0, 256, (1152, 1152, 3), dtype=np.uint8)
    Image.fromarray(noise).save(path)
    doc = kb.ingest(WHO, path, "events")
    with pytest.raises(ValueError, match="byte budget"):
        perceive(kb, WHO, "Inspect", evidence_id=kb.segments(WHO, doc["id"])[0]["id"])
    assert not peer.requests


@pytest.mark.parametrize(
    "content",
    [
        {"claims": []},
        {"claims": [{"text": "Wrong index", "refs": ["m2"]}]},
        {"claims": [{"text": "A [2]", "refs": ["m1"]}]},
        {"claims": [{"text": "A", "refs": ["m1"], "page": 2}]},
        {"claims": [{"text": "A", "refs": ["m1"]}, {"text": "B", "refs": ["m9"]}]},
        "unexpected reply",
    ],
)
def test_model_cannot_supply_or_invent_evidence(kb, tmp_path, peer, content):
    peer.content = content
    result = perceive(kb, WHO, "What color?", evidence_id=_image(kb, tmp_path))
    assert not result["grounded"] and not result["citations"]


def test_invalid_provider_transfer(kb, tmp_path, peer):
    image_id = _image(kb, tmp_path)
    peer.content = "a" * (128 * 1024)
    with pytest.raises(RuntimeError, match="128 KiB"):
        perceive(kb, WHO, "Inspect", evidence_id=image_id)
    peer.status = 503
    with pytest.raises(RuntimeError, match="provider failed"):
        perceive(kb, WHO, "Inspect", evidence_id=image_id)


def test_citations_follow_claim_order_instead_of_retrieval_order(kb, tmp_path, peer):
    path = tmp_path / "paired.tif"
    panels = [Image.new("RGB", (96, 96), name) for name in ("blue", "orange")]
    panels[0].save(path, save_all=True, append_images=panels[1:])
    kb.ingest(WHO, path, "events")
    peer.content = {
        "claims": [
            {"text": "Two panels.", "refs": ["m2", "m1", "m2"]},
            {"text": "One panel is blue.", "refs": ["m1"]},
        ]
    }
    result = kb.perceive(WHO, "Which of the paired panels is blue?", limit=2)
    a, b = _parts(peer)
    assert [h["page"] for h in result["citations"]] == [b[0]["page"], a[0]["page"]]
    assert result["answer"] == "Two panels. [1][2]\nOne panel is blue. [2]"
    assert [len(h["meta"]["reviewed"]) for h in result["citations"]] == [1, 1]


@pytest.mark.asyncio
async def test_api_verifies_grant_before_media_review(kb, tmp_path, peer, monkeypatch):
    import hashlib

    import httpx

    from omnimind.server import create_app

    eid = _image(kb, tmp_path)
    access = tmp_path / "grants.json"

    def grant(tenant):
        access.write_text(
            json.dumps(
                {
                    "tokens": [
                        {
                            "sha256": hashlib.sha256(b"test-only").hexdigest(),
                            "tenant": tenant,
                            "subject": "reader",
                            "collections": ["events"],
                        }
                    ]
                }
            ),
            encoding="utf8",
        )

    grant("other")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    transport = httpx.ASGITransport(app=create_app(kb))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765") as web:
        query = {"query": "What color?", "evidence_id": eid}
        assert (await web.post("/api/perceive", json=query)).status_code == 401
        web.headers["Authorization"] = "Bearer test-only"
        assert (await web.post("/api/perceive", json=query)).status_code == 404
        assert not peer.requests
        grant(WHO.tenant)
        first = await web.post("/api/perceive", json=query)
        assert first.status_code == 200 and first.json()["citations"][0]["id"] == eid
        probe = io.BytesIO()
        Image.new("RGB", (30, 18), "orange").save(probe, format="PNG")
        second = await web.post(
            "/api/perceive/media",
            data={"query": "Search"},
            files={"file": ("reference.png", probe.getvalue(), "image/png")},
        )
        assert second.status_code == 200 and second.json()["grounded"]
        assert (await web.get("/api/status")).json()["perception"] is True
        conflict = await web.post(
            "/api/perceive/media",
            data={"query": "Search", "evidence_id": eid},
            files={"file": ("reference.png", probe.getvalue(), "image/png")},
        )
        assert conflict.status_code == 422
        assert len(peer.requests) == 2
        grant("other")
        assert (await web.post("/api/perceive", json=query)).status_code == 404
        assert len(peer.requests) == 2


def test_selected_media_cover_every_source_in_order(kb, tmp_path, peer, monkeypatch):
    from typer.testing import CliRunner

    from omnimind import cli

    monkeypatch.setenv("OMNIMIND_PERCEPTION_JSON_SCHEMA", "1")
    blue = _image(kb, tmp_path)
    red = _image(kb, tmp_path, "red")
    # Same filename, different revisions. Model claims may cite in reverse order.
    peer.content = {"claims": [{"text": "Two different colors.", "refs": ["m2", "m1"]}]}
    result = kb.perceive(WHO, "Compare.", evidence_ids=[blue, red])
    assert result["grounded"] and result["answer"] == "Two different colors. [1][2]"
    assert [c["id"] for c in result["citations"]] == [red, blue]
    parts = _parts(peer)
    assert [p[0]["group"] for p in parts] == [1, 2]
    assert _jpeg(parts[0][1]).getpixel((0, 0))[2] > 240
    assert _jpeg(parts[1][1]).getpixel((0, 0))[0] > 240
    payload = peer.requests[0][2]
    assert payload["response_format"]["json_schema"]["strict"]
    assert all(
        key not in json.dumps(payload)
        for key in [blue, red, "sensitive-filename", "private caption"]
    )
    peer.requests.clear()
    monkeypatch.setattr(cli, "_kb", lambda: kb)
    monkeypatch.setattr(cli, "_who", lambda: WHO)
    response = CliRunner().invoke(
        cli.app, ["perceive", "Compare.", "--compare", blue, "--compare", red]
    )
    assert response.exit_code == 0, response.output
    assert json.loads(response.output) == result
    assert len(_parts(peer)) == 2
    # Only one reference, even if repeated, is insufficient for a comparison.
    peer.content = {"claims": [{"text": "Only one.", "refs": ["m1", "m1"]}]}
    rejected = kb.perceive(WHO, "Compare.", evidence_ids=[blue, red])
    assert not rejected["grounded"] and not rejected["citations"]


def test_incomplete_comparison_never_posts(kb, tmp_path, peer, monkeypatch):
    blue = _image(kb, tmp_path)
    hidden = _image(kb, tmp_path, "red", Principal("another", WHO.collections, True))
    with pytest.raises(KeyError):
        kb.perceive(WHO, "Compare", evidence_ids=[blue, hidden])
    both = Principal("demo", frozenset({"events", "else"}), True)
    elsewhere = _image(kb, tmp_path, "green", both, "else")
    with pytest.raises(KeyError):
        kb.perceive(both, "Compare", evidence_ids=[blue, elsewhere], collection="events")
    text = tmp_path / "note.txt"
    text.write_text("Private", encoding="utf8")
    doc = kb.ingest(WHO, text, "events")
    note = kb.segments(WHO, doc["id"])[0]["id"]
    assert not kb.perceive(WHO, "Compare", evidence_ids=[blue, note])["grounded"]
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "audio")
    assert not kb.perceive(both, "Compare", evidence_ids=[blue, elsewhere])["grounded"]
    for ids in [
        "abc",
        [],
        [blue],
        [blue, blue],
        [blue, " "],
        [blue, []],
        [blue, "x" * 129],
        list("abcdefg"),
    ]:
        with pytest.raises(ValueError):
            kb.perceive(WHO, "Compare", evidence_ids=ids)
    for other in ({"evidence_id": blue}, {"media": text}):
        with pytest.raises(ValueError):
            kb.perceive(WHO, "Compare", evidence_ids=[blue, note], **other)
    assert not peer.requests


@pytest.mark.asyncio
async def test_comparison_http_all_or_nothing(kb, tmp_path, peer, monkeypatch):
    import httpx

    from omnimind.server import create_app

    monkeypatch.setenv("OMNIMIND_TENANT", WHO.tenant)
    blue = _image(kb, tmp_path)
    green = _image(kb, tmp_path, "green")
    body = {"query": "Compare both.", "evidence_ids": [blue, green]}
    peer.content = {
        "claims": [{"text": "First.", "refs": ["m1"]}, {"text": "Second.", "refs": ["m2"]}]
    }
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 5021))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765/api/") as api:
        r = await api.post("perceive", json=body)
        assert r.status_code == 200 and r.json()["answer"] == "First. [1]\nSecond. [2]"
        assert [c["id"] for c in r.json()["citations"]] == [blue, green]
        assert "response_format" not in peer.requests[0][2]
        peer.content = {
            "status": "observed",
            "label": "不同",
            "observations": [
                {"ref": "m1", "value": "blue"},
                {"ref": "m2", "value": "green"},
            ],
        }
        constrained = await api.post("perceive", json=body | {"choices": ["相同", "不同"]})
        assert constrained.status_code == 200
        assert constrained.json()["answer"] == "不同 [1][2]"
        for changes in (
            {"evidence_ids": [blue]},
            {"evidence_id": green},
            {"evidence_ids": [green, green]},
        ):
            assert (await api.post("perceive", json=body | changes)).status_code == 422
        assert (
            await api.post("perceive", json=body | {"evidence_ids": [blue, "not-here"]})
        ).status_code == 404
        assert (
            await api.post(
                "perceive/media",
                data={"query": "Test", "evidence_ids": blue},
                files={"file": ("example.png", b"unused", "image/png")},
            )
        ).status_code == 422
    assert len(peer.requests) == 2


def test_six_selected_image_pages_recording_and_timed_av(kb, tmp_path, peer, monkeypatch):
    monkeypatch.setenv("OMNIMIND_PERCEPTION_FRAMES", "1")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_SECONDS", "1")
    figure = _image(kb, tmp_path)
    pages = tmp_path / "pages.pdf"
    canvas = Canvas(str(pages), pagesize=(160, 100))
    for color in [(0, 1, 0), (0, 0, 1)]:
        canvas.setFillColorRGB(*color)
        canvas.rect(0, 0, 160, 100, fill=1, stroke=0)
        canvas.showPage()
    canvas.save()
    wav = tmp_path / "beep.wav"
    with wave.open(str(wav), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(_tone(440, 1).tobytes())
    movie = tmp_path / "movie.mkv"
    _movie(movie)
    ids = [figure]
    for media in (pages, wav, movie):
        doc = kb.ingest(WHO, media, "events")
        ids.extend(s["id"] for s in kb.segments(WHO, doc["id"]))
    assert len(ids) == 6
    peer.content = {
        "claims": [{"text": "Compare all six.", "refs": [f"m{i}" for i in range(1, 9)]}]
    }
    answer = kb.perceive(WHO, "Compare.", limit=1, evidence_ids=ids)
    assert answer["grounded"] and [h["id"] for h in answer["citations"]] == ids
    parts = _parts(peer)
    assert [(label["group"], label["kind"]) for label, data in parts] == [
        (1, "image"),
        (2, "pdf"),
        (3, "pdf"),
        (4, "audio"),
        (5, "frame"),
        (5, "audio"),
        (6, "frame"),
        (6, "audio"),
    ]
    assert [parts[i][0]["page"] for i in (1, 2)] == [1, 2]
    assert [parts[i][0]["start"] for i in (5, 7)] == [0, 2]
    for idx, hz in [(3, 440), (5, 220), (7, 660)]:
        assert np.argmax(np.abs(np.fft.rfft(_pcm(parts[idx][1])))) == hz
    assert _jpeg(parts[4][1]).getpixel((50, 50))[0] > 240
    assert _jpeg(parts[6][1]).getpixel((50, 50))[2] > 240


def test_distinct_text_segments_of_one_pdf_page_cannot_fake_a_pair(kb, tmp_path, peer):
    path = tmp_path / "one-page.pdf"
    canvas = Canvas(str(path), pagesize=(680, 900))
    for row in range(46):
        canvas.drawString(
            12,
            850 - row * 16,
            f"Entry {row} with distinct text but the same visible page and visual evidence.",
        )
    canvas.save()
    doc = kb.ingest(WHO, path, "events")
    parts = kb.segments(WHO, doc["id"])
    assert len(parts) >= 2 and parts[0]["page"] == parts[1]["page"] == 1
    with pytest.raises(ValueError, match="each PDF page"):
        kb.perceive(WHO, "Compare", evidence_ids=[p["id"] for p in parts[:2]])
    assert not peer.requests


def test_comparison_label_is_local_and_complete(kb, tmp_path, peer, monkeypatch):
    from typer.testing import CliRunner

    from omnimind import cli

    ids = [_image(kb, tmp_path, c) for c in ("red", "blue")]
    choices = ["more", "less", "equal"]
    observed = [{"ref": "m1", "value": "seen A"}, {"ref": "m2", "value": "seen B"}]
    report = {"status": "observed", "observations": observed, "label": "equal"}
    peer.content = report
    monkeypatch.setattr(cli, "_kb", lambda: kb)
    monkeypatch.setattr(cli, "_who", lambda: WHO)
    result = CliRunner().invoke(
        cli.app,
        [
            "perceive",
            "Compare",
            "--compare",
            ids[0],
            "--compare",
            ids[1],
            "--choice",
            "more",
            "--choice",
            "less",
            "--choice",
            "equal",
        ],
    )
    assert result.exit_code == 0, result.output
    answer = json.loads(result.output)
    assert answer["answer"] == "equal [1][2]"
    assert [h["id"] for h in answer["citations"]] == ids
    assert "seen A" not in result.output
    _, _, payload = peer.requests[0]
    schema = payload["response_format"]["json_schema"]["schema"]
    assert schema["properties"]["label"]["enum"] == ["", *choices]
    assert json.loads(payload["messages"][1]["content"][0]["text"])["choices"] == choices

    for change in (
        {"status": "unavailable"},
        {"label": "more [1]"},
        {"label": "unknown"},
        {"label": ""},
        {"observations": observed[:1]},
        {"observations": [*observed, {"ref": "m9", "value": "extra"}]},
        {"observations": [observed[0], {"ref": "m2", "value": "   "}]},
        {"unknown": True},
    ):
        peer.content = report | change
        rejected = kb.perceive(WHO, "Compare", evidence_ids=ids, choices=choices)
        assert not rejected["grounded"] and not rejected["citations"]

    peer.requests.clear()
    for invalid in (
        ["ok"],
        ["same", "SAME"],
        list("abcdefghijklmnopq"),
        ["a", "b\nmore"],
        ["foo", "[1]"],
        ["x", " "],
        ["ok", 1],
        "abc",
        ["x", "a" * 65],
    ):
        with pytest.raises(ValueError):
            kb.perceive(WHO, "Compare", evidence_ids=ids, choices=invalid)
    with pytest.raises(ValueError):
        kb.perceive(WHO, "Compare", evidence_id=ids[0], choices=choices)
    assert not peer.requests
