"""Separate transfer probes with different topics, timing, media perturbations and code paths."""

from __future__ import annotations

import math
from pathlib import Path

import av
import numpy as np
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas

from .metrics import Document, Query, Target
from .synthetic import _path, _wav

_RATE = 16000
_COLORS = ("#66257c", "#008893", "#ff941a", "#c41277", "#319445", "#214673")
_CASES = (
    ("极昼", "Aurora", "明光厅", 158, "brass", "Poland", "LM-318"),
    ("昼夜", "Nocturne", "北极厅", 185, "linen", "Spain", "HM-318"),
    ("拾光", "Lantern", "青石室", 217, "ceramic", "Latvia", "LM-381"),
    ("光年", "Beacon", "澄明厅", 271, "copper", "Italy", "TM-382"),
    ("逐月", "Lunar", "东月厅", 231, "wool", "Peru", "JM-218"),
    ("新月", "Crescent", "月华室", 213, "wood", "Slovenia", "HM-821"),
)


def _museum(root: Path) -> tuple[list[Document], list[Query]]:
    docs, queries = [], []
    guide = _path(root, "orientation", "pdf")
    pdf = canvas.Canvas(str(guide), invariant=1, pagesize=(640, 360))
    for i, (zh, english, venue, capacity, material, origin, ref) in enumerate(_CASES):
        slot = f"slot-{i}"
        piece = f"piece-{i}"
        for key, body in [
            (slot, f"本周{zh}展的场地从天文厅换到了{venue}。新场地最多可容纳 {capacity} 位观众。"),
            (
                f"past-{i}",
                f"档案记录：上月{zh}展使用了天文厅。观众席可容纳 {capacity + 17} 位观众。",
            ),
            (
                piece,
                f"Accession {ref}. A {material} sculpture from {origin} is the centrepiece "
                f"of the {english} exhibition. Conservation is complete.",
            ),
            (
                f"past-piece-{i}",
                f"The {english} exhibition was scheduled for a second tour. "
                f"The tour will include a stop in {_CASES[i - 1][5]}.",
            ),
        ]:
            path = _path(root, key, "txt")
            path.write_text(body, encoding="utf-8")
            docs.append(Document(key, path))
        pdf.setFont("Helvetica", 14)
        pdf.drawString(22, 300, f"Gallery orientation | {english}")
        pdf.drawString(22, 230, f"Shipment manifest number: {ref}")
        pdf.drawString(22, 200, f"Before departure contact registrar {i + 21}.")
        pdf.showPage()
        queries.extend(
            [
                Query(
                    f"venue-{i}",
                    "zh_revision",
                    (Target(slot),),
                    f"本周{zh}展换到什么场地，能容纳多少人？",
                    facts=(venue, str(capacity)),
                ),
                Query(
                    f"material-{i}",
                    "en_origin",
                    (Target(piece),),
                    f"Where does the {english} sculpture come from and what is it made of?",
                    facts=(origin, material),
                ),
                Query(
                    f"pdf-{i}",
                    "pdf_transfer",
                    (Target("guide", page=i + 1),),
                    f"Give the shipment manifest number for {english}.",
                    facts=(ref,),
                ),
                Query(
                    f"two-{i}",
                    "multi_transfer",
                    (Target(slot), Target(piece)),
                    f"{zh}展本周场地在哪？What is the sculpture material in {english}?",
                    facts=(venue, material),
                ),
            ]
        )
    pdf.save()
    docs.append(Document("guide", guide))
    for i, q in enumerate(
        [
            "本周逐月展的儿童票打几折？",
            "光年展换场地的原因是什么？",
            "昼夜展每位观众是否都能领取礼物？",
            "Who designed the Lantern exhibition?",
            "Which gallery has the most expensive exhibit?",
            "Give the departure date for shipment JM-218.",
        ]
    ):
        queries.append(Query(f"missing-{i}", "unanswerable", (), q, facts=()))
    return docs, queries


def _scene(i: int, offset: int) -> Image.Image:
    # Richer spatial patterns, including multiple disconnected components.
    rng = np.random.default_rng(475 + i)
    frame = Image.new("RGB", (192, 144), _COLORS[i % 6])
    draw = ImageDraw.Draw(frame)
    for j in range(8):
        x, y = map(int, rng.integers(12, 122, size=2))
        y = (y + offset) % 120
        r = int(rng.integers(14, 56))
        color = tuple(int(c) for c in rng.integers(30, 230, size=3))
        shape = draw.ellipse if j % 2 else draw.rectangle
        shape((x, y, x + r, y + r), fill=color)
    return frame


def _music(k: int, n: int, *, probe: bool) -> np.ndarray:
    t = np.arange(n) / _RATE
    # Arpeggios, transients and low-frequency vibrato. Probe contains mild pitch drift
    # and background noise, with a different release envelope.
    rng = np.random.default_rng(3131 + k)
    notes = rng.choice([196, 247, 294, 370, 440, 554, 622, 830, 988], size=4, replace=False)
    hz = notes[(t * 4).astype(int) % 4] * (1.007 if probe else 1.0)
    arg = np.cumsum(2 * math.pi * hz / _RATE)
    env = np.exp(-((t * 4) % 1) * (2 if probe else 3))
    y = (0.32 * np.cos(arg) + 0.1 * np.sin(2 * arg)) * env
    if probe:
        y += rng.normal(0, 0.02, len(t))
    return np.asarray(y * 32767, dtype="<i2")


def _reel(path: Path, scenes: list[tuple[int, int]], *, probe: bool = False) -> None:
    with av.open(str(path), mode="w", format="avi") as out:
        vis = out.add_stream("mpeg4", rate=8)
        codec = vis.codec_context
        codec.width, codec.height, codec.pix_fmt = 192, 144, "yuv420p"
        codec.thread_count = 1
        sound = out.add_stream("pcm_s16le", rate=_RATE)
        sound.codec_context.layout = "mono"
        pts = 0
        for k, count in scenes:
            track = _music(k, count * 2000, probe=probe)
            for j in range(count):
                picture = _scene(k, j % 4 + 1 + int(probe))
                if probe:
                    picture = picture.crop((6, 4, 188, 140)).resize((192, 144))
                frame = av.VideoFrame.from_image(picture)
                frame.pts = pts
                for packet in vis.encode(frame):
                    out.mux(packet)
                chunk = track[j * 2000 : (j + 1) * 2000].reshape(1, -1)
                audio = av.AudioFrame.from_ndarray(chunk, format="s16", layout="mono")
                audio.sample_rate = _RATE
                audio.pts = pts * 2000
                for packet in sound.encode(audio):
                    out.mux(packet)
                pts += 1
        for stream in (vis, sound):
            for packet in stream.encode(None):
                out.mux(packet)


def transfer(root: Path) -> tuple[list[Document], list[Query]]:
    docs, queries = _museum(root)
    for i in range(6):
        reel = _path(root, f"reel-{i}", "avi")
        frames = (22 + i, 19 + i, 26 - i)
        keys = [i + 6 * ((i + j) % 3) for j in range(3)]
        _reel(reel, list(zip(keys, frames, strict=True)))
        docs.append(Document(f"reel-{i}", reel))
        chosen = (i + 1) % 3
        start = sum(frames[:chosen]) / 8
        end = start + frames[chosen] / 8
        k = keys[chosen]
        gold = (Target(f"reel-{i}", span=(start, end)),)
        clip = _path(root, f"clip-{i}", "avi")
        _reel(clip, [(k, 15)], probe=True)
        queries.append(Query(f"clip-{i}", "video_query", gold, media=clip))
        thumb = _path(root, f"thumb-{i}", "jpg")
        _scene(k, 3).crop((10, 10, 182, 134)).save(thumb, quality=65)
        queries.append(Query(f"thumb-{i}", "cropped_image", gold, media=thumb))
        audio = _path(root, f"clip-{i}", "wav")
        _wav(audio, _music(k, int(1.8 * _RATE), probe=True))
        queries.append(Query(f"clip-sound-{i}", "soundtrack", gold, media=audio))
        art = _path(root, f"art-{i}", "png")
        _scene(i + 20, 1).save(art)
        docs.append(Document(f"art-{i}", art))
        probe = _path(root, f"art-probe-{i}", "jpg")
        _scene(i + 20, 4).resize((103, 80)).save(probe, quality=55)
        queries.append(Query(f"art-{i}", "lossy_image", (Target(f"art-{i}"),), media=probe))
        music = _path(root, f"music-{i}", "wav")
        _wav(music, _music(i + 20, 6 * _RATE, probe=False))
        docs.append(Document(f"music-{i}", music))
        sample = _path(root, f"music-query-{i}", "wav")
        _wav(sample, _music(i + 20, 2 * _RATE, probe=True))
        queries.append(Query(f"sample-{i}", "noisy_audio", (Target(f"music-{i}"),), media=sample))
    return docs, queries
