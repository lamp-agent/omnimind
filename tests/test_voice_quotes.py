"""A quotation can carry the explicit voice annotation of its own WebVTT cue."""

from __future__ import annotations

import json
import os
from contextlib import closing
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from omnimind import moment_quotes
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.server import create_app
from omnimind.types import Principal

OWNER = Principal("local", frozenset({"*"}), True)
READ = Principal("local", frozenset({"meeting"}))


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "catalog"))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(tmp_path / "catalog")) as db:
        yield db


def _find(kb, phrase, **filters):
    return locate_quotes(kb, READ, MomentQuoteRequest(phrase=phrase, **filters))


def _upload(kb, captions, *, collection="meeting", source="meeting.vtt", owner=OWNER):
    path = kb.root.parent / "session.vtt"
    path.write_text("WEBVTT\n\n" + captions + "\n", encoding="utf8")
    return kb.ingest(owner, path, collection, source=source, tags=["launch"])


def _one(kb, text, **opts):
    return _upload(kb, "00:02.000 --> 00:03.500\n" + text, **opts)


@pytest.mark.parametrize("voice", ["", "  ", " X", "X ", "X\0", "X\nY", "a\tb", "X" * 81, 1, []])
def test_invalid_voice(voice):
    with pytest.raises(ValidationError):
        MomentQuoteRequest(phrase="会议", voice=voice)


def test_voice_label_requires_a_subtitle_channel():
    with pytest.raises(ValidationError, match="requires subtitles"):
        MomentQuoteRequest(phrase="会议", voice="阿乔", channel="speech")
    assert MomentQuoteRequest(phrase="会议", voice="X" * 80).voice == "X" * 80
    assert MomentQuoteRequest(phrase="会议", voice="A   B").voice == "A B"


def test_shipped_meeting_example(kb):
    path = Path(__file__).resolve().parents[1] / "examples" / "meeting" / "briefing.vtt"
    kb.ingest(OWNER, path, "meeting")
    [zh] = _find(kb, "周四能交海报", voice="顾言")["hits"]
    assert (zh["start"], zh["end"]) == (1, 4)
    assert not _find(kb, "海报初稿", voice="林岚")["hits"]
    first, second = _find(kb, "send the draft")["hits"]
    assert (first["voice"], first["start"], first["end"]) == ("Lin Chen", 5, 8)
    assert (second["voice"], second["start"], second["end"]) == ("Alex", 9, 12)
    assert _find(kb, "send the draft", voice="Lin Chen")["hits"] == [first]
    assert not _find(kb, "核对所有展厅", voice="林岚")["hits"]


def test_same_interval_separate_turns_and_unnamed_cues(kb):
    doc = _one(kb, "<v 阿乔>明天开会</v><v 小吴>明天开会</v>")
    first, second = kb.segments(OWNER, doc["id"])
    assert first["text"] == second["text"] == "明天开会"
    assert [seg["meta"]["voice"] for seg in (first, second)] == ["阿乔", "小吴"]
    matches = _find(kb, "明天开会")
    assert [h["voice"] for h in matches["hits"]] == ["阿乔", "小吴"]
    assert all((h["start"], h["end"]) == (2, 3.5) for h in matches["hits"])
    assert _find(kb, "明天开会", limit=1)["truncated"]
    only = _find(kb, "明天开会", voice="小吴", limit=1, required_tags=["launch"])
    assert not only["truncated"] and only["hits"] == matches["hits"][1:]
    assert not _find(kb, "小吴")["hits"]
    assert not _find(kb, "开会明天")["hits"]
    assert not _find(kb, "明天开会", voice="小吴", evidence_ids=[first["id"]])["hits"]
    _one(kb, "小吴说，明天开会。")
    [now] = _find(kb, "明天开会")["hits"]
    assert "voice" not in now and now["version"] == 2
    assert _find(kb, "明天开会", voice="小吴")["status"] == "insufficient"
    with pytest.raises(KeyError):
        _find(kb, "明天开会", voice="小吴", evidence_ids=[second["id"]])


def test_only_authorized_labels_and_original_script(kb):
    _one(kb, "<v A Li>請開啟風扇")
    _one(kb, "<v A Li>請開啟風扇", collection="private")
    _one(kb, "<v A Li>請開啟風扇", owner=Principal("elsewhere", frozenset({"*"}), True))
    [hit] = _find(kb, "请开启风扇", match="han", voice="A Li")["hits"]
    assert (hit["quote"], hit["voice"], hit["precision"]) == ("請開啟風扇", "A Li", "cue")
    for incorrect in ["a li", "A", "Li", "A Lee"]:
        assert not _find(kb, "请开启风扇", match="han", voice=incorrect)["hits"]
    assert not _find(kb, "请开启风扇", match="han", voice="A Li", required_tags=["other"])["hits"]


def test_simultaneous_cues_have_separate_word_boundaries(kb):
    # The fourth character of the second turn cannot extend E17 to E170.
    doc = _upload(
        kb,
        "00:01.000 --> 00:03.000\n<v Ada>E17\n\n00:01.000 --> 00:03.000\n<v Ada>abc0xyz",
    )
    first, second = kb.segments(OWNER, doc["id"])
    assert first["meta"]["cue_index"] != second["meta"]["cue_index"]
    [hit] = _find(kb, "E17", voice="Ada")["hits"]
    assert hit["evidence_id"] == first["id"]
    assert not _find(kb, "E170", voice="Ada")["hits"]
    _one(kb, "<v Ada>" + "文" * 997 + "E170结束")
    assert not _find(kb, "E17", voice="Ada")["hits"]
    assert _find(kb, "E170", voice="Ada")["hits"]


def test_filter_is_per_embedded_cue_and_never_transfers_to_asr():
    row = {"text": "check the light", "start": 2, "end": 5}
    hit = {
        "id": "e1",
        "document_id": "doc",
        "title": "video",
        "collection": "meeting",
        "version": 1,
        "modality": "video",
        "start": 3,
        "end": 8,
        "meta": {
            "voice": "wrong",
            "subtitles": [dict(row, voice="Ada"), dict(row, voice="Lin"), row],
            "utterances": [dict(row, voice="Ada")],
        },
    }

    def matches(**opts):
        req = MomentQuoteRequest(phrase="the light", **opts)
        return list(moment_quotes._matches(None, hit, moment_quotes._phrase(req.phrase), req))

    assert [h.get("voice") for h in matches()] == [None, "Ada", "Lin", None]
    [item] = matches(voice="Ada")
    assert item["voice"] == "Ada" and item["channel"] == "subtitle"
    assert item["clipped"] and item["start"] == 3 and item["end"] == 5
    assert not matches(voice="wrong")
    for bad in ([], "Ada ", "Ada\n", " " * 83, "x" * 81, "A  Li"):
        hit["meta"]["subtitles"] = [dict(row, voice=bad)]
        assert not matches(voice="Ada")
        assert "voice" not in matches(channel="subtitle")[0]


@pytest.mark.asyncio
async def test_http_and_cli_match_the_same_timed_quote(kb):
    _one(kb, "<v T. Hall>turn, left now.</v><v Sam>turn, left now.</v>")
    payload = {"phrase": "turn left", "voice": "T. Hall", "match": "words"}
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=create_app(kb)), base_url="http://127.0.0.1"
    ) as viewer:
        path = "/api/search/quotes"
        expected = (await viewer.post(path, json=payload)).raise_for_status().json()
        [item] = expected["hits"]
        assert item["quote"] == "turn, left" and item["voice"] == "T. Hall"
        assert (await viewer.post(path, json={**payload, "channel": "speech"})).status_code == 422
        assert (await viewer.post(path, json={**payload, "voice": ""})).status_code == 422
    result = CliRunner().invoke(
        app, ["quotes", "turn left", "--match", "words", "--voice", "T. Hall"]
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout) == expected
