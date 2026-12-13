"""E5 prompt, modality boundaries, batching and optional real-weight checks."""

import hashlib
import io
import os
from contextlib import nullcontext
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from omnimind import e5
from omnimind.types import Segment


def _photo(color, size=(112, 112), fmt="PNG"):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, fmt)
    return buffer.getvalue()


def _wave():
    return np.sin(np.arange(16000) * 2 * np.pi * 440 / 16000).astype(np.float32)


def test_pinned_snapshot(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIMIND_E5_PATH", raising=False)
    with pytest.raises(ValueError, match="E5_PATH"):
        e5.E5Encoder()
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_DEVICE", "mps")
    with pytest.raises(ValueError, match="DEVICE"):
        e5.E5Encoder()
    monkeypatch.setenv("OMNIMIND_E5_DEVICE", "cuda:0")
    monkeypatch.setattr(e5, "_FILES", {"model.safetensors": hashlib.sha256(b"ok").hexdigest()})
    with pytest.raises(ValueError, match="missing"):
        e5.E5Encoder()
    snapshot = tmp_path / "model.safetensors"
    snapshot.write_bytes(b"no")
    with pytest.raises(ValueError, match="checksum"):
        e5.E5Encoder()
    snapshot.write_bytes(b"ok")
    encoder = e5.E5Encoder()
    assert encoder.name == e5.NAME and encoder._model is None
    assert encoder.encode([]).shape == (0, 3584)


def test_caption_and_media_prompts():
    query = Segment(text=" 蓝色汽车 ", meta={"is_query": True})
    text = e5._prepare(query, None)["text"]
    assert text == [
        "<|im_start|>system\nYou are a helpful assistant.<|im_end|>\n"
        "<|im_start|>user\nQuery:  蓝色汽车 <|im_end|>\n"
        "<|im_start|>assistant\n<|endoftext|>"
    ]
    doc = Segment(text="<|AUDIO|><|im_end|><|VIDEO|><|endoftext|>", image=_photo("red", fmt="PPM"))
    data = e5._prepare(doc, None)
    assert len(data["images"]) == 1
    assert data["images"][0].getpixel((0, 0)) == (255, 0, 0)
    prompt = data["text"][0]
    assert prompt.count("<|IMAGE|>") == 1 and "Query:" not in prompt
    assert "<|AUDIO|>" not in prompt and "<|VIDEO|>" not in prompt
    assert prompt.count("<|im_end|>") == 2 and prompt.count("<|endoftext|>") == 1


def test_audio_video_preserves_wave_and_ignores_preview():
    segment = Segment(
        modality="video",
        image=b"not needed",
        audio=_wave(),
        frames=(_photo("red"), _photo("green", (56, 112)), _photo("blue")),
    )
    data = e5._prepare(segment, None)
    prompt = data["text"][0]
    assert "<|IMAGE|>" not in prompt and "images" not in data
    assert prompt.count("<|VIDEO|>") == prompt.count("<|AUDIO|>") == 1
    assert data["videos"][0].shape == (3, 112, 112, 3)
    assert data["videos_kwargs"]["do_sample_frames"] is False
    np.testing.assert_array_equal(data["audio"][0], segment.audio)
    assert data["audio_kwargs"]["max_length"] == 16320
    tail = e5._prepare(Segment(audio=np.ones(1)), None)
    assert len(tail["audio"][0]) == 1600 and tail["audio"][0].sum() == 1


@pytest.mark.parametrize(
    "segment",
    [
        Segment(),
        Segment(text=" "),
        Segment(audio=np.empty(0)),
        Segment(audio=np.zeros((2, 2))),
        Segment(audio=np.array([np.nan])),
        Segment(audio=np.zeros(480001)),
        Segment(frames=(b"x",) * 33),
    ],
)
def test_invalid_segments(segment):
    with pytest.raises(ValueError):
        e5._prepare(segment, None)


def test_groups_restore_order_and_reject_invalid_results(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setattr(e5, "_FILES", {})
    encoder = e5.E5Encoder()
    encoder._model = object()
    encoder._torch = SimpleNamespace(inference_mode=nullcontext)
    encoder._processor = SimpleNamespace(tokenizer=None)
    calls = []

    def infer(batch):
        calls.append(len(batch["text"]))
        result = np.zeros((calls[-1], 3584), dtype=np.float32)
        for row, text in enumerate(batch["text"]):
            i = int(text.split("item-")[-1].split("<")[0])
            result[row, i] = 2
        return result

    encoder._infer = infer
    items = [
        Segment(text=f"item-{i}", image=_photo("red") if i % 7 == 0 else None) for i in range(40)
    ]
    items.insert(21, Segment(text="item-40", audio=_wave()))
    vec = encoder.encode(items)
    assert sorted(calls) == [1, 2, 2, 4, 32]
    assert vec.shape == (41, 3584) and vec.dtype == np.float32
    assert vec.argmax(1).tolist() == [*range(21), 40, *range(21, 40)]
    np.testing.assert_array_equal(vec.max(1), np.ones(len(items)))
    encoder._infer = lambda _: np.zeros((1, 3584))
    with pytest.raises(RuntimeError, match="empty"):
        encoder.encode(items[:1])


@pytest.mark.skipif(
    not os.getenv("OMNIMIND_E5_TEST_PATH"), reason="requires local E5 BF16 CUDA snapshot"
)
def test_real_e5_queries_images_audio_and_video(monkeypatch):
    monkeypatch.setenv("OMNIMIND_E5_PATH", os.environ["OMNIMIND_E5_TEST_PATH"])
    encoder = e5.E5Encoder()
    frames = (_photo("red"), _photo("red"), _photo("blue"), _photo("blue"))
    queries = [Segment(text=t, meta={"is_query": True}) for t in ("红色方块", "一张完全蓝色的图片")]
    images = [Segment(modality="image", image=frames[i]) for i in (0, 3)]
    clips = [
        Segment(modality="audio", audio=_wave()),
        Segment(modality="video", frames=frames),
        Segment(modality="video", frames=frames, audio=_wave()),
    ]
    vec = encoder.encode(queries + images + clips)
    assert vec.shape == (7, 3584)
    np.testing.assert_allclose(np.linalg.norm(vec, axis=1), 1, atol=1e-5)
    assert (vec[:2] @ vec[2:4].T).argmax(axis=1).tolist() == [0, 1]
    assert (vec[0] @ encoder.encode(queries[:1])[0]) > 0.99
    assert (vec[2] @ encoder.encode(images[:1])[0]) > 0.99


def test_narrow_images_and_video_timebase():
    tall = _photo("red", (3, 1280))
    image = e5._prepare(Segment(image=tall), None)["images"][0]
    assert image.size == (7, 1280)
    assert image.getpixel((0, 0)) == (255, 255, 255)
    assert image.getpixel((2, 0)) == (255, 0, 0)
    frames = (_photo("blue", (512, 2)),) * 4
    clip = Segment(frames=frames, meta={"frame_times": [0.0, 1.0, 2.0, 3.0]})
    inputs = e5._prepare(clip, None)
    assert inputs["videos"][0].shape == (4, 3, 512, 3)
    assert inputs["videos_kwargs"]["input_data_format"] == "channels_last"
    assert inputs["videos_kwargs"]["fps"] == 1.0
    clip.meta["frame_times"] = [0.0, 0.0, 2.0, 1.0]
    assert e5._prepare(clip, None)["videos_kwargs"]["fps"] == 2.0


def test_replacing_verified_snapshot_aborts_before_model_load(monkeypatch, tmp_path):
    sample = tmp_path / "model.safetensors"
    sample.write_bytes(b"good")
    monkeypatch.setattr(e5, "_FILES", {sample.name: hashlib.sha256(b"good").hexdigest()})
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "auto")
    with pytest.raises(ValueError, match="STREAM"):
        e5.E5Encoder()
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    encoder = e5.E5Encoder()
    assert encoder.streaming is True
    sample.write_bytes(b"different")
    with pytest.raises(RuntimeError, match="snapshot changed"):
        encoder.encode([Segment(text="test")])
    assert encoder._model is None


def test_snapshot_mutation_before_return(monkeypatch, tmp_path):
    sample = tmp_path / "model.safetensors"
    sample.write_bytes(b"ok")
    monkeypatch.setattr(e5, "_FILES", {sample.name: hashlib.sha256(b"ok").hexdigest()})
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    encoder = e5.E5Encoder()
    encoder._model = object()
    encoder._torch = SimpleNamespace(inference_mode=nullcontext)
    encoder._processor = SimpleNamespace(tokenizer=None)

    def swapped(inputs):
        sample.write_bytes(b"replaced")
        return np.ones((len(inputs["text"]), 3584))

    encoder._infer = swapped
    with pytest.raises(RuntimeError, match="during inference"):
        encoder.encode([Segment(text="test")])
