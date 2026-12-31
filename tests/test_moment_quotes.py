"""Timed text must come from the selected track, interval and revision."""

from __future__ import annotations

import wave
from contextlib import closing

import pytest
from pydantic import ValidationError

from benchmarks import moment_quotes as quote_benchmark
from omnimind import moment_quotes
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal

OWNER = Principal("demo", frozenset({"*"}), True)
READ = Principal("demo", frozenset({"training"}))
FOREIGN = Principal("other", frozenset({"training"}), True)


def _words(entries):
    return [{"start": a, "end": b, "text": word} for a, b, word in entries]


class _Aligned:
    """Fixed ASR metadata attached to real decoded audio, independent of local models."""

    name = "word-fixture"

    def enrich(self, segments):
        for seg in segments:
            if seg.modality not in ("audio", "video"):
                continue
            utterances = []
            if seg.start == 0:
                utterances = [
                    {
                        "text": "现在开始 Open the door.",
                        "start": 0.1,
                        "end": 2.1,
                        "words": _words(
                            [
                                (0.2, 0.5, "现在"),
                                (0.5, 0.7, "开始"),
                                (0.7, 0.9, "Open"),
                                (1.1, 1.2, "the"),
                                (1.4, 1.8, "door."),
                            ]
                        ),
                    },
                    {
                        "text": "door Opens",
                        "start": 2.5,
                        "end": 3.4,
                        # Mismatched ASR word alignment falls back to the utterance.
                        "words": _words([(2.6, 2.7, "gate"), (3.0, 3.3, "Opens")]),
                    },
                    {
                        "text": "go go",
                        "start": 4.0,
                        "end": 5.0,
                        "words": _words([(4.2, 4.4, "go"), (4.4, 4.8, "go")]),
                    },
                    {
                        "text": "please check, the gate.",
                        "start": 5.0,
                        "end": 6.7,
                        "words": _words(
                            [
                                (5.0, 5.2, "please"),
                                (5.2, 5.6, "check,"),
                                (5.7, 6.0, "the"),
                                (6.1, 6.4, "gate."),
                            ]
                        ),
                    },
                ]
            if seg.modality == "audio":
                utterances.append({"start": 7.6, "end": 7.8, "text": "same timestamp"})
            seg.meta.update(utterances=utterances, ocr="E17", caption="Never guessed")
            seg.text += "\n" + "\n".join(r["text"] for r in utterances) + "\nE17\nNever guessed"
        return segments


@pytest.fixture
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    with closing(KnowledgeBase(tmp_path / "index", enricher=_Aligned())) as kb:
        yield kb


def _find(kb, phrase, **kwargs):
    return locate_quotes(kb, READ, MomentQuoteRequest(phrase=phrase, **kwargs))


def _speech(kb):
    path = kb.root.parent / "speech.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        f.writeframes(b"\0\0" * 16000 * 10)
    return kb.ingest(OWNER, path, "training", tags=["Model-X", "v2"], title="E17")


def _subtitle(kb, text, *, who=OWNER, collection="training", source="manual.srt", tags=None):
    path = kb.root.parent / "item.srt"
    path.write_text("1\n00:00:01,500 --> 00:00:03,250\n" + text + "\n\n", encoding="utf8")
    doc = kb.ingest(who, path, collection, source=source, tags=tags)
    return kb.segments(who, doc["id"])[0]["id"]


def test_timed_words_and_utterance_fallback(kb):
    doc = _speech(kb)
    result = _find(kb, "OPEN  the", channel="speech", required_tags=["Model-X", "v2"])
    assert result["status"] == "located" and not result["truncated"]
    [found] = result["hits"]
    assert found["document_id"] == doc["id"] and found["version"] == 1
    assert found["channel"] == "speech" and found["precision"] == "word"
    assert (found["start"], found["end"], found["quote"]) == (0.7, 1.2, "Open the")
    assert not {"source", "meta", "text", "tags"} & set(found)
    assert kb.evidence(READ, found["evidence_id"])["document_id"] == doc["id"]
    [zh] = _find(kb, "在开始")["hits"]
    assert (zh["start"], zh["end"]) == (0.2, 0.7)
    [fallback] = _find(kb, "door opens")["hits"]
    assert fallback["precision"] == "utterance"
    assert (fallback["start"], fallback["end"]) == (2.5, 3.4)
    assert not _find(kb, "open the", channel="subtitle")["hits"]
    # These words occur only in the title, OCR or caption.
    for phrase in ("E17", "Never guessed", "door. door", "Opened"):
        assert _find(kb, phrase) == {"status": "insufficient", "hits": [], "truncated": False}


def test_pause_lookup_preserves_original_words_and_alignment(kb, monkeypatch):
    doc = _speech(kb)
    phrase = "check the gate"
    assert not _find(kb, phrase)["hits"]
    [hit] = _find(kb, phrase, match="words")["hits"]
    assert hit["normalized"] and hit["quote"] == "check, the gate"
    assert hit["precision"] == "word" and (hit["start"], hit["end"]) == (5.2, 6.4)
    [strict] = _find(kb, hit["quote"])["hits"]
    assert "normalized" not in strict
    [unmodified] = _find(kb, hit["quote"], match="words", evidence_ids=[hit["evidence_id"]])["hits"]
    assert unmodified == {**strict, "normalized": False}
    # No word order changes or optional stopwords, even when all terms are indexed.
    assert _find(kb, "check the", match="words")["hits"]
    for changed in ("gate the check", "check gate", "go please"):
        assert not _find(kb, changed, match="words")["hits"]
    monkeypatch.setattr(quote_benchmark, "OWNER", OWNER)
    probes = [quote_benchmark.Case(phrase, 0), quote_benchmark.Case("check gate", None)]
    metrics = quote_benchmark._score(kb, [doc["id"]], probes, "speech", "words")
    assert metrics["normalized_correct_source_at_1"] == metrics["word_timing_at_correct_top1"] == 1
    assert (
        metrics["normalized_negatives_with_hit"]
        == metrics["normalized_positives_with_other_source"]
        == 0
    )


def test_pause_lookup_retains_single_line_cue_boundaries(kb):
    _subtitle(kb, "please check， the gate.")
    [hit] = _find(kb, "check the gate", match="words")["hits"]
    assert hit["normalized"] and hit["quote"] == "check， the gate"
    assert hit["precision"] == "cue"
    _subtitle(kb, "please check the gate.")
    [hit] = _find(kb, "check, the gate", match="words")["hits"]
    assert hit["normalized"] and hit["quote"] == "check the gate"
    _subtitle(kb, "please check\nthe gate.")
    assert _find(kb, "check the gate")["hits"]
    assert not _find(kb, "check the gate", match="words")["hits"]


def _timed_matches(text, phrase, speech=None):
    request = MomentQuoteRequest(phrase=phrase, match="words")
    row = {"text": text, "start": 1, "end": 3}
    if speech is not None:
        row["words"] = speech
    hit = {
        "id": "e1",
        "document_id": "doc",
        "title": "video",
        "collection": "training",
        "version": 1,
        "modality": "video",
        "start": 0,
        "end": 8,
        "meta": {"subtitles" if speech is None else "utterances": [row]},
    }
    return list(moment_quotes._matches(None, hit, moment_quotes._phrase(phrase, "words"), request))


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        ("go, now go, now", "go now"),
        ("go, go, go", "go go"),
        ("go, now go now", "go now"),
        ("turn, \nleft", "turn left"),
        ("turn. left", "turn left"),
        ("turn,, left", "turn left"),
        ("turn; left", "turn left"),
        ("turn, right then left", "turn left"),
        ("left, turn", "turn left"),
        ("turn, not left", "turn left"),
        ("do not turn, left", "turn left"),
        ("don't turn, left", "turn left"),
        ("no, problem", "no problem"),
        ("turn, left", "Turn left"),
        ("Turn, left", "turn left"),
        ("US, citizens", "us citizens"),
        ("USB, cable", "USB cable"),
        ("U.S., Army", "U.S. Army"),
        ("E17, warning", "E17 warning"),
        ("1, 000", "1 000"),
        ("version 1.5, working", "version 1.5 working"),
        ("SKU-42, cable", "SKU-42 cable"),
        ("red-blue, cover", "blue cover"),
        ("check, the-gate", "check the"),
        ("check, the.gate", "check the"),
        ("check, the_gate", "check the"),
        ("check, other's", "check other"),
        ("café, noir", "café noir"),
    ],
)
def test_pause_lookup_declines_ambiguous_tokens_and_meaning_changes(text, phrase):
    assert not _timed_matches(text, phrase)


@pytest.mark.parametrize(
    "words",
    [
        [],
        [(1, 2, "turn, left")],
        [(1, 1.2, "left"), (1.3, 2, "turn,")],
        [(1.5, 2, "turn,"), (1.1, 1.4, "left")],
        [(1, 1.2, "turn"), (1.3, 2, "left")],
    ],
)
def test_pause_lookup_needs_unambiguous_asr_word_alignment(words):
    assert not _timed_matches("turn, left", "turn left", _words(words))


def test_duplicate_overlapping_word_and_candidate_limit(kb, monkeypatch):
    _speech(kb)
    [once] = _find(kb, "same timestamp")["hits"]
    assert (once["start"], once["end"]) == (7.6, 7.8)
    assert [r["start"] for r in _find(kb, "go")["hits"]] == [4.2, 4.4]
    limited = _find(kb, "go", limit=1)
    assert len(limited["hits"]) == 1 and limited["truncated"]
    monkeypatch.setattr("omnimind.moment_quotes._CANDIDATES", 1)
    # OCR can create candidates without providing any timed text.
    assert _find(kb, "E17") == {"status": "insufficient", "hits": [], "truncated": True}


def test_subtitle_code_boundary_and_revision(kb):
    text = "编号E170或 X-E17, E17-2, E17/4, B_E17, E17.5, AE17"
    _subtitle(kb, text)
    assert not _find(kb, "E17")["hits"]
    old = _subtitle(kb, "编号e17警告", tags=["Model-X", "v2"])
    [hit] = _find(kb, "E17", channel="subtitle", required_tags=["v2"])["hits"]
    assert hit["quote"] == "e17" and hit["modality"] == "text" and hit["precision"] == "cue"
    assert (hit["start"], hit["end"], hit["clipped"]) == (1.5, 3.25, False)
    assert hit["evidence_id"] == old
    assert not _find(kb, "E17", channel="speech")["hits"]
    assert not _find(kb, "E17", required_tags=["V2"])["hits"]
    _subtitle(kb, "E170")
    assert not _find(kb, "E17")["hits"]
    assert not kb.evidence(READ, old)["is_current"]
    with pytest.raises(KeyError):
        _find(kb, "E17", evidence_ids=[old])


def test_scoped_selection_is_all_or_nothing(kb):
    a = _subtitle(kb, "inside", tags=["v2", "Model-X"])
    b = _subtitle(kb, "inside", source="b.srt", tags=["v3", "Model-X"])
    hidden = _subtitle(kb, "hidden", collection="private")
    foreign = _subtitle(kb, "hidden", who=FOREIGN)
    assert not _find(kb, "hidden")["hits"]
    assert [h["evidence_id"] for h in _find(kb, "inside", evidence_ids=[b, a])["hits"]] == [b, a]
    for missing in (hidden, foreign, "notfound", b):
        with pytest.raises(KeyError, match="unavailable"):
            _find(kb, "inside", evidence_ids=[a, missing], required_tags=["v2"], limit=1)
    with pytest.raises(PermissionError):
        _find(kb, "inside", collection="private")
    path = kb.root.parent / "not-a-video.txt"
    path.write_text("inside", encoding="utf8")
    doc = kb.ingest(OWNER, path, "training")
    with pytest.raises(ValueError, match="subtitle"):
        _find(kb, "inside", evidence_ids=[a, kb.segments(READ, doc["id"])[0]["id"]])


@pytest.mark.parametrize(
    "change",
    [
        {"phrase": " "},
        {"phrase": ".."},
        {"phrase": "\tline"},
        {"phrase": "abc\nxyz"},
        {"phrase": "x" * 161},
        {"limit": True},
        {"limit": 21},
        {"channel": "ocr"},
        {"match": "fuzzy"},
        {"required_tags": []},
        {"required_tags": ["v2", "v2"]},
        {"evidence_ids": []},
        {"evidence_ids": ["abc", "abc"]},
        {"evidence_ids": list("1234567")},
        {"evidence_ids": [" "]},
        {"tenant": "other"},
    ],
)
def test_invalid_lookup(change):
    with pytest.raises(ValidationError):
        MomentQuoteRequest(**{"phrase": "E17", **change})


def test_vtt_matches_within_a_cue_only(kb):
    path = kb.root.parent / "item.vtt"
    path.write_text(
        "WEBVTT\n\n00:00.500 --> 00:01.300\nCheck\n<b>the light</b>\n\n"
        "00:01.300 --> 00:01.900\nbefore use\n",
        encoding="utf8",
    )
    kb.ingest(OWNER, path, "training")
    [hit] = _find(kb, "check the light")["hits"]
    assert hit["quote"] == "Check\nthe light"
    assert (hit["start"], hit["end"]) == (0.5, 1.3)
    assert not _find(kb, "light before")["hits"]


@pytest.mark.parametrize(
    "alignment", [None, "bad", [None], [{"text": 3}], [{"text": "one", "start": 0, "end": 0}]]
)
def test_malformed_alignment_falls_back_to_utterance(alignment):
    assert not moment_quotes._words({"text": "one", "start": 0, "end": 1, "words": alignment})


def test_external_cue_split_inside_identifier(kb):
    _subtitle(kb, "文" * 997 + "E170继续")
    _subtitle(kb, "文" * 878 + "X-E17继续" + "文" * 200, source="p.srt")
    assert not _find(kb, "E17")["hits"]
    assert _find(kb, "E170")["hits"]
