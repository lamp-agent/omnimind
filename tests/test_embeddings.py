"""Exercise retrieval order, numeric behavior and the provider wire contract."""

from __future__ import annotations

import io
import wave
from email import policy
from email.parser import BytesParser
from urllib.parse import parse_qs

import av
import httpx
import numpy as np
import pytest
from PIL import Image, ImageDraw

from omnimind.embeddings import Encoder
from omnimind.types import Segment


@pytest.fixture(autouse=True)
def default_offline(monkeypatch):
    monkeypatch.delenv("OMNIMIND_ENCODER", raising=False)


def picture(color, right=None, size=64, fmt="PNG"):
    rendered = Image.new("RGB", (size, size), color)
    if right:
        ImageDraw.Draw(rendered).rectangle((size // 2, 0, size, size), fill=right)
    buf = io.BytesIO()
    rendered.save(buf, fmt)
    return buf.getvalue()


def tone(hz, phase=0.0):
    return (0.3 * np.sin(2 * np.pi * hz * np.arange(16000) / 16000 + phase)).astype("f")


def test_shared_space_reproducible_across_batches_and_restarts():
    batch = [
        Segment("星空 cloud"),
        Segment(modality="image", image=picture("black")),
        Segment(modality="audio", audio=tone(440)),
        Segment(modality="video", image=picture("navy"), audio=tone(880)),
        Segment(modality="pdf", image=picture("white"), text="实验记录"),
        Segment(text="!!!"),
    ]
    matrix = Encoder().encode(batch)
    assert matrix.shape == (len(batch), 1536)
    assert matrix.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(matrix, axis=1), 1, atol=1e-6)
    assert np.array_equal(matrix, Encoder().encode(batch[::-1])[::-1])
    assert Encoder().encode([]).shape == (0, matrix.shape[1])


def test_text_features_and_optional_enrichment():
    encoder = Encoder()
    documents = encoder.encode(
        [
            Segment("实验一：记录温度和湿度的变化"),
            Segment("备份文件夹位置", meta={"transcript": "hypergraph search"}),
            Segment("每周二早上九点开会"),
        ]
    )
    queries = encoder.encode([Segment("温度变化"), Segment("HYPERGRAPH SEARCH"), Segment("开会")])
    assert (queries @ documents.T).argmax(axis=1).tolist() == [0, 1, 2]


def test_layout_survives_resizing_and_compression():
    matrix = Encoder().encode(
        [
            Segment(image=picture("red", "blue", 128, "JPEG")),
            Segment(image=picture("blue", "red")),
            Segment(image=picture("red", "blue")),
        ]
    )
    assert matrix[0] @ matrix[2] > matrix[0] @ matrix[1] + 0.15


def test_bilingual_color_attributes_retrieve_without_captions():
    names = ["red", "lime", "navy", "white", "cyan", "gray", "black"]
    encoder = Encoder()
    documents = encoder.encode([Segment(image=picture(name)) for name in names])
    queries = encoder.encode(
        [Segment(q) for q in ["红色图片", "green", "蓝色", "white", "cyan", "灰色", "黑色"]]
    )
    assert (queries @ documents.T).argmax(axis=1).tolist() == list(range(len(names)))


@pytest.mark.parametrize("size", [(250, 150), (150, 250), (220, 220)])
def test_geometric_icon_search_handles_aspect_and_color_distractors(size):
    def symbol(kind: str):
        img = Image.new("RGB", size, "#1b1b1b")
        draw = ImageDraw.Draw(img)
        ink = "#f1f1f1"
        bounds = (24, 20, 116, 112)
        if kind in {"circle", "ring"}:
            draw.ellipse(bounds, ink)
            if kind == "ring":
                draw.ellipse((42, 38, 98, 94), "#1b1b1b")
        elif kind == "diamond":
            draw.polygon([(70, 20), (116, 66), (70, 112), (24, 66)], ink)
        elif kind == "oval":
            draw.ellipse((24, 30, 116, 79), ink)
        elif kind == "triangle":
            draw.polygon([(21, 67), (109, 30), (109, 104)], ink)
        else:
            draw.rectangle(bounds if kind == "square" else (24, 30, 116, 79), ink)
        data = io.BytesIO()
        img.save(data, "JPEG")
        return data.getvalue()

    kinds = ["ring", "diamond", "circle", "oval", "triangle", "square", "rectangle"]
    enc = Encoder()
    documents = enc.encode([Segment(image=symbol(kind)) for kind in kinds])
    queries = enc.encode([Segment(text=kind) for kind in kinds])
    assert enc.similarities(documents, queries).argmax(axis=0).tolist() == list(range(len(kinds)))


def test_query_scoped_cosine_does_not_penalize_an_extra_soundtrack():
    enc = Encoder()
    image, sound = picture("turquoise", "pink"), tone(3000)
    docs = enc.encode(
        [
            Segment(modality="video", image=image, audio=sound),
            Segment(modality="video", image=picture("black"), audio=tone(433)),
        ]
    )
    queries = enc.encode([Segment(audio=sound), Segment(image=image)])
    assert np.max(docs[0] @ queries.T) < 0.8  # the joint vector has two active channels
    similarities = enc.similarities(docs, queries)
    np.testing.assert_allclose(similarities[0], 1.0, atol=1e-6)
    assert np.max(similarities[1]) < 0.5


def test_acoustic_comparison_is_local_to_waveform_pairs():
    rng = np.random.default_rng(167)
    t = np.arange(32000) / 16000
    wave = rng.normal(size=len(t)) * (0.1 + 0.08 * np.cos(2 * np.pi * 3.3 * t))
    enc = Encoder()
    queries = enc.encode(
        [
            Segment(audio=wave),
            Segment(text="880 Hz"),
            Segment(audio=np.zeros(16000)),
            Segment(audio=tone(880)),
        ]
    )
    # No change in text-to-waveform matching, including frequency cues and silence.
    scores = enc.similarities(queries, queries)
    np.testing.assert_allclose(np.diag(scores), 1, atol=1e-6)
    assert np.isfinite(scores).all()
    assert np.max(np.abs(scores)) <= 1.000001
    assert scores[3, 1] == pytest.approx(queries[3] @ queries[1], abs=1e-6)
    assert scores[2, 0] == pytest.approx(0)
    assert scores[0, 3] == pytest.approx(scores[3, 0])
    # Per-pair results cannot depend on neighboring records or candidate batch size.
    separate = np.vstack([enc.similarities(q[None, :], queries) for q in queries])
    np.testing.assert_allclose(scores, separate, atol=1e-6)


def test_acoustic_descriptors_keep_a_noisy_excerpt_closer_than_other_pitches():
    rng = np.random.default_rng(213)
    frequencies = np.geomspace(160, 4200, 14)
    enc = Encoder()
    refs = enc.encode([Segment(audio=tone(f)) for f in frequencies])
    noisy = enc.encode(
        [Segment(audio=tone(f)[300:14300] + rng.normal(0, 0.025, 14000)) for f in frequencies]
    )
    scores = enc.similarities(refs, noisy)
    np.testing.assert_array_equal(scores.argmax(axis=0), np.arange(len(frequencies)))


def test_alignment_of_audio_and_video_for_both_text_and_wave_queries():
    encoder = Encoder()
    rows = encoder.encode(
        [
            Segment(modality="audio", audio=tone(110)),
            Segment(modality="video", image=picture("red"), audio=tone(440)),
            Segment(modality="audio", audio=tone(2200)),
            Segment(modality="audio", audio=np.zeros(16000)),
        ]
    )
    queries = encoder.encode(
        [
            Segment(text="低频"),
            Segment(text="440 赫兹"),
            Segment(text="2.2kHz"),
            Segment(text="silence"),
            Segment(audio=tone(440, phase=1.0) / 10),
            Segment(image=picture("red")),
        ]
    )
    assert (queries @ rows.T).argmax(axis=1).tolist() == [0, 1, 2, 3, 1, 1]


def test_sampled_timeline_changes_local_retrieval_even_with_identical_preview():
    red, blue = picture("red"), picture("blue")
    enc = Encoder()
    clips = enc.encode(
        [
            Segment(modality="video", image=red, frames=(red, blue, blue)),
            Segment(modality="video", image=red, frames=(red, red, red)),
        ]
    )
    queries = enc.encode([Segment(image=blue), Segment(text="静态"), Segment(text="motion")])
    assert (queries @ clips.T).argmax(axis=1).tolist() == [0, 1, 0]


@pytest.mark.parametrize(
    "segment",
    [
        Segment(),
        Segment(audio=np.array([])),
        Segment(audio=np.array([np.nan])),
        Segment(audio=np.ones((2, 500))),
    ],
)
def test_invalid_inputs_fail_instead_of_persisting_placeholders(segment):
    with pytest.raises(ValueError):
        Encoder().encode([segment])


def test_unknown_provider_never_downgrades_to_local(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "typo")
    with pytest.raises(ValueError, match="OMNIMIND_ENCODER"):
        Encoder()


@pytest.mark.parametrize(
    "url",
    [
        "http://embed.example/embed",
        "https://user:pass@embed.example/embed",
        "https://embed.example/embed?token=fixture",
        "file:///model",
    ],
)
def test_wemm_rejects_invalid_endpoints_before_processing(monkeypatch, url):
    monkeypatch.setenv("OMNIMIND_ENCODER", "wemm")
    monkeypatch.setenv("OMNIMIND_WEMM_URL", url)
    with pytest.raises(ValueError):
        Encoder()


def wemm(monkeypatch, handler):
    real_client = httpx.Client
    monkeypatch.setenv("OMNIMIND_ENCODER", "wemm")
    monkeypatch.setenv("OMNIMIND_WEMM_DIMENSIONS", "3")
    monkeypatch.setenv("OMNIMIND_WEMM_URL", "https://embed.example/embed")
    monkeypatch.setenv("OMNIMIND_WEMM_MODEL", "example/encoder@rev2")
    monkeypatch.setenv("OMNIMIND_WEMM_TOKEN", "fixture")
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kwargs: real_client(transport=httpx.MockTransport(handler), **kwargs),
    )
    return Encoder()


def test_wemm_multipart_contract_and_fusion(monkeypatch):
    rgb = picture("yellow")
    audio = tone(660)
    modalities = []

    def provider(request):
        assert request.method == "POST"
        assert str(request.url) == "https://embed.example/embed"
        assert request.headers["Authorization"] == "Bearer fixture"
        content_type = request.headers["Content-Type"]
        if content_type == "application/x-www-form-urlencoded":
            fields = parse_qs(request.content.decode())
            assert fields == {"text": ["帧"], "dimensions": ["3"]}
            modalities.append("text")
            vector = [3, 0, 0]
        else:
            assert content_type.startswith("multipart/form-data;")
            msg = BytesParser(policy=policy.default).parsebytes(
                f"Content-Type: {content_type}\r\n\r\n".encode() + request.content
            )
            parts = {
                p.get_param("name", header="Content-Disposition"): p.get_payload(decode=True)
                for p in msg.iter_parts()
            }
            assert parts.pop("dimensions") == b"3"
            if "image" in parts:
                assert parts == {"image": rgb}
                modalities.append("image")
                vector = [0, 2, 0]
            else:
                with wave.open(io.BytesIO(parts["audio"])) as wav:
                    assert wav.getframerate() == 16000
                    assert wav.getnchannels() == 1
                    decoded = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
                    np.testing.assert_allclose(decoded / 32767, audio, atol=1 / 32767)
                modalities.append("audio")
                vector = [0, 0, 0.2]
        return httpx.Response(200, json={"embedding": vector})

    enc = wemm(monkeypatch, provider)
    assert "example/encoder@rev2" in enc.name
    assert "fixture" not in enc.name
    assert enc.similarities is None  # the neural space uses unmodified cosine
    matrix = enc.encode([Segment(text="帧", image=rgb, audio=audio, modality="video")])
    assert modalities == ["text", "image", "audio"]
    np.testing.assert_allclose(matrix[0], np.ones(3) / np.sqrt(3), atol=1e-6)


def test_wemm_sends_sampled_video_and_soundtrack_in_one_request(monkeypatch):
    calls = []

    def provider(request):
        calls.append(request.url.path)
        content_type = request.headers["Content-Type"]
        msg = BytesParser(policy=policy.default).parsebytes(
            f"Content-Type: {content_type}\r\n\r\n".encode() + request.content
        )
        parts = {
            p.get_param("name", header="Content-Disposition"): p.get_payload(decode=True)
            for p in msg.iter_parts()
        }
        assert set(parts) == {"video", "audio", "dimensions"}
        with av.open(io.BytesIO(parts["video"])) as container:
            video = container.streams.video[0]
            assert float(video.time_base * video.duration) == pytest.approx(1, abs=0.01)
            colors = [
                frame.to_ndarray(format="rgb24").mean(axis=(0, 1)).argmax()
                for frame in container.decode(video)
            ]
            assert colors == [0, 2]
        with wave.open(io.BytesIO(parts["audio"])) as audio:
            assert audio.getnframes() == 16000
        return httpx.Response(200, json={"embedding": [1, 0, 0]})

    clip = Segment(
        modality="video",
        image=picture("blue"),
        frames=(picture("red"), picture("blue")),
        audio=tone(440),
        start=6.5,
        end=7.5,
    )
    result = wemm(monkeypatch, provider).encode([clip])
    np.testing.assert_array_equal(result, [[1, 0, 0]])
    assert calls == ["/embed"]


@pytest.mark.parametrize(
    ("status", "response"),
    [
        (307, "redirect"),
        (500, "fixture"),
        (200, "{}"),
        (200, '{"embedding":[1,2]}'),
        (200, '{"embedding":[0,0,0]}'),
        (200, '{"embedding":[1,2,NaN]}'),
        (200, '{"embedding":[[1],[2],[3]]}'),
        (200, '{"embedding":[1,2,true]}'),
        (200, "x" * (600 * 1024)),
    ],
)
def test_bad_provider_replies_never_leak_or_downgrade(monkeypatch, status, response):
    enc = wemm(monkeypatch, lambda request: httpx.Response(status, content=response))
    with pytest.raises(RuntimeError) as error:
        enc.encode([Segment("fixture")])
    assert "fixture" not in str(error.value)


def test_wemm_timeout_preserves_backend(monkeypatch):
    def provider(request):
        raise httpx.ReadTimeout("fixture", request=request)

    enc = wemm(monkeypatch, provider)
    with pytest.raises(RuntimeError, match="WeMM /embed request failed") as error:
        enc.encode([Segment("fixture")])
    assert "fixture" not in str(error.value)
    assert enc.name.startswith("wemm-v1:")
