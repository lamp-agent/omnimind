"""The CPU smoke test only runs when a local, public checkpoint is supplied."""

import io
import os

import numpy as np
import pytest
from PIL import Image

from omnimind.gemma import DIMENSION, GemmaEncoder, _fingerprint, _prepare
from omnimind.types import Segment


def _frame(color: str, size=(64, 64)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, "PNG")
    return buffer.getvalue()


def _tone(freq: int = 440) -> np.ndarray:
    t = np.arange(16000, dtype=np.float32) / 16000
    return np.sin(2 * np.pi * freq * t)


def test_local_snapshot_required(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIMIND_GEMMA_PATH", raising=False)
    with pytest.raises(ValueError, match="OMNIMIND_GEMMA_PATH"):
        GemmaEncoder()
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="missing"):
        GemmaEncoder()


def test_model_identity_and_lazy_load(monkeypatch, tmp_path):
    for name in (
        "config.json",
        "processor_config.json",
        "tokenizer.json",
        "tokenizer_config.json",
        "model.safetensors",
    ):
        (tmp_path / name).write_bytes(b"fixture")
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_GEMMA_DEVICE", "cpu")
    first = GemmaEncoder()
    assert first.encode([]).shape == (0, DIMENSION)
    assert first.encode([]).dtype == np.float32
    assert first.name.endswith(_fingerprint(tmp_path))
    (tmp_path / "tokenizer.json").write_bytes(b"new tokenizer")
    assert GemmaEncoder().name != first.name
    monkeypatch.setenv("OMNIMIND_GEMMA_BATCH_SIZE", "0")
    with pytest.raises(ValueError, match="BATCH_SIZE"):
        GemmaEncoder()
    monkeypatch.setenv("OMNIMIND_GEMMA_DEVICE", "unknown")
    with pytest.raises(ValueError, match="DEVICE"):
        GemmaEncoder()


def test_grouped_inputs_preserve_order():
    from types import SimpleNamespace

    # Exercise grouping without a transformer installation or a model.
    encoder = GemmaEncoder.__new__(GemmaEncoder)
    encoder._batch_size = 3
    encoder._processor = SimpleNamespace(tokenizer=None)
    calls = []

    def fake_infer(batch):
        labels = batch["text"]
        if isinstance(labels, str):
            labels = [labels]
        calls.append(len(labels))
        if "images" in batch and len(labels) > 1:
            assert len(batch["images"]) == len(labels)
            assert all(len(images) == 1 for images in batch["images"])
        return np.array([[int(t[-1])] for t in labels])

    encoder._infer = fake_infer
    inputs = [
        Segment(text="doc 0"),
        Segment(text="image 1", image=_frame("red")),
        Segment(text="a long document 2"),
        Segment(text="blue 3", image=_frame("blue")),
        Segment(text="photograph 4", image=_frame("red")),
        Segment(text="still 5", image=_frame("blue")),
    ]
    result = np.empty((6, 1))
    encoder._encode_group(inputs, [0, 2], result, images=False)
    encoder._encode_group(inputs, [1, 3, 4, 5], result, images=True)
    assert calls == [2, 3, 1]
    np.testing.assert_array_equal(result[:, 0], np.arange(6))


def test_query_and_document_conditioning():
    query = Segment(text="海边的鲸鱼", meta={"is_query": True})
    assert _prepare(query, None) == {"text": "task: search result | query: 海边的鲸鱼"}
    doc = Segment(text="A document referring to <|image|> and <|audio|>.")
    text = _prepare(doc, None)["text"]
    assert text.startswith("title: none | text:")
    assert "<|image|>" not in text and "<|audio|>" not in text
    image = _prepare(Segment(image=_frame("red")), None)
    assert image["text"] == "<|image|>"
    assert image["images"].mode == "RGB"


def test_raw_frames_and_audio_are_joint_inputs():
    frames = (_frame("red"), _frame("blue", (32, 32)))
    segment = Segment(
        modality="video", frames=frames, image=_frame("white"), audio=_tone(), text="hello"
    )
    inputs = _prepare(segment, None)
    assert "images" not in inputs
    assert inputs["text"] == "<|video|> <|audio|> title: none | text: hello"
    assert inputs["videos"].shape == (2, 64, 64, 3)
    assert inputs["videos"][0, 0, 0].tolist() == [255, 0, 0]
    assert inputs["videos"][1, 0, 0].tolist() == [0, 0, 255]
    assert inputs["videos_kwargs"]["do_sample_frames"] is False
    assert inputs["audio_kwargs"]["sampling_rate"] == 16000
    np.testing.assert_array_equal(inputs["audio"], segment.audio)
    assert len(_prepare(Segment(audio=np.zeros(25)), None)["audio"]) == 1600


@pytest.mark.parametrize(
    "example",
    [
        Segment(),
        Segment(audio=np.zeros((8, 2))),
        Segment(audio=np.array([float("nan")])),
        Segment(audio=np.zeros(0)),
        Segment(audio=np.zeros(16000 * 31)),
        Segment(frames=(_frame("red"),) * 33),
    ],
)
def test_reject_invalid_inputs(example):
    with pytest.raises(ValueError):
        _prepare(example, None)


@pytest.mark.skipif(
    not os.environ.get("OMNIMIND_GEMMA_TEST_PATH"), reason="No local Gemma snapshot selected"
)
def test_real_gemma_all_modalities(monkeypatch):
    """Run with a local snapshot. No network requests and no paid providers."""
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", os.environ["OMNIMIND_GEMMA_TEST_PATH"])
    monkeypatch.setenv("OMNIMIND_GEMMA_BATCH_SIZE", "2")
    encoder = GemmaEncoder()
    red, blue = _frame("red"), _frame("blue")
    clips = [
        Segment(text="A solid red image", meta={"is_query": True}),
        Segment(modality="image", image=red),
        Segment(modality="image", image=blue),
        Segment(modality="audio", audio=_tone()),
        Segment(modality="video", frames=(red, blue), audio=_tone()),
        Segment(modality="video", frames=(red, blue)),
        Segment(text="如何预约火车票？", meta={"is_query": True}),
        Segment(text="在线申请列车座位，购买铁路客票。"),
        Segment(text="苹果派的配方里有糖、黄油和面粉。"),
        Segment(text="纯红色的正方形", meta={"is_query": True}),
        Segment(text="纯蓝色的正方形", meta={"is_query": True}),
        # A partial final shot can have a single frame and a sub-window waveform.
        Segment(modality="video", frames=(red,), audio=np.zeros(20, dtype=np.float32)),
    ]
    result = encoder.encode(clips)
    assert result.shape == (len(clips), DIMENSION)
    assert result.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(result, axis=1), 1, atol=1e-5)
    assert result[0] @ result[1] > result[0] @ result[2]
    assert result[6] @ result[7] > result[6] @ result[8]
    assert result[9] @ result[1] > result[9] @ result[2]
    assert result[10] @ result[2] > result[10] @ result[1]
    assert float(result[4] @ result[5]) < 0.99999
    np.testing.assert_allclose(result[0] @ encoder.encode(clips[:1])[0], 1, atol=1e-4)
    np.testing.assert_allclose(result[1] @ encoder.encode(clips[1:2])[0], 1, atol=1e-3)
