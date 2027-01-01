"""Small, offline checks of the timed Mandarin retrieval protocol."""

from __future__ import annotations

import struct
import wave

import pytest

from benchmarks import mandarin_data as data
from benchmarks import mandarin_timeline as run
from benchmarks.speech_timeline import COLLECTION, GAP, RATE, READER, Span
from omnimind.lexical import norm
from omnimind.storage import ReadingScope


def test_choose_central_unique_han_run_without_joining_across_punctuation():
    labels = ["零一二三四五六七八九", "列车抵达终点车站。", "快车，已经到站", "三四五六，七八九十"]
    probes = data._probes(labels)
    assert [(p.index, p.phrase) for p in probes] == [
        (0, "一二三四五六七八"),
        (1, "列车抵达终点车站"),
    ]
    for p in probes:
        assert p.phrase[:-1] == p.changed[:-1] and len(p.changed) == 8
        assert all(norm(p.changed) not in data._NON_HAN.sub("", norm(t)) for t in labels)
    assert not data._probes(["列车抵达终点车站", "列車抵達終點車站"])
    assert not data._probes(["一二三四五六七八", "一二三四，五六七八"])
    assert not data._probes(["一二三四" * 4])


def test_verify_the_source_before_parsing_any_audio(tmp_path):
    path = tmp_path / "test-00000-of-00001.parquet"
    path.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        data.prepare(tmp_path, "test", tmp_path)


def _wave(values, rate=RATE):
    data = struct.pack(f"<{len(values)}f", *values)
    fmt = struct.pack("<HHIIHH", 3, 1, rate, rate * 4, 4, 32)
    return (
        b"RIFF"
        + struct.pack("<I", 36 + len(data))
        + b"WAVEfmt "
        + struct.pack("<I", 16)
        + fmt
        + b"data"
        + struct.pack("<I", len(data))
        + data
    )


def test_float_pcm_preserves_samples_and_rejects_mismatched_audio(tmp_path):
    audio = _wave([-1, -0.25, 0, 0.5, 1])
    clip = data._pcm(audio, 5)
    assert struct.unpack("<5h", clip) == (-32768, -8192, 0, 16384, 32767)
    for invalid in (_wave([float("nan")] * 5), _wave([0] * 5, 8000), _wave([0] * 4)):
        with pytest.raises(ValueError):
            data._pcm(invalid, 5)
    tracks, truth, digests = data._tracks(iter([clip] * 10), 10, tmp_path)
    assert len(tracks) == len(set(digests)) == 2
    assert truth[8] == Span(1, GAP, GAP + 5)
    assert truth[9] == Span(1, GAP * 2 + 5, GAP * 2 + 10)
    with wave.open(str(tracks[1][0]), "rb") as f:
        assert f.readframes(f.getnframes()) == data.SILENCE + (clip + data.SILENCE) * 2


def test_cluster_pairing_keeps_questions_on_the_same_track_together():
    paired = run._paired([1, 1, 2], [0, 0, 1], [1, 1, 0])
    assert paired == dict(
        wins=2,
        losses=1,
        ties=0,
        tracks_with_queries=2,
        difference=0.33333333,
        track_bootstrap_95=[-1.0, 1.0],
    )
    with pytest.raises(ValueError):
        run._paired([1], [0], [1, 1])
    assert run._first([Span(0, 1, 9)], Span(0, 5, 10))
    assert not run._first([Span(0, 1, 9)], Span(0, 0, 5))
    assert not run._first([Span(1, 3, 5)], Span(0, 0, 5))


def test_check_every_quotation_in_the_same_read_scope(monkeypatch):
    phrase, original = "列车抵达终点车站", "列車抵達終點車站"
    docs = {"a": (0, 1, RATE * 2), "b": (1, 1, RATE * 2)}
    record = {
        "collection": COLLECTION,
        "version": 1,
        "modality": "audio",
        "document_id": "b",
        "start": 0.25,
        "end": 1.0,
    }
    hit = dict(record, evidence_id="abc", quote=original, channel="speech", normalized=True)
    calls = []

    class Library:
        def evidence(self, reader, eid):
            assert reader == calls[-1] and eid == "abc"
            return dict(
                record,
                id=eid,
                is_current=True,
                meta={"utterances": [dict(start=0, end=1, text=original)]},
            )

    def locate(kb, who, q):
        calls.append(who)
        return {"hits": [hit], "truncated": False}

    monkeypatch.setattr(run, "locate_quotes", locate)
    kb = Library()
    (spans, _), variant = run._fetch(kb, docs, phrase, "han", 0)
    assert spans == [Span(1, RATE // 4, RATE)] and variant
    assert isinstance(calls[-1], ReadingScope) and calls[-1].revisions == ("b",)
    with pytest.raises(ValueError, match="Excluded track"):
        run._fetch(kb, docs, phrase, "han", 1)
    with pytest.raises(ValueError, match="literal text"):
        run._fetch(kb, docs, phrase, "literal")
    assert calls[-1] == READER
    hit["normalized"] = False
    with pytest.raises(ValueError, match="script variant"):
        run._fetch(kb, docs, phrase, "han")
    hit["quote"] = phrase
    with pytest.raises(ValueError, match="timed quotation"):
        run._fetch(kb, docs, phrase, "han")
