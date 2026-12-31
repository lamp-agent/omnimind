"""A bad word table must not rewrite or precisely timestamp a sentence at a cut."""

from __future__ import annotations

import json
import os
import wave
from contextlib import closing
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind.core import KnowledgeBase
from omnimind.enrich import Enricher
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal, Segment

SENTENCE = "please do not stop."


def _word(text, start, end):
    return SimpleNamespace(word=text, start=start, end=end)


def _phrase():
    return SimpleNamespace(
        text=SENTENCE,
        start=0.1,
        end=1.9,
        words=[
            _word(" please", 0.1, 0.3),
            _word(" do", 0.4, 0.5),
            _word(" not", 0.6, 0.9),
            _word(" stop.", 1.1, 1.8),
        ],
    )


@pytest.fixture
def engine(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    model = tmp_path / "speech-model"
    model.mkdir()
    for name in ("model.bin", "tokenizer.json", "config.json"):
        (model / name).write_bytes(b"fixture")
    monkeypatch.setenv("OMNIMIND_ASR_MODEL", str(model))
    return Enricher()


def _listen(engine, rec, modality="video"):
    def transcribe(samples, **kwargs):
        assert kwargs["word_timestamps"] and samples.size == 32000
        return iter([rec]), SimpleNamespace(language="en")

    engine._listener = SimpleNamespace(transcribe=transcribe)
    return engine.enrich(
        [Segment(modality=modality, start=i, end=i + 1, audio=np.ones(16000)) for i in (10, 11)]
    )


@pytest.mark.parametrize("modality", ["audio", "video"])
def test_cross_window_words_preserve_order_and_original_spacing(engine, modality):
    rec = _phrase()
    first, second = _listen(engine, rec, modality)
    assert [first.text, second.text] == ["please do not", "stop."]
    assert first.meta["utterances"][0]["words"][-1] == {
        "text": "not",
        "start": 10.6,
        "end": 10.9,
    }
    assert second.meta["utterances"][0]["words"] == [{"text": "stop.", "start": 11.1, "end": 11.8}]
    rec.text = "please  do not stop."
    rec.words[1].word = "do"
    first, second = _listen(engine, rec, modality)
    assert [first.text, second.text] == ["please  do not", "stop."]


def test_cjk_characters_and_punctuation_are_source_anchored(engine):
    rec = _phrase()
    rec.text = "请不要停止。"
    for w, value in zip(rec.words, ("请", "不", "要", "停止。"), strict=True):
        w.word = value
    assert [s.text for s in _listen(engine, rec)] == ["请不要", "停止。"]
    rec.words[-1].word = "停止"
    first, second = _listen(engine, rec)
    assert not first.text and second.text == rec.text
    assert second.meta["utterances"][0]["words"] == []


@pytest.mark.parametrize(
    "change",
    [
        lambda rec: rec.words.pop(2),  # Dropped negation
        lambda rec: rec.words.pop(),  # Missing suffix
        lambda rec: rec.words.reverse(),
        lambda rec: rec.words.insert(1, _word("never", 0.32, 0.39)),
        lambda rec: rec.words.__setitem__(2, _word("not", 1.81, 1.89)),  # "not" after "stop"
        lambda rec: rec.words.__setitem__(2, _word("not", 0.45, 0.7)),  # Overlap
        lambda rec: rec.words.__setitem__(2, _word("not", 0.8, 0.6)),
        lambda rec: rec.words.__setitem__(2, _word("not", 0.65, 0.65)),
        lambda rec: rec.words.__setitem__(2, _word("not", 0.6001, 0.6002)),
        lambda rec: rec.words.__setitem__(0, _word("please", -0.1, 0.3)),
        lambda rec: rec.words.__setitem__(3, _word("stop.", 1.1, 2.0)),
        lambda rec: setattr(rec.words[2], "start", float("nan")),
        lambda rec: setattr(rec.words[3], "end", float("inf")),
        lambda rec: setattr(rec.words[1], "start", None),
        lambda rec: setattr(rec.words[2], "end", True),
        lambda rec: setattr(rec.words[1], "word", " "),
        lambda rec: setattr(rec, "words", None),
    ],
)
def test_bad_table_keeps_one_complete_coarse_utterance(engine, change):
    rec = _phrase()
    change(rec)
    first, second = _listen(engine, rec)
    assert first.text == "" and "utterances" not in first.meta
    assert second.text == second.meta["transcript"] == SENTENCE
    assert second.meta["utterances"] == [
        {"text": SENTENCE, "start": 10.1, "end": 11.9, "words": []}
    ]
    json.dumps(second.meta, allow_nan=False)


@pytest.mark.parametrize("clock", ["missing", "nonfinite", "reversed", "submillisecond"])
def test_invalid_sentence_clock_keeps_only_the_decoded_group_range(engine, clock):
    rec = _phrase()
    if clock == "missing":
        del rec.start
    elif clock == "nonfinite":
        rec.end = float("nan")
    elif clock == "reversed":
        rec.start, rec.end = rec.end, rec.start
    else:
        rec.end = 0.1001
    first, second = _listen(engine, rec)
    assert first.text == ""
    assert second.meta["utterances"] == [
        {"text": SENTENCE, "start": 10.0, "end": 12.0, "words": []}
    ]


@pytest.mark.parametrize("alignment", ["missing", "inverted", "valid"])
def test_audio_catalog_search_cannot_invent_positive_instruction(engine, tmp_path, alignment):
    """Real wav segmentation and quoted evidence. Replace only the recognizer."""
    rec = _phrase()
    rec.start, rec.end = 7.0, 8.8
    for word in rec.words:
        word.start = round(word.start + 6.9, 3)
        word.end = round(word.end + 6.9, 3)
    if alignment == "missing":
        rec.words.pop(2)
    elif alignment == "inverted":
        rec.words[2] = _word(" not", 8.71, 8.79)

    def transcribe(samples, **kwargs):
        assert samples.size == 160000
        return iter([rec]), SimpleNamespace(language="en")

    engine._listener = SimpleNamespace(transcribe=transcribe)
    path = tmp_path / "manual.wav"
    samples = 8192 * np.sin(2 * np.pi * 440 * np.arange(160000) / 16000)
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(samples.astype("<i2").tobytes())
    who = Principal("training", frozenset({"manuals"}), True)
    with closing(KnowledgeBase(tmp_path / "catalog", enricher=engine)) as kb:
        doc = kb.ingest(who, path, "manuals")
        assert doc["segments"] == 2

        def find(phrase):
            return locate_quotes(kb, who, MomentQuoteRequest(phrase=phrase, channel="speech"))

        assert find("do stop")["status"] == "insufficient"
        [hit] = find("stop.")["hits"]
        if alignment != "valid":
            assert hit["precision"] == "utterance" and hit["clipped"]
            assert (hit["start"], hit["end"]) == (7.5, 8.8)
            assert find("do not stop")["hits"][0]["precision"] == "utterance"
            source = kb.evidence(who, hit["evidence_id"])
            assert source["meta"]["transcript"] == SENTENCE
        else:
            assert hit["precision"] == "word" and not hit["clipped"]
            assert (hit["start"], hit["end"]) == (8.0, 8.7)


def test_asr_upgrade_changes_only_recordings_and_preserves_existing_ids(tmp_path, engine):
    engine._listener = SimpleNamespace(transcribe=lambda *a, **k: (iter([]), None))
    path = tmp_path / "phrase.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(np.ones(16000, dtype="<i2").tobytes())
    who = Principal("team", frozenset({"manuals"}), True)
    with closing(KnowledgeBase(tmp_path / "upgrade", enricher=engine)) as kb:
        for kind in ("text", "image", "pdf"):
            assert kb._extractor_for(kind) == kb._extractor
        for kind in ("video", "audio"):
            assert kb._extractor_for(kind).endswith("/asr-alignment-v2")
        old = kb.ingest(who, path, "manuals")
        prior = kb.segments(who, old["id"])[0]["id"]
        with kb.connection(write=True) as db:
            db.execute("UPDATE documents SET extractor=? WHERE id=?", (kb._extractor, old["id"]))
        current = kb.ingest(who, path, "manuals")
        assert current["version"] == 2
        assert kb.ingest(who, path, "manuals")["id"] == current["id"]
        assert kb.evidence(who, prior)["is_current"] is False
