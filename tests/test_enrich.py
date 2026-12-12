"""The default suite needs no model weights, accelerated hardware or network access."""

import io
import json
import os
import wave
from pathlib import Path
from types import SimpleNamespace

import httpx
import numpy as np
import pytest
from PIL import Image

from omnimind.enrich import Enricher
from omnimind.types import Segment


@pytest.fixture(autouse=True)
def clear_config(monkeypatch):
    for key in ("OCR", "ASR_MODEL", "ASR_LANGUAGE", "VLM_URL", "VLM_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)


def png():
    buf = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buf, "PNG")
    return buf.getvalue()


def test_disabled_by_default():
    engine = Enricher()
    assert engine.name == "off"
    segment = Segment(text="hello", image=b"would not decode", meta={"source": "human"})
    assert engine.enrich([segment]) == [segment]
    assert engine.enrich([]) == []


def test_ocr_preserves_native_text_and_box_coordinates(monkeypatch):
    monkeypatch.setenv("OMNIMIND_OCR", "1")
    engine = Enricher()
    calls = []
    image = png()

    def reader(data):
        calls.append(data)
        box = [[-1, 0], [100, 0], [100, 50], [0, 50]]
        return [
            (box, "全模态 知识库", 0.99),
            (box, "Search 2026", np.float32(0.97)),
            (box, "Search 2026", 0.93),
            (box, "low score", 0.21),
            (box, "NaN", float("nan")),
        ], None

    engine._reader = reader
    page = Segment("全模态知识库", "pdf", page=4, image=image, meta={"page_title": "index"})
    frame = Segment(modality="video", start=20.0, image=image, meta={"frame_time": 21.0})
    result, other = engine.enrich([page, frame])
    assert calls == [image]
    assert result.text == "全模态知识库\nSearch 2026"
    assert result.meta["ocr_regions"][0]["quad"] == [[0, 0], [0.5, 0], [0.5, 0.5], [0, 0.5]]
    assert result.page == 4 and result.meta["page_title"] == "index"
    assert "ocr" not in page.meta
    assert other.text == "全模态 知识库\nSearch 2026"
    assert other.meta["frame_time"] == 21.0
    assert engine.enrich([result])[0].text == result.text
    assert calls == [image, image]  # never share content across batches
    json.dumps(result.meta, allow_nan=False)


def local_model(monkeypatch, tmp_path):
    for file in ("tokenizer.json", "model.bin", "config.json"):
        (tmp_path / file).write_bytes(b"placeholder")
    monkeypatch.setenv("OMNIMIND_ASR_MODEL", str(tmp_path))


def test_transcript_and_word_timestamps_are_absolute_and_bounded(monkeypatch, tmp_path):
    local_model(monkeypatch, tmp_path)
    monkeypatch.setenv("OMNIMIND_ASR_LANGUAGE", "zh")
    engine = Enricher()
    calls = []

    def transcribe(waveform, **kwargs):
        calls.append(kwargs)
        assert waveform.dtype == np.float32 and waveform.flags.c_contiguous
        records = [
            SimpleNamespace(
                text="你好",
                start=-0.1,
                end=1.97,
                words=[SimpleNamespace(word="你好", start=0.205, end=1.97)],
            ),
            SimpleNamespace(text="结束", start=2.0, end=3.0, words=[]),
        ]
        return iter(records), SimpleNamespace(language="zh")

    engine._listener = SimpleNamespace(transcribe=transcribe)
    media = Segment("你好", "video", start=5.0, end=6.0, audio=np.ones(32000))
    speech, silence = engine.enrich([media, Segment(audio=np.zeros(8000))])
    assert len(calls) == 1 and calls[0]["language"] == "zh"
    assert calls[0]["word_timestamps"] and calls[0]["vad_filter"]
    assert speech.text == speech.meta["transcript"] == "你好"
    assert speech.meta["utterances"] == [
        {
            "start": 5.0,
            "end": 6.0,
            "text": "你好",
            "words": [{"start": 5.205, "end": 6.0, "text": "你好"}],
        }
    ]
    assert speech.meta["language"] == "zh"
    assert "transcript" not in silence.meta
    with pytest.raises(ValueError, match="mono audio"):
        engine.enrich([Segment(audio=np.array([np.nan]))])
    json.dumps(speech.meta, allow_nan=False)


def test_asr_fingerprint_tracks_artifacts_not_paths(monkeypatch, tmp_path):
    local_model(monkeypatch, tmp_path)
    name = Enricher().name
    assert name == Enricher().name and str(tmp_path) not in name
    (tmp_path / "model.bin").write_bytes(b"new weights")
    assert Enricher().name != name
    (tmp_path / "tokenizer.json").unlink()
    with pytest.raises(ValueError, match="tokenizer.json"):
        Enricher()


@pytest.mark.parametrize(
    "url",
    [
        "https://example.org/chat/completions",
        "http://localhost:4000/",
        "http://127.0.0.1/chat/completions?query=1",
        "http://user@localhost/chat/completions",
        "",
    ],
)
def test_vlm_rejects_misconfiguration(monkeypatch, url):
    monkeypatch.setenv("OMNIMIND_VLM_MODEL", "vision")
    monkeypatch.setenv("OMNIMIND_VLM_URL", url)
    with pytest.raises(ValueError, match="VLM_URL"):
        Enricher()


@pytest.mark.parametrize("status", [200, 302, 502, "invalid", "oversized"])
def test_caption_stream_uses_loopback_and_fails_closed(monkeypatch, status):
    url = "http://127.0.0.1:8000/v1/chat/completions"
    monkeypatch.setenv("OMNIMIND_VLM_MODEL", "vision")
    monkeypatch.setenv("OMNIMIND_VLM_URL", url)
    engine = Enricher()

    def respond(request):
        assert request.method == "POST" and str(request.url) == url
        body = json.loads(request.content)
        assert body["model"] == "vision"
        content = body["messages"][0]["content"]
        assert content[-1]["image_url"]["url"].startswith("data:image/jpeg;base64,")
        assert b"private string" not in request.content
        if status == "invalid":
            return httpx.Response(200, json={"choices": []})
        if status == "oversized":
            return httpx.Response(200, content=b"!" * 270000)
        return httpx.Response(status, json={"choices": [{"message": {"content": "白色画面"}}]})

    def stream(method, endpoint, *, json, timeout, follow_redirects, trust_env):
        assert not follow_redirects and not trust_env
        client = httpx.Client(transport=httpx.MockTransport(respond))
        return client.stream(method, endpoint, json=json, timeout=timeout)

    monkeypatch.setattr(httpx, "stream", stream)
    segment = Segment(text="private string", modality="image", image=png())
    if status == 200:
        [result] = engine.enrich([segment])
        assert result.text == "private string\n白色画面"
        assert result.meta["caption"] == "白色画面"
    else:
        with pytest.raises(RuntimeError):
            engine.enrich([segment])


def test_actual_ocr_on_supplied_image(monkeypatch):
    fixture = os.getenv("OMNIMIND_TEST_OCR_IMAGE")
    if not fixture:
        pytest.skip("See docs/enrich.md for optional model checks")
    monkeypatch.setenv("OMNIMIND_OCR", "1")
    [page] = Enricher().enrich([Segment(image=Path(fixture).read_bytes(), modality="image")])
    assert os.environ["OMNIMIND_TEST_OCR_EXPECT"].casefold() in page.text.casefold()
    assert page.meta["ocr_regions"]


def test_actual_asr_on_supplied_audio(monkeypatch):
    fixture = os.getenv("OMNIMIND_TEST_ASR_AUDIO")
    if not fixture:
        pytest.skip("See docs/enrich.md for optional model checks")
    monkeypatch.setenv("OMNIMIND_ASR_MODEL", os.environ["OMNIMIND_TEST_ASR_MODEL"])
    monkeypatch.setenv("OMNIMIND_ASR_LANGUAGE", os.getenv("OMNIMIND_TEST_ASR_LANGUAGE", ""))
    with wave.open(fixture, "rb") as f:
        assert (f.getnchannels(), f.getframerate(), f.getsampwidth()) == (1, 16000, 2)
        audio = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2").astype(np.float32) / 32768
    [clip] = Enricher().enrich([Segment(audio=audio, modality="audio", start=11)])
    assert os.environ["OMNIMIND_TEST_ASR_EXPECT"].casefold() in clip.text.casefold()
    assert 11 <= clip.meta["utterances"][0]["start"] <= 11 + audio.size / 16000
    assert any(utterance["words"] for utterance in clip.meta["utterances"])


def test_video_cut_uses_shared_speech_context_but_assigns_each_word_once(tmp_path, monkeypatch):
    local_model(monkeypatch, tmp_path)
    engine = Enricher()
    sizes = []

    def transcribe(samples, **kwargs):
        sizes.append(len(samples))
        if len(samples) < 32000:
            return iter(()), None
        words = [
            SimpleNamespace(word=" Hello", start=0.5, end=1.1),
            SimpleNamespace(word=" world.", start=1.1, end=1.4),
        ]
        phrase = SimpleNamespace(text="Hello world.", start=0.5, end=1.4, words=words)
        return iter([phrase]), SimpleNamespace(language="en")

    engine._listener = SimpleNamespace(transcribe=transcribe)
    segments = [
        Segment(modality="video", start=t, end=t + 1, audio=np.ones(16000)) for t in (10, 11, 15)
    ]
    first, second, third = engine.enrich(segments)
    assert sizes == [32000, 16000]
    assert [first.text, second.text, third.text] == ["Hello", "world.", ""]
    assert first.meta["utterances"][0]["words"][0]["end"] == 11
    assert second.meta["utterances"][0]["words"][0]["start"] == 11.1
    assert second.meta["utterances"][0]["end"] == 11.4
    assert "utterances" not in third.meta


def test_sampled_video_text_survives_a_representative_frame_change(monkeypatch):
    monkeypatch.setenv("OMNIMIND_OCR", "frames")
    engine = Enricher()
    calls = []

    def reader(data):
        calls.append(data)
        return [{"text": data.decode(), "score": 0.99, "quad": [[0, 0], [1, 0], [1, 1], [0, 1]]}]

    monkeypatch.setattr(engine, "_read", reader)
    clip = Segment(
        modality="video",
        start=10,
        end=12,
        image=b"Overview",
        meta={"frame_times": [10, 10.5, 11, 11.5], "frame_time": 11},
        frames=(b"Overview", b"Invoice", b"Overview", b"Overview"),
    )
    [result] = engine.enrich([clip])
    assert result.text == "Overview\nInvoice"
    assert [r["time"] for r in result.meta["ocr_regions"]] == [10, 10.5, 11, 11.5]
    assert calls == [b"Overview", b"Invoice"]


def test_overlapping_audio_is_not_decoded_twice(tmp_path, monkeypatch):
    local_model(monkeypatch, tmp_path)
    engine = Enricher()

    def transcribe(samples, **kwargs):
        assert samples.shape == (24000,)
        assert np.all(samples[:16000] == 1)
        assert np.all(samples[16000:] == 2)
        words = [
            SimpleNamespace(word="Use", start=0.0, end=0.6),
            SimpleNamespace(word=" stereo", start=0.6, end=0.9),
            SimpleNamespace(word=" headphones", start=0.9, end=1.45),
        ]
        phrase = SimpleNamespace(text="Use stereo headphones", start=0.0, end=1.45, words=words)
        return iter([phrase]), SimpleNamespace(language="en")

    engine._listener = SimpleNamespace(transcribe=transcribe)
    first, second = engine.enrich(
        [
            Segment(modality="audio", start=1, end=2, audio=np.ones(16000)),
            Segment(modality="audio", start=1.5, end=2.5, audio=np.full(16000, 2)),
        ]
    )
    assert [first.text, second.text] == ["Use stereo", "stereo headphones"]
    assert first.meta["utterances"][0]["end"] == 2.0
    assert second.meta["utterances"][0]["words"][-1]["end"] == 2.45
