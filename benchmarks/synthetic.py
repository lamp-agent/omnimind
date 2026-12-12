"""A generated, public, fixed *development* suite. It is deliberately not a held-out test."""

from __future__ import annotations

import hashlib
import wave
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from .metrics import Document, Query, Target

_COLOR = (
    ("red", "红色", "#eb2536"),
    ("green", "绿色", "#15a546"),
    ("blue", "蓝色", "#215bf1"),
    ("yellow", "黄色", "#f4dc18"),
)
_SHAPE = ("triangle", "circle", "square")
_FREQ = (205, 367, 563, 810)
_RATE = 16000


def _path(root: Path, desc: str, ext: str) -> Path:
    # Per-file opaque IDs. No label, annotated interval or query string in searchable metadata.
    return root / (hashlib.sha256(desc.encode()).hexdigest()[:20] + "." + ext)


def _image(color: int, shape: int, offset: int = 0) -> Image.Image:
    frame = Image.new("RGB", (192, 144), "#ededed")
    draw = ImageDraw.Draw(frame)
    x = 96 + offset
    box = (x - 60, 12, x + 60, 132)
    fill = _COLOR[color][2]
    if shape == 0:
        draw.polygon([(x, 8), (x - 72, 132), (x + 72, 132)], fill)
    elif shape == 1:
        draw.ellipse(box, fill)
    else:
        draw.rectangle(box, fill)
    return frame


def _sound(f: int, length: float, noise: int = 0) -> np.ndarray:
    t = np.arange(round(length * _RATE)) / _RATE
    sig = np.sin(2 * np.pi * f * t) * (0.35 + 0.09 * np.sin(2 * np.pi * t))
    if noise:
        sig += np.random.default_rng(noise).normal(0, 0.025, size=t.size)
    return np.asarray(sig * 32767, dtype="<i2")


def _wav(path: Path, pcm: np.ndarray) -> None:
    with wave.open(str(path), "wb") as fp:
        fp.setparams((1, 2, _RATE, 0, "NONE", "not compressed"))
        fp.writeframes(pcm.tobytes())


def _video(path: Path, color: int) -> None:
    """Three different 4-second scenes with distinct soundtracks, sampled at 8 FPS."""
    with av.open(str(path), mode="w", format="avi") as output:
        vis = output.add_stream("mpeg4", rate=8)
        codec = vis.codec_context
        codec.width, codec.height, codec.pix_fmt = 192, 144, "yuv420p"
        vis.codec_context.thread_count = 1
        sound = output.add_stream("pcm_s16le", rate=_RATE)
        sound.codec_context.layout = "mono"
        for i, shape in enumerate((2, 1, 0)):
            scene_color = (color + i - 1) % 4
            pcm = _sound(_FREQ[scene_color] if shape == 1 else 103 + shape * 71, 4)
            for j in range(32):
                picture = _image(scene_color, shape, offset=(j % 8) - 4)
                frame = av.VideoFrame.from_image(picture)
                frame.pts = i * 32 + j
                for packet in vis.encode(frame):
                    output.mux(packet)
                samples = pcm[j * 2000 : (j + 1) * 2000].reshape(1, -1)
                audio = av.AudioFrame.from_ndarray(samples, format="s16", layout="mono")
                audio.sample_rate = _RATE
                audio.pts = (i * 32 + j) * 2000
                for packet in sound.encode(audio):
                    output.mux(packet)
        for stream in (vis, sound):
            for packet in stream.encode(None):
                output.mux(packet)


def _pdf(path: Path, records: list[str]) -> None:
    pdf = canvas.Canvas(str(path), pagesize=(512, 240), invariant=1)
    for item in records:
        pdf.setFont("Helvetica", 16)
        pdf.drawString(20, 180, "Survey team | equipment allocation")
        pdf.drawString(20, 110, item)
        pdf.showPage()
    pdf.save()


def _records(root: Path) -> tuple[list[Document], list[Query]]:
    docs, queries = [], []
    roster = [
        ("云杉", "Spruce", "白鹭港", "Fielding", "A37", 42),
        ("青松", "Pine", "松林湾", "Daniels", "B28", 63),
        ("云松", "Cedar", "白鹭湾", "Neri", "C86", 34),
        ("青杉", "Fir", "松林港", "Varela", "D79", 56),
    ]
    pages = []
    for i, (zh, en, port, person, code, n) in enumerate(roster):
        # Same project and port, different calendar year. Other projects share morphemes.
        for year in [2024, 2025]:
            point = f"route-{year}-{i}"
            logistics = f"stock-{year}-{i}"
            dock = n if year == 2025 else n - 10
            depot = person if year == 2025 else roster[(i + 1) % 4][3]
            for id_, text in (
                (
                    point,
                    f"{year} 年春季，{zh}勘探队（{en}）选择从{port}出发，集合地点是{dock}号泊位。",
                ),
                (
                    logistics,
                    f"The {year} {en} expedition appointed {depot} as logistics lead. "
                    "They coordinate the return of weather sensors.",
                ),
            ):
                path = _path(root, id_, "txt")
                path.write_text(text, encoding="utf-8")
                docs.append(Document(id_, path))
        pages.append(f"Calibration locker for {en}: {code}. Return on Friday.")
        queries.extend(
            [
                Query(
                    f"route-{i}",
                    "zh_text",
                    (Target(point),),
                    f"2025年{zh}勘探队在几号泊位集合？",
                    facts=(f"{n}号泊位",),
                ),
                Query(
                    f"stock-{i}",
                    "en_text",
                    (Target(logistics),),
                    f"Who was in charge of logistics for the {en} expedition in 2025?",
                    facts=(person,),
                ),
                Query(
                    f"equipment-{i}",
                    "pdf_page",
                    (Target("manual", page=i + 1),),
                    f"Which calibration locker was assigned to {en}?",
                    facts=(code,),
                ),
                Query(
                    f"handoff-{i}",
                    "multi_source",
                    (Target(point), Target(logistics)),
                    f"2025 年{zh}勘探队在哪个港口出发？Who led logistics for {en} that year?",
                    facts=(port, person),
                ),
            ]
        )
    path = _path(root, "manual", "pdf")
    _pdf(path, pages)
    docs.append(Document("manual", path))
    for i, question in enumerate(
        [
            "2025 年云杉勘探队的食品预算是多少？",
            "How many surveyors joined Pine in 2024?",
            "Which expedition deployed a lunar rover?",
            "青松勘探队是在几月几日出发的？",
        ]
    ):
        queries.append(Query(f"absent-{i}", "unanswerable", (), question, facts=()))
    return docs, queries


def synthetic(root: Path) -> tuple[list[Document], list[Query]]:
    docs, queries = _records(root)
    for color, (en, zh, _) in enumerate(_COLOR):
        for shape in (0, 2):
            # Both shapes appear in a matching video at a shifted temporal location.
            key = f"picture-{color}-{shape}"
            picture = _path(root, key, "png")
            _image(color, shape).save(picture)
            docs.append(Document(key, picture))
            probe = _path(root, f"probe-{key}", "jpg")
            _image(color, shape, 5).save(probe, quality=85)
            vid = (color + (1 if shape == 2 else -1)) % 4
            span = (0.0, 4.0) if shape == 2 else (8.0, 12.0)
            both = (Target(key), Target(f"film-{vid}", span=span))
            queries.append(Query(f"visual-{color}-{shape}", "image_mixed", both, media=probe))
        film = _path(root, f"film-{color}", "avi")
        _video(film, color)
        docs.append(Document(f"film-{color}", film))
        circle = _path(root, f"circle-{color}", "jpg")
        _image(color, 1, 3).save(circle, quality=88)
        middle = (Target(f"film-{color}", span=(4.0, 8.0)),)
        queries.extend(
            [
                Query(f"video-{color}", "image_to_video", middle, media=circle),
                Query(
                    f"phrase-{color}",
                    "text_to_video",
                    middle,
                    f"a {en} circle" if color % 2 else f"{zh}圆形",
                ),
            ]
        )
        # Sound-only recordings contain a fourth tone *not* in the videos.
        recording = _path(root, f"recording-{color}", "wav")
        frequency = 1100 + color * 271
        waveform = np.concatenate([_sound(f, 8) for f in (128, frequency, 273)])
        _wav(recording, waveform)
        docs.append(Document(f"recording-{color}", recording))
        probe = _path(root, f"probe-{color}", "wav")
        _wav(probe, _sound(frequency, 2, 2026 + color))
        queries.append(
            Query(
                f"audio-{color}",
                "audio_to_audio",
                (Target(f"recording-{color}", span=(8.0, 16.0)),),
                media=probe,
            )
        )
        soundtrack = _path(root, f"track-{color}", "wav")
        _wav(soundtrack, _sound(_FREQ[color], 3, 77 + color))
        queries.append(Query(f"soundtrack-{color}", "audio_to_video", middle, media=soundtrack))
    return docs, queries
