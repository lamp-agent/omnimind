"""The offline CLAP smoke test uses a local checkpoint only when supplied."""

import os
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind.clap import _FILES, ClapEncoder, _parts
from omnimind.types import Segment


@pytest.fixture
def snapshot(monkeypatch, tmp_path):
    for name in (*_FILES, "model.safetensors"):
        (tmp_path / name).write_bytes(b"fixture")
    monkeypatch.setenv("OMNIMIND_CLAP_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_CLAP_DEVICE", "cpu")
    monkeypatch.setenv("OMNIMIND_CLAP_BATCH_SIZE", "2")
    return tmp_path


def test_clap_local_snapshot_required(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIMIND_CLAP_PATH", raising=False)
    with pytest.raises(ValueError, match="OMNIMIND_CLAP_PATH"):
        ClapEncoder()
    monkeypatch.setenv("OMNIMIND_CLAP_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="missing"):
        ClapEncoder()
    for name in (*_FILES, "pytorch_model.bin"):
        (tmp_path / name).write_bytes(b"unknown binary")
    with pytest.raises(ValueError, match="SHA256"):
        ClapEncoder()


def test_clap_identity_tracks_snapshot(snapshot, monkeypatch):
    first = ClapEncoder().name
    (snapshot / "pytorch_model.bin").write_bytes(b"ignored when safetensors exists")
    monkeypatch.setenv("OMNIMIND_CLAP_DEVICE", "cuda:0")
    assert ClapEncoder().name == first
    (snapshot / "preprocessor_config.json").write_bytes(b"changed")
    second = ClapEncoder().name
    assert second != first
    (snapshot / "model.safetensors").write_bytes(b"new")
    assert ClapEncoder().name != second
    monkeypatch.setenv("OMNIMIND_CLAP_BATCH_SIZE", "9")
    with pytest.raises(ValueError, match="BATCH_SIZE"):
        ClapEncoder()
    monkeypatch.setenv("OMNIMIND_CLAP_DEVICE", "other")
    with pytest.raises(ValueError, match="DEVICE"):
        ClapEncoder()


def test_clap_missing_sound_has_no_embedding(snapshot):
    encoder = ClapEncoder()
    assert encoder.encode([]).shape == (0, 512)
    segments = [
        Segment(),
        Segment(text=" "),
        Segment(text="caption", image=b"photo"),
        Segment(modality="audio", text="transcript"),
        Segment(modality="video", text="subtitles"),
        Segment(frames=(b"frame",), text="caption"),
        Segment(audio=np.array([]), text="transcript"),
        Segment(audio=np.zeros(16000), text="transcript"),
    ]
    matrix = encoder.encode(segments)
    assert matrix.dtype == np.float32
    np.testing.assert_array_equal(matrix, np.zeros((len(segments), 512)))
    assert encoder._model is None


@pytest.mark.parametrize("audio", [np.ones((2, 100)), np.array([np.nan]), np.ones(480001)])
def test_clap_bad_audio(audio):
    with pytest.raises(ValueError):
        _parts([Segment(audio=audio)])


def test_clap_mixed_inputs_and_deterministic_long_audio(snapshot):
    encoder = ClapEncoder()
    encoder._torch = SimpleNamespace(inference_mode=nullcontext)
    encoder._load = lambda: None
    calls = []

    class Features:
        def __init__(self, ids):
            self.ids = ids

        def float(self):
            return self

        def cpu(self):
            return self

        def numpy(self):
            return np.eye(512, dtype=np.float32)[self.ids]

    def sound(rows):
        calls.append([len(row) for row in rows])
        return Features([int(row[0]) for row in rows])

    def text(rows):
        assert rows == ["a waterfall"]
        return Features([0])

    encoder._sound, encoder._text = sound, text
    waveform = np.concatenate([np.ones(160000), 2 * np.ones(80000)])
    matrix = encoder.encode(
        [
            Segment(modality="video", audio=waveform, frames=(b"rgb",), text="ignore"),
            Segment(text="a waterfall", meta={"is_query": True}),
            Segment(modality="image", image=b"rgb"),
            Segment(audio=np.ones(200)),
        ]
    )
    assert calls == [[160000, 80000], [200]]
    np.testing.assert_allclose(matrix[0, :3], np.array([0, 2, 1]) / np.sqrt(5))
    assert matrix[1, 0] == matrix[3, 1] == 1
    assert not matrix[2].any()


@pytest.mark.skipif(not os.getenv("OMNIMIND_CLAP_TEST_PATH"), reason="Requires local CLAP weights")
def test_clap_real_checkpoint(monkeypatch):
    monkeypatch.setenv("OMNIMIND_CLAP_PATH", os.environ["OMNIMIND_CLAP_TEST_PATH"])
    monkeypatch.setenv("OMNIMIND_CLAP_BATCH_SIZE", "2")
    encoder = ClapEncoder()
    tone = np.sin(2 * np.pi * 440 * np.arange(32000, dtype=np.float32) / 16000)
    noise = np.random.default_rng(17).normal(scale=0.2, size=32000).astype(np.float32)
    inputs = [
        Segment(text="the sound of a dog barking"),
        Segment(modality="audio", audio=tone),
        Segment(modality="video", audio=tone, frames=(b"ignored",), text="ignored"),
        Segment(audio=noise),
        Segment(modality="image", image=b"ignored"),
        Segment(text="a pure sine tone"),
        Segment(text="loud white noise"),
    ]
    matrix = encoder.encode(inputs)
    assert matrix.shape == (7, encoder.dimension)
    assert matrix.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), [1, 1, 1, 1, 0, 1, 1], atol=1e-5)
    assert matrix[1] @ matrix[2] > 0.99999
    assert matrix[1] @ matrix[3] < 0.99
    assert matrix[5] @ matrix[1] > matrix[5] @ matrix[3]
    assert matrix[6] @ matrix[3] > matrix[6] @ matrix[1]
    assert matrix[3] @ encoder.encode([inputs[3]])[0] > 0.9999
