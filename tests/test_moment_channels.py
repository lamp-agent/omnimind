"""Only attached and cited modalities can support channel-specific media reviews."""

from __future__ import annotations

import json
from contextlib import closing

import pytest
from PIL import Image

from benchmarks import moment_quotes, synthetic
from omnimind import perception
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

WHO = Principal("demo", frozenset({"records"}), True)


@pytest.fixture
def media(tmp_path, monkeypatch):
    for name in ("ASR_MODEL", "VLM_URL", "VLM_MODEL", "OCR", "PERCEPTION_API_KEY"):
        monkeypatch.delenv("OMNIMIND_" + name, raising=False)
    for name, value in {
        "ENCODER": "local",
        "AUDIO_MODE": "off",
        "PERCEPTION_FRAMES": "1",
        "PERCEPTION_MODEL": "fixture",
        "PERCEPTION_INPUTS": "image,audio",
        "PERCEPTION_URL": "http://127.0.0.1:17439/v1/chat/completions",
    }.items():
        monkeypatch.setenv("OMNIMIND_" + name, value)
    with closing(KnowledgeBase(tmp_path / "catalog")) as kb:
        source = tmp_path / "both.avi"
        synthetic._video(source, 0)
        doc = kb.ingest(WHO, source, "records")
        ids = [h["id"] for h in kb.segments(WHO, doc["id"])]
        yield kb, ids[:2]


@pytest.mark.parametrize("channels", [[], ["video"], ["frame", "frame"], [[]], "audio", [""]])
def test_invalid_requirements_before_any_model(channels):
    with pytest.raises(ValueError, match="observation kinds"):
        perception.perceive(None, WHO, "Find", evidence_id="id", require_channels=channels)


def test_must_select_explicit_evidence():
    with pytest.raises(ValueError, match="observation kinds"):
        perception.perceive(None, WHO, "Find", require_channels=["audio"])


def test_unsupported_selection_does_not_send_a_partial_request(media, tmp_path, monkeypatch):
    kb, ids = media
    silent = tmp_path / "silent.mkv"
    moment_quotes._video(silent, moment_quotes.SUBTITLES[0])
    doc = kb.ingest(WHO, silent, "records")
    missing = kb.segments(WHO, doc["id"])[0]["id"]
    monkeypatch.setattr(perception, "_post", lambda *a, **kw: pytest.fail("unexpected model call"))
    request = {"require_channels": ["audio", "frame"]}
    for selection in ({"evidence_id": missing}, {"evidence_ids": [ids[0], missing]}):
        result = perception.perceive(kb, WHO, "Inspect", **request, **selection)
        assert not result["grounded"] and not result["citations"]
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
    assert not perception.perceive(kb, WHO, "Inspect", evidence_id=ids[0], **request)["grounded"]


def test_both_channels_must_be_cited_for_each_selected_record(media, monkeypatch):
    kb, ids = media
    required = ["frame", "audio"]
    answers = iter((["m1", "m4"], ["m1", "m2", "m3"], ["m1", "m2", "m3", "m4"]))

    def respond(cfg, content, *, compare, require_channels):
        assert compare and require_channels == required
        observations = [json.loads(item["text"]) for item in content[1::2]]
        assert [(o["group"], o["kind"]) for o in observations] == [
            (1, "frame"),
            (1, "audio"),
            (2, "frame"),
            (2, "audio"),
        ]
        return json.dumps({"claims": [{"text": "Sound and color differ.", "refs": next(answers)}]})

    monkeypatch.setattr(perception, "_post", respond)

    def ask():
        return perception.perceive(kb, WHO, "Compare", evidence_ids=ids, require_channels=required)

    for _ in range(2):
        bad = ask()
        assert not bad["grounded"] and not bad["citations"] and "Sound" not in bad["answer"]
    good = ask()
    assert good["grounded"] and [h["id"] for h in good["citations"]] == ids


def test_choice_report_cannot_bypass_missing_audio(media, monkeypatch):
    kb, ids = media

    def respond(cfg, content, **options):
        return json.dumps(
            {
                "status": "observed",
                "label": "B",
                "observations": [{"value": "blue", "ref": "m1"}, {"value": "green", "ref": "m3"}],
            }
        )

    monkeypatch.setattr(perception, "_post", respond)
    kwargs = {"evidence_ids": ids, "choices": ["A", "B"]}
    assert perception.perceive(kb, WHO, "Compare", require_channels=["frame"], **kwargs)["grounded"]
    assert not perception.perceive(kb, WHO, "Compare", require_channels=["audio"], **kwargs)[
        "grounded"
    ]


def test_still_image_requires_its_own_observation(media, monkeypatch, tmp_path):
    kb, _ = media
    path = tmp_path / "image.png"
    Image.new("RGB", (32, 32), "green").save(path)
    doc = kb.ingest(WHO, path, "records")
    eid = kb.segments(WHO, doc["id"])[0]["id"]
    calls = []

    def respond(cfg, content, **kwargs):
        calls.append(kwargs["require_channels"])
        return '{"claims":[{"text":"green","refs":["m1"]}]}'

    monkeypatch.setattr(perception, "_post", respond)
    for channel in ("audio", "pdf", "frame", "image"):
        result = perception.perceive(kb, WHO, "Color", evidence_id=eid, require_channels=[channel])
        assert result["grounded"] == (channel == "image")
    assert calls == [["image"]]


def test_each_evidence_must_supply_requested_channels():
    audio = {"kind": "audio", "start": 1, "end": 2}
    frame = {"kind": "frame", "time": 1.5}
    a = {"meta": {"reviewed": [audio]}}
    b = {"meta": {"reviewed": [frame]}}
    c = {"meta": {"reviewed": [audio, frame]}}
    assert perception.channels_covered([a, b], None)
    assert perception.channels_covered([c], ["audio", "frame"])
    assert perception.channels_covered([c, a], ["audio"])
    assert not perception.channels_covered([a, b], ["audio", "frame"])
    assert not perception.channels_covered([c, b], ["audio"])
    assert not perception.channels_covered([c], ["invalid"])
    assert not perception.channels_covered([], ["frame"])
    assert not perception.channels_covered([c], ["audio", "audio"])
