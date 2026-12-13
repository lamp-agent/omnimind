"""Explicit attachment discovery across a selected document revision."""

import hashlib
import json
import wave

import httpx
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas
from typer.testing import CliRunner

from omnimind.audio_index import SoundIndex
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal

OWNER = Principal("gallery", frozenset({"*"}), True)
VIEW = Principal("gallery", frozenset({"hall"}))
FOREIGN = Principal("other", frozenset({"hall"}))
BODY = "Aurora catalogue 📷 北厅 酒店 展览"


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for key in ("RERANK_MODEL", "OCR", "ANN"):
        monkeypatch.delenv(f"OMNIMIND_{key}", raising=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "store"))
    return KnowledgeBase(tmp_path / "store")


def add(kb, path, collection="hall"):
    doc = kb.ingest(OWNER, path, collection)
    return kb.segments(OWNER, doc["id"])


def photo(kb, root, color, collection="hall"):
    path = root / f"{color}.png"
    Image.new("RGB", (40, 40), color).save(path)
    return add(kb, path, collection)[0]["id"]


def article(kb, root, name="notes", collection="hall", body=BODY):
    path = root / (name + ".txt")
    path.write_text(body, encoding="utf-8")
    return add(kb, path, collection)[0]["id"]


def connect(kb, text, item, phrase):
    start = BODY.index(phrase)
    return kb.bind_media(OWNER, text, item, start=start, end=start + len(phrase))


def test_different_pdf_page_and_specific_audio_window(kb, tmp_path):
    path = tmp_path / "guide.pdf"
    pdf = Canvas(str(path))
    pdf.drawString(60, 730, "The hall recording")
    pdf.showPage()
    pdf.drawString(60, 730, "Aurorafestival tickets")
    pdf.save()
    a, b = add(kb, path)
    path = tmp_path / "track.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(b"\x00\x00" * 16000 * 13)
    clips = add(kb, path)
    assert len(clips) > 1
    # Metadata registration order is deliberately different from the source.
    kb.bind_media(OWNER, a["id"], clips[0]["id"], start=9, end=18)
    link = kb.bind_media(OWNER, a["id"], clips[1]["id"], start=4, end=8)
    result = kb.search_with_attachments(VIEW, "Aurorafestival", limit=1)
    assert result["hits"][0]["id"] == b["id"]
    (item,) = result["attachments"]
    assert item["id"] == clips[1]["id"] and item["start"] == clips[1]["start"]
    assert item["scores"] == dict(
        seed_id=b["id"],
        binding=link,
        anchor_pos=a["pos"],
        anchor_text="hall",
        anchor_page=a["page"],
        links=["attachment"],
    )
    assert a["page"] != b["page"]
    assert kb.attachments(VIEW, b["id"]) == [item]
    assert not kb.attachments(VIEW, item["id"])
    assert not any("binding" in h["scores"] for h in kb.related(VIEW, b["id"]))


def test_share_budget_dedup_and_skip_unbound(kb, tmp_path):
    a = article(kb, tmp_path)
    b = article(kb, tmp_path, "second", body=BODY + " Museum")
    x, y, z, unused = [photo(kb, tmp_path, c) for c in ["red", "green", "blue", "yellow"]]
    connect(kb, a, z, "酒店")
    connect(kb, b, z, "展览")
    connect(kb, b, y, "北厅")
    link = connect(kb, a, x, "📷 北厅")
    assert [h["id"] for h in kb.attachments(VIEW, a)] == [x, z]
    r = kb.search_with_attachments(VIEW, "Aurora catalogue", limit=2, attachment_limit=3)
    seeds = [h["id"] for h in r["hits"]]
    assert set(seeds) == {a, b}
    expect = [x, y] if seeds[0] == a else [y, x]
    assert [h["id"] for h in r["attachments"]] == expect + [z]
    assert [h["scores"]["seed_id"] for h in r["attachments"]] == seeds + [seeds[0]]
    item = next(h for h in r["attachments"] if h["id"] == x)
    assert item["scores"]["binding"] == link
    assert item["scores"]["anchor_text"] == "📷 北厅"
    assert item["scores"]["anchor_page"] is None
    small = kb.search_with_attachments(VIEW, "Aurora catalogue", limit=2, attachment_limit=1)
    assert small["attachments"] == r["attachments"][:1]
    assert not kb.attachments(VIEW, unused)
    both = kb.search_with_attachments(VIEW, "Aurora catalogue", limit=10)
    ids = [h["document_id"] for h in both["hits"] + both["attachments"]]
    assert len(ids) == len(set(ids))
    assert kb.search_with_attachments(FOREIGN, "Aurora") == {"hits": [], "attachments": []}


@pytest.mark.parametrize("end", ["text", "media"])
def test_visibility_changes_on_revision(kb, tmp_path, end):
    text = article(kb, tmp_path)
    picture = photo(kb, tmp_path, "blue")
    hidden = article(kb, tmp_path, collection="private")
    connect(kb, text, picture, "北厅")
    for who, key in [(VIEW, hidden), (FOREIGN, text), (VIEW, "unknown")]:
        with pytest.raises(KeyError):
            kb.attachments(who, key)
    assert len(kb.attachments(VIEW, text)) == 1
    if end == "text":
        current = article(kb, tmp_path, body=BODY + " new")
        assert not kb.attachments(VIEW, current)
    else:
        path = tmp_path / "blue.png"
        Image.new("RGB", (64, 64), "pink").save(path)
        add(kb, path)
    assert not kb.attachments(VIEW, text)
    assert not kb.search_with_attachments(VIEW, "Aurora", limit=1)["attachments"]


def test_already_visible_media_does_not_cost_an_attachment_slot(kb, tmp_path):
    a = article(kb, tmp_path)
    path = tmp_path / "Aurora.png"
    Image.new("RGB", (40, 40), "red").save(path)
    x = add(kb, path)[0]["id"]
    y = photo(kb, tmp_path, "blue")
    connect(kb, a, x, "北厅")
    connect(kb, a, y, "酒店")
    result = kb.search_with_attachments(VIEW, "Aurora", limit=2, attachment_limit=1)
    assert {h["id"] for h in result["hits"]} == {a, x}
    assert [h["id"] for h in result["attachments"]] == [y]


@pytest.mark.parametrize("operation", ["delete", "replace"])
def test_lookup_and_expansion_share_one_snapshot(kb, tmp_path, monkeypatch, operation):
    a = article(kb, tmp_path)
    x = photo(kb, tmp_path, "red")
    connect(kb, a, x, "北厅")
    original = kb._retriever.search

    def interleave(*args, **kwargs):
        hits = original(*args, **kwargs)
        if operation == "delete":
            kb.delete(OWNER, hits[0]["document_id"])
        else:
            article(kb, tmp_path, body="Aurora reopened")
        return hits

    with monkeypatch.context() as patch:
        patch.setattr(kb._retriever, "search", interleave)
        result = kb.search_with_attachments(VIEW, "Aurora", limit=1)
    assert result["hits"][0]["id"] == a
    assert result["attachments"][0]["id"] == x
    assert not kb.search_with_attachments(VIEW, "Aurora", limit=1)["attachments"]


def test_sound_only_mode_and_same_bytes_tie(kb, tmp_path):
    class UnusedSoundEncoder:
        name = "stub"
        dimension = 2

    a = article(kb, tmp_path)
    photos = {}
    for name in ("Z", "A"):
        path = tmp_path / (name + ".png")
        Image.new("RGB", (32, 32), "blue").save(path)
        photos[name] = add(kb, path)[0]["id"]
        connect(kb, a, photos[name], "酒店")
    assert [h["id"] for h in kb.attachments(VIEW, a)] == [photos["A"], photos["Z"]]
    kb.sound = SoundIndex(encoder=UnusedSoundEncoder(), mode="clap")
    result = kb.search_with_attachments(VIEW, "Aurora", limit=1, attachment_limit=1)
    assert result["hits"][0]["id"] == a
    assert result["attachments"][0]["id"] == photos["A"]


def test_type_and_range_checks(kb):
    for value in (0, True, "1", 2.5, 101):
        with pytest.raises(ValueError):
            kb.attachments(VIEW, "x", limit=value)
    for opts in (
        {"limit": 21},
        {"limit": True},
        {"attachment_limit": 11},
        {"attachment_limit": False},
        {"attachment_limit": 0},
        {"attachment_limit": "1"},
    ):
        with pytest.raises(ValueError):
            kb.search_with_attachments(VIEW, "abc", **opts)
    for query in ("", None, "  ", "q" * 4097):
        with pytest.raises(ValueError):
            kb.search_with_attachments(VIEW, query)


@pytest.mark.asyncio
async def test_cli_http_and_scoped_reads(kb, tmp_path, monkeypatch):
    config = tmp_path / "permissions.json"
    config.write_text(
        json.dumps(
            {
                "tokens": [
                    dict(
                        sha256=hashlib.sha256(b"viewer").hexdigest(),
                        collections=["hall"],
                        tenant="gallery",
                        subject="example",
                        write=False,
                    )
                ]
            }
        )
    )
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(config))
    monkeypatch.setenv("OMNIMIND_TOKEN", "viewer")
    a = article(kb, tmp_path)
    hidden = article(kb, tmp_path, collection="other")
    link = connect(kb, a, photo(kb, tmp_path, "red"), "📷 北厅")
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 4131))
    payload = dict(query="Aurora catalogue", collection="hall", limit=1, attachment_limit=2)
    url = "search/attachments"
    path = f"evidence/{a}/attachments"
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        assert (await api.post(url, json=payload)).status_code == 401
        assert (await api.get(path)).status_code == 401
        api.headers["Authorization"] = "Bearer viewer"
        expected = (await api.post(url, json=payload)).raise_for_status().json()
        attached = (await api.get(path)).raise_for_status().json()
        assert expected["attachments"] == attached
        assert attached[0]["scores"]["binding"] == link
        assert attached[0]["scores"]["anchor_text"] == "📷 北厅"
        assert (await api.get(f"evidence/{hidden}/attachments")).status_code == 404
        assert (await api.get(path + "?limit=0")).status_code == 422
        for option in (
            dict(limit=True),
            dict(attachment_limit=11),
            dict(query="  "),
            dict(as_of="x"),
        ):
            assert (await api.post(url, json={**payload, **option})).status_code == 422
        ordinary = (await api.post("search", json={"query": "Aurora catalogue", "limit": 1})).json()
        assert isinstance(ordinary, list) and ordinary[0]["id"] == a
    runner = CliRunner()
    result = runner.invoke(
        app,
        [
            "search-attachments",
            "Aurora catalogue",
            "-c",
            "hall",
            "-n",
            "1",
            "--attachment-limit",
            "2",
        ],
    )
    assert result.exit_code == 0 and json.loads(result.stdout) == expected
    result = runner.invoke(app, ["attachments", a, "-n", "2"])
    assert result.exit_code == 0 and json.loads(result.stdout) == attached
