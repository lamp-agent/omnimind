"""Rebuild the eight-second TIDE gallery film with python examples/tour/make_film.py.

The two scenes share a light source. Reflections break into short glints at the
waterline, then the view cuts overhead and the same point sends out ripples.
All imagery is generated here. PyAV supplies FFmpeg's VP9 and WebVTT codecs.
"""

from __future__ import annotations

import math
from fractions import Fraction
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

import av
import numpy as np

W, H, FPS = 768, 432, 24
CUT = 4 * FPS
DEST = Path(__file__).resolve().parents[2] / "src/omnimind/_tour/assets/tide.webm"
CAPTIONS = """WEBVTT

00:00:00.250 --> 00:00:03.750
琥珀色光束从水面升起。
Amber light rises from the water.

00:00:04.250 --> 00:00:07.750
青绿波纹向外扩散。
Teal ripples spread outward.
"""

# Use the frame height as the unit in both directions. Keep the fields sparse.
X = (np.arange(W, dtype=np.float32)[None, :] + 0.5 - W / 2) / H
Y = (np.arange(H, dtype=np.float32)[:, None] + 0.5) / H
MIST = np.random.default_rng(1703).uniform(-1.25, 1.25, (H, W)).astype(np.float32)


def rgb(r, g, b):
    return np.array([r, g, b], dtype=np.float32)


def tint(amount, color):
    return amount[..., None] * color


def blend(background, color, opacity):
    return background + tint(opacity, color - background)


def bell(x, width):
    return np.exp(-np.square(x / width))


def ease(x):
    u = np.clip(x, 0, 1)
    return u * u * (3 - 2 * u)


def surface(t):
    """An amber disc, its shaft of light and a wind-ruffled reflection."""
    horizon = 0.61
    progress = (1 - math.cos(math.pi * t / 4)) / 2
    height = 0.046 + 0.245 * progress
    radius = 0.122
    distance = np.hypot(X, Y - horizon + height)
    rim = distance - radius

    sky = rgb(7, 62, 66) + tint(Y - 0.25, rgb(8, 21, 16))
    sky = sky + tint(bell(distance, 0.41), rgb(18, 14, 2))
    sky += tint(bell(rim, 0.077), rgb(49, 21, 1))
    sky += tint(bell(rim, 0.009), rgb(42, 18, 2))
    sky += tint(bell(X, 0.050), rgb(31, 19, 1))
    sky += tint(bell(X, 0.0055), rgb(55, 34, 9))
    sky += tint(bell(X, 0.0016), rgb(108, 69, 17))
    sky += tint(bell(rim - 0.046, 0.0010), rgb(37, 26, 5))
    sky += tint(bell(rim - 0.115, 0.00085), rgb(17, 13, 4))
    sun = rgb(255, 164, 55) + tint((horizon - height - Y) / radius, rgb(0, 39, 32))
    sun = sun + tint(bell(rim, 0.0035), rgb(0, 48, 60))
    sky = blend(sky, sun, ease(0.5 - rim * H * 0.75))

    # Horizontal crests grow further apart towards the viewer. The phase
    # perturbations vary slowly, so each glint follows a moving patch of water.
    z = Y - horizon
    u = X * (1.18 - z)
    p = z * (362 - 230 * z) - 1.40 * t
    a = np.sin(22 * u + 52 * z - 0.71 * t)
    b = np.sin(41 * u - 26 * z + 0.58 * t)
    crest = np.sin(p + 1.4 * a + 0.57 * b)
    fine = np.sin(2.16 * p + 0.65 * b - 1.3 * a + 1.2 * t)
    chop = np.sin(3.4 * p + 66 * u + b + 2.1 * t)
    slope = 0.6 * crest + 0.31 * fine + 0.15 * chop
    sea = rgb(5, 56, 61) + tint(z, rgb(-7, -66, -55))
    sea = sea + tint(slope, rgb(6, 18, 18))
    sea += tint(bell(z, 0.028), rgb(9, 28, 26))
    path = X + 0.022 * np.sin(127 * z - t) + 0.017 * np.sin(235 * z + 1.5 * t)
    gold = bell(path, 0.075 + 0.19 * z) * (1 - 0.82 * z)
    sea += tint(gold, rgb(49, 17, -5))
    glint = ease((slope + 0.16) * 1.48) * gold
    sea = blend(sea, rgb(255, 175, 62), np.minimum(1, 1.5 * glint))
    sea += tint(gold * ease((fine - 0.55) * 3), rgb(96, 56, 15))
    waterline = z + 0.00125 * a + 0.0007 * b
    image = blend(sky, sea, ease(0.5 + H * waterline))
    image += tint(bell(waterline, 0.0016) * bell(X, 0.35), rgb(96, 48, 6))
    return image


def ripples(t):
    """Overhead view. The phase spacing opens up as the rings spread out."""
    y = (Y - 0.505) * 1.23
    r = np.hypot(X, y)
    u, v = X / r, y / r
    drift = np.sin(7 * u + 13 * r + 0.55 * t) * np.cos(5 * v - 12 * r + 0.42 * t)
    depth = r * (1 + 0.010 * drift)
    phase = 5.5 * np.log1p(depth / 0.245) - 0.7 * t
    wave = (phase + 0.5) % 1 - 0.5
    light = 0.36 * u + 0.66 * v
    reach = ease((0.39 + 0.115 * t - r) / 0.18)
    strength = reach * ease((r - 0.024) / 0.05) * ease((0.79 - r) / 0.43)
    ink = rgb(9, 101, 103)
    paper = rgb(245, 239, 221) + tint(bell(r, 0.46), rgb(2, 3, 5))
    image = blend(paper, ink, strength * bell(wave + 0.04, 0.20) * (0.27 - 0.17 * light))
    image = blend(image, ink, strength * bell(wave, 0.060) * (0.88 + 0.10 * light))
    image = blend(image, rgb(39, 153, 147), strength * bell(wave + 0.083, 0.024) * 0.70)
    image += tint(strength * bell(wave - 0.084, 0.050), rgb(33, 33, 26))
    image = blend(image, ink, strength * bell(wave - 0.144, 0.011) * (0.25 + 0.17 * light))
    # A small bead catches the last light of the first shot.
    bead = 0.023 + 0.002 * math.cos(math.tau * 0.7 * t)
    image = blend(image, ink, 0.24 * bell(r, bead * 1.58))
    amber = rgb(243, 168, 64) - tint(light, rgb(14, 55, 23))
    amber += tint(bell(np.hypot(X + 0.006, y + 0.008), 0.0065), rgb(24, 60, 96))
    return blend(image, amber, ease(0.5 + (bead - r) * H))


def frame(number):
    t = (number % CUT) / FPS
    image = surface(t) if number < CUT else ripples(t)
    return np.clip(image + MIST[..., None] + 0.5, 0, 255).astype(np.uint8)


def render():
    result = BytesIO()
    with (
        av.open(BytesIO(CAPTIONS.encode()), mode="r", format="webvtt") as source,
        av.open(result, mode="w", format="webm", options={"fflags": "+bitexact"}) as output,
    ):
        stream = output.add_stream("libvpx-vp9", rate=FPS)
        codec = stream.codec_context
        codec.width, codec.height, codec.pix_fmt = W, H, "yuv420p"
        codec.thread_count, codec.gop_size, codec.bit_rate = 1, CUT, 0
        codec.colorspace, codec.color_primaries, codec.color_trc = 1, 1, 1  # BT.709
        codec.options = {"crf": "27", "cpu-used": "4", "lag-in-frames": "0"}

        track = output.add_stream_from_template(source.streams.subtitles[0])
        track.metadata.update(language="mul", title="中文 · English")
        cues = iter(p for p in source.demux() if p.pts is not None)
        cue = next(cues, None)
        for n in range(2 * CUT):
            video = av.VideoFrame.from_ndarray(frame(n), format="rgb24")
            video = video.reformat(format="yuv420p", dst_colorspace="ITU709", threads=1)
            video.pts, video.time_base = n, Fraction(1, FPS)
            for packet in stream.encode(video):
                output.mux(packet)
            while cue is not None and cue.pts * cue.time_base <= n / FPS:
                cue.stream = track
                output.mux(cue)
                cue = next(cues, None)
        for packet in stream.encode():
            output.mux(packet)
    return result.getvalue()


def main():
    data = render()
    DEST.parent.mkdir(parents=True, exist_ok=True)
    output = NamedTemporaryFile(dir=DEST.parent, suffix=".webm", delete=False)
    path = Path(output.name)
    try:
        with output:
            output.write(data)
        path.replace(DEST)
    finally:
        path.unlink(missing_ok=True)
    print(f"{DEST.name}: {W}x{H}, {FPS} fps, {len(data):,} bytes")


if __name__ == "__main__":
    main()
