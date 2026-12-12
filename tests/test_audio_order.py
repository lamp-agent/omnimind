"""Regression tests for exact sound fusion and incremental waveform alignment."""

from __future__ import annotations

import av
import numpy as np
import pytest

from omnimind import media
from omnimind.audio_index import SoundIndex
from omnimind.core import KnowledgeBase
from omnimind.types import Principal, Segment

WRITER = Principal("unit", frozenset({"bench"}), write=True)


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.delenv("OMNIMIND_TRANSLATION_PATH", raising=False)


class _NoEnrichment:
    name = "pass-through"

    def enrich(self, batch):
        return batch


class _Probe:
    """A unit query [1, 0] scores each fixture vector by its first coordinate."""

    dimension = 2

    def __init__(self, channel=0):
        self.channel = channel
        self.name = f"test-probe-{channel}"
        self.waveforms = []

    def encode(self, batch):
        vectors = []
        for item in batch:
            x = 1.0
            if item.audio is not None:
                self.waveforms.append(item.audio.copy())
                x = float(item.audio[self.channel])
            vectors.append([x, np.sqrt(1 - x * x)])
        return np.asarray(vectors, dtype="<f4")


def _library(path):
    return KnowledgeBase(path, encoder=_Probe(), enricher=_NoEnrichment())


def test_dense_top_one_does_not_depend_on_requested_limit(tmp_path, monkeypatch):
    """The best joint match ranks 61st in each individual model."""
    pairs = [(0.8, 0.01)] * 60 + [(0.01, 0.8)] * 60 + [(0.79, 0.79)]

    def segments(_path):
        for i, pair in enumerate(pairs):
            yield Segment(
                modality="audio", audio=np.array(pair, dtype=np.float32), start=i, end=i + 1
            )

    monkeypatch.setattr(media, "extract", segments)
    source = tmp_path / "vectors.wav"
    source.write_bytes(b"synthetic windows")
    kb = _library(tmp_path / "library")
    kb.sound = SoundIndex(encoder=_Probe(1), mode="hybrid")
    kb.ingest(WRITER, source, "bench")
    for limit in (13, 1):
        winner = kb.search(WRITER, "sound", modalities=["audio"], mode="dense", limit=limit)[0]
        assert winner["pos"] == 120
        assert winner["score"] == pytest.approx(0.79)


def _short_soundtrack(path):
    """Four seconds of constant video with only one second of PCM audio."""
    rate = 16_000
    with av.open(str(path), mode="w") as output:
        video = output.add_stream("ffv1", rate=1)
        video.codec_context.width = video.codec_context.height = 64
        video.codec_context.pix_fmt = "yuv420p"
        audio = output.add_stream("pcm_s16le", rate=rate)
        audio.codec_context.layout = "mono"
        for second in range(4):
            frame = av.VideoFrame.from_ndarray(np.zeros((64, 64, 3), dtype=np.uint8), "rgb24")
            frame.pts = second
            output.mux(video.encode(frame))
            if second == 0:
                tone = 4096 * np.sin(2 * np.pi * 440 * np.arange(rate) / rate)
                samples = av.AudioFrame.from_ndarray(
                    tone.astype(np.int16)[None, :], format="s16", layout="mono"
                )
                samples.sample_rate = rate
                samples.pts = 0
                output.mux(audio.encode(samples))
        output.mux(audio.encode(None))
        output.mux(video.encode(None))


def test_incremental_video_matches_ingest_when_soundtrack_ends_early(tmp_path):
    source = tmp_path / "short.mkv"
    _short_soundtrack(source)
    direct = _library(tmp_path / "direct")
    original = _Probe(1)
    direct.sound = SoundIndex(encoder=original, mode="hybrid")
    direct.ingest(WRITER, source, "bench")

    incremental = _library(tmp_path / "incremental")
    incremental.ingest(WRITER, source, "bench")
    rebuilt = _Probe(1)
    incremental.sound = SoundIndex(encoder=rebuilt, mode="hybrid")
    assert incremental.sound.fill(incremental, WRITER)["indexed"] == 1
    assert len(original.waveforms) == len(rebuilt.waveforms) == 1
    assert np.any(original.waveforms[0])
    np.testing.assert_array_equal(rebuilt.waveforms[0], original.waveforms[0])
