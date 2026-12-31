"""Source-interval diagnostics with tiny synthetic samples and no speech model."""

from __future__ import annotations

import json
import sys
import wave
from io import BytesIO

import av
import numpy as np
import pytest

from benchmarks import moment_quotes as quotes
from benchmarks import speech_timeline as timeline
from benchmarks.speech_timeline import RATE, Span


def _flac(samples, rate=RATE):
    output = BytesIO()
    layout = "mono" if samples.shape[0] == 1 else "stereo"
    with av.open(output, mode="w", format="flac") as container:
        stream = container.add_stream("flac", rate=rate)
        stream.codec_context.layout = layout
        stream.codec_context.format = "s16"
        stream.codec_context.thread_count = 1
        frame = av.AudioFrame.from_ndarray(samples, format="s16p", layout=layout)
        frame.sample_rate = rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode():
            container.mux(packet)
    return output.getvalue()


def test_flac_preserves_samples_and_refuses_resampling_or_downmixing():
    samples = np.tile(np.array([[-32768, -48, 0, 123, 32767]], dtype=np.int16), (1, 512))
    assert timeline._pcm(_flac(samples)) == samples.astype("<i2").tobytes()
    for bad in (_flac(samples, 8000), _flac(np.vstack([samples, samples])), b""):
        with pytest.raises(ValueError):
            timeline._pcm(bad)


@pytest.fixture
def synthetic(monkeypatch):
    recordings = [
        (bytes([n + 1, 0]) * (n + 1), f"synthetic sample number {n} starts here {n}")
        for n in range(73)
    ]
    cases = quotes._speech_cases([text for _, text in recordings])
    checksum = quotes._digest(
        {"protocol": quotes.PROTOCOL, "corpus": quotes.CORPUS, "cases": [vars(c) for c in cases]}
    )
    monkeypatch.setattr(quotes, "_speech", lambda corpus: recordings)
    monkeypatch.setitem(quotes.CHECKSUMS, "speech", checksum)
    monkeypatch.setattr(
        timeline,
        "EXPECTED_MANIFEST",
        "86d352bb1f9391e19d27687cffcf27dd3a3b66e9e8053c60a8679210080d97a0",
    )
    monkeypatch.setattr(timeline, "_pcm", lambda data: data)
    return recordings


def test_sample_boundaries_groups_and_pcm_fingerprint(tmp_path, synthetic):
    cases, tracks, truth, digest = timeline._prepare(tmp_path, tmp_path)
    assert len(cases) == 146 and len(tracks) == 9 and len(truth) == 73
    gap = bytes(2 * 12000)
    for i, (path, samples) in enumerate(tracks):
        intervals = [s for s in truth if s.track == i]
        assert len(intervals) == (8 if i < 8 else 9)
        with wave.open(str(path), "rb") as source:
            assert source.getparams()[:4] == (1, 2, 16000, samples)
            pcm = source.readframes(samples)
        previous = 0
        for j, span in enumerate(intervals):
            assert pcm[2 * previous : 2 * span.start] == gap
            assert pcm[2 * span.start : 2 * span.end] == synthetic[i * 8 + j][0]
            previous = span.end
        assert pcm[2 * previous :] == gap
    assert digest == timeline.EXPECTED_MANIFEST
    assert timeline._prepare(tmp_path, tmp_path)[-1] == digest
    synthetic[0] = (b"\x02\x00", synthetic[0][1])
    with pytest.raises(ValueError, match="manifest"):
        timeline._prepare(tmp_path, tmp_path)
    synthetic[0] = (b"\x02\x00", "replacement probe")
    with pytest.raises(ValueError, match="diagnostic"):
        timeline._prepare(tmp_path, tmp_path)


def test_correct_document_does_not_imply_correct_time():
    target = Span(1, RATE, 2 * RATE)
    wrong_time = Span(1, 0, RATE)
    wrong_doc = Span(0, RATE, 2 * RATE)
    at_start = Span(1, 0, 2 * RATE)
    at_end = Span(1, RATE, 3 * RATE)
    probes = [quotes.Case("positive", 0)] * 6 + [quotes.Case("negative", None)] * 2
    predictions = [
        ([wrong_time, target], True),
        ([wrong_doc], False),
        ([at_start], False),
        ([at_end], False),
        ([target], False),
        ([], False),
        ([], False),
        ([target], False),
    ]
    metrics = timeline._score(probes, [target], predictions)
    assert metrics == {
        "positives": 6,
        "negatives": 2,
        "truncated": 1,
        "positive_empty": 1,
        "negative_empty": 1,
        "correct_document_at_1": 4,
        "correct_document_at_5": 4,
        "midpoint_at_1": 2,
        "midpoint_at_5": 3,
        "contained_at_1": 1,
        "contained_at_5": 2,
        "wrong_document_at_1": 1,
        "wrong_time_at_1": 2,
        "positive_sets_with_other_source": 1,
        "positive_sets_with_wrong_time": 2,
        "median_first_correct_seconds": 1.5,
    }


class _Library:
    def __init__(self):
        self.reads = []
        self.row = dict(
            id="e1",
            document_id="first",
            version=2,
            collection=timeline.COLLECTION,
            modality="audio",
            start=0,
            end=2,
            text="only here",
            is_current=True,
            meta={"utterances": [{"start": 0.5, "end": 1.5, "text": "only here"}]},
        )

    def evidence(self, who, eid):
        assert who == timeline.READER and not who.write and who.subject != timeline.WRITER.subject
        self.reads.append(eid)
        return self.row

    def search(self, who, phrase, **options):
        assert who == timeline.READER and options["limit"] == 6
        return [self.row] * 6


def test_checks_even_overflow_and_unanswerable_citations(monkeypatch):
    kb = _Library()
    docs = {"first": (0, 2, RATE * 2), "other": (1, 2, RATE * 2)}
    hits, truncated = timeline._fetch(kb, docs, "probe", "lexical")
    assert len(hits) == 5 and len(kb.reads) == 6 and truncated
    row = dict(
        kb.row,
        channel="speech",
        evidence_id="e1",
        start=0.5,
        end=1.5,
        quote="only",
        normalized=False,
    )
    assert timeline._verify(kb, docs, row, "words") == Span(0, RATE // 2, RATE * 3 // 2)
    for change in (
        {"version": 3},
        {"document_id": "other"},
        {"collection": "private"},
        {"end": 3},
        {"start": 0.25},
        {"quote": "unrelated"},
        {"channel": "subtitle"},
    ):
        monkeypatch.setattr(
            timeline,
            "locate_quotes",
            lambda *a, delta=change: {"hits": [{**row, **delta}], "truncated": False},
        )
        with pytest.raises(ValueError, match="Invalid"):
            timeline._fetch(kb, docs, "absent", "literal")


def test_output_is_exclusive(tmp_path, monkeypatch):
    output = tmp_path / "nested" / "metrics.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["timeline", "--speech-corpus", "sample", "--model", "local", "--output", str(output)],
    )
    report = {"protocol": timeline.PROTOCOL}
    monkeypatch.setattr(timeline, "run", lambda *args: report)
    timeline.main()
    assert json.loads(output.read_text(encoding="utf8")) == report
    monkeypatch.setattr(timeline, "run", lambda *args: pytest.fail("unexpected model run"))
    with pytest.raises(SystemExit):
        timeline.main()
