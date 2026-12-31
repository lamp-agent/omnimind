"""Deterministic CPU features for offline search without any pretrained weights.

The channels encode measurable similarities and a small shared attribute vocabulary.
This is a reproducible fallback for fresh installations, not a language or vision model.
"""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
from collections import Counter

import numpy as np
from PIL import Image, ImageOps
from scipy import ndimage
from scipy.fft import dctn, rfft

from ..types import Segment
from .common import samples, segment_text, unit

_DIM = 1536
_TEXT = 832
_IMAGE = slice(832, 1152)
_AUDIO = slice(1152, 1472)
_VISUAL_WORDS = slice(1472, 1504)
_SOUND_WORDS = slice(1504, 1536)
# The first 12 slots are hue anchors at 30-degree intervals. Same order as _colors.
_COLORS = (
    "red|crimson|scarlet|红色|赤色|鲜红|红衣|红灯|红花",
    "orange|橙色|橘色",
    "yellow|golden|gold|黄色|金色",
    "lime|黄绿色|黄绿",
    "green|绿色|绿地|绿树|草地",
    "turquoise|teal|青绿|蓝绿|绿松石",
    "cyan|aqua|青色",
    "azure|sky blue|浅蓝|天蓝",
    "blue|navy|蓝色|蓝天|深蓝",
    "purple|violet|紫色",
    "magenta|洋红|品红",
    "pink|rose|粉色|粉红",
    "black|黑色|漆黑|全黑",
    "gray|grey|灰色",
    "white|白色|雪白|纯白",
    "brown|tan|棕色|褐色|咖啡色",
)
_VISUAL = _COLORS + (
    "dark|dim|暗色|昏暗",
    "bright|明亮|亮色",
    "monochrome|grayscale|黑白|灰度",
    "colorful|vivid|鲜艳|彩色|多彩",
    "high contrast|高对比",
    "wide|landscape|横屏|横版",
    "portrait orientation|竖屏|竖版",
    "square|方形|正方形",
    "motion|moving|运动|动态",
    "stationary|static|静止|静态",
    "rectangle|rectangular|矩形|长方形",
    "circle|circular|disc|disk|圆形|圆点|圆盘",
    "ellipse|oval|elliptical|椭圆",
    "triangle|triangular|三角形|三角",
    "diamond|rhombus|菱形",
    "ring|donut|annulus|圆环|环形",
)
_SOUND = (
    "silent|silence|无声|静音|寂静",
    "bass|low tone|low pitch|low frequency|低音|低频|低沉",
    "middle tone|mid frequency|中音|中频",
    "treble|high tone|high pitch|high frequency|高音|高频|尖锐",
    "beep|sine|tone|纯音|正弦|蜂鸣|提示音",
    "hiss|noise|noisy|嘶声|噪音|噪声",
    "pulse|rhythmic|rhythm|pulsing|节奏|脉冲",
)
_HZ = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(k?hz|千赫兹|赫兹)(?![a-z])")
_TOKENS = re.compile(r"[\u3400-\u9fff\u3040-\u30ff]|[^\W_]+", re.UNICODE)
_CJK = re.compile(r"([\u3400-\u9fff\u3040-\u30ff])")
_CENTERS = np.geomspace(40, 8000, 192)
_FREQUENCY = np.fft.rfftfreq(2048, d=1 / 16000)
_LOG_BINS = np.clip(np.log(np.maximum(_FREQUENCY, 40) / 40) * 191 / np.log(200), 0, 191)
_WINDOW = np.hanning(1024).astype(np.float32)
_FRAME_IDX = np.arange(1024)


def _expressions(words: tuple[str, ...]) -> tuple[re.Pattern[str], ...]:
    return tuple(
        re.compile(
            "|".join(
                re.escape(word)
                if _CJK.search(word)
                else r"(?<![a-z])" + re.escape(word) + r"(?![a-z])"
                for word in synonyms.split("|")
            )
        )
        for synonyms in words
    )


_VISUAL_PATTERNS = _expressions(_VISUAL)
_SOUND_PATTERNS = _expressions(_SOUND)


def _projection(term: str) -> tuple[int, int]:
    # Python's process-randomized hash would make persisted indexes unusable.
    digest = hashlib.blake2s(term.encode(), digest_size=4).digest()
    return int.from_bytes(digest[:3], "little") % _TEXT, 1 if digest[3] & 1 else -1


def _text_features(text: str) -> np.ndarray:
    text = unicodedata.normalize("NFKC", text).casefold()
    vector = np.zeros(_DIM)
    words = _TOKENS.findall(_CJK.sub(r" \1 ", text))
    counts: Counter[str] = Counter()
    previous = ""
    for word in words:
        counts[word] += 1
        if previous:
            counts[f"+{previous}/{word}"] += 1
        previous = word
        if len(word) >= 4:
            padded = f"^{word}$"
            counts.update(":" + padded[i : i + 3] for i in range(len(word)))
    if not counts:
        counts[text] += 1
    for term, occurrences in counts.items():
        if term.startswith("+"):
            weight = 0.70
        elif term.startswith(":"):
            weight = 0.35
        elif _CJK.match(term):
            weight = 0.65
        else:
            weight = 1.0
        col, sign = _projection(term)
        vector[col] += sign * weight * (1 + np.log(occurrences))
    if not vector[:_TEXT].any():
        vector[_projection(text)[0]] = 1.0
    vector[:_TEXT] = unit(vector[:_TEXT])
    for offset, patterns in ((_VISUAL_WORDS, _VISUAL_PATTERNS), (_SOUND_WORDS, _SOUND_PATTERNS)):
        flags = np.array([bool(p.search(text)) for p in patterns], dtype=float)
        if offset == _VISUAL_WORDS:
            # In common color names purple includes both violet and dark magenta.
            flags[10] += 0.72 * flags[9]
            flags[11] += 0.25 * flags[10]
            if flags[26] and "长方形" in text:
                flags[23] = 0.0
            if flags[28] and "椭圆" in text:
                flags[27] = 0.0
        vector[offset.start : offset.start + len(flags)] = 1.6 * unit(flags)
    # Explicit pitch queries align with audio energy bins, not the filename.
    for value, suffix in _HZ.findall(text):
        hz = float(value) * (1000 if suffix in ("khz", "千赫兹") else 1)
        if 30 <= hz <= 8000:
            width = max(hz * 0.035, 10.0)
            vector[_AUDIO][:192] += np.exp(-0.5 * np.square((_CENTERS - hz) / width))
    vector[_AUDIO][:192] = 2.0 * unit(vector[_AUDIO][:192])
    return unit(vector)


def _colors(hsv: np.ndarray) -> np.ndarray:
    """Soft quantization makes HSV hue wrap and small illumination shifts continuous."""
    hue, sat, val = np.moveaxis(hsv, -1, 0)
    hue = hue * (255 / 256) * 12
    left = hue.astype(int)
    frac = hue - left
    chroma = np.clip((sat - 0.08) * 4, 0, 1) * np.clip((val - 0.08) * 6, 0, 1)
    grey = 1 - chroma
    brown = chroma * np.clip(1.8 - 1.8 * abs(hue - 1), 0, 1) * np.clip((0.75 - val) * 7, 0, 1)
    chroma -= brown
    palette = np.zeros((*hue.shape, 16))
    row, col = np.indices(hue.shape)
    palette[row, col, left] = chroma * (1 - frac)
    palette[row, col, (left + 1) % 12] = chroma * frac
    palette[:, :, 12] = grey * np.clip((0.4 - val) * 4, 0, 1)
    palette[:, :, 14] = grey * np.clip((val - 0.65) * 4, 0, 1)
    palette[:, :, 13] = grey - palette[:, :, 12] - palette[:, :, 14]
    palette[:, :, 15] = brown
    return palette


def _silhouette(rgb: np.ndarray, semantic: np.ndarray, aspect: float) -> np.ndarray | None:
    """Extract a salient shape on a uniform background, e.g. a diagram or flat icon.

    Reject textured frames and ambiguous blobs. The templates have no dependencies
    on a particular color, scale, orientation of the triangle, or image position.
    """
    border = np.concatenate((rgb[[0, -1]].reshape(-1, 3), rgb[:, [0, -1]].reshape(-1, 3)))
    backdrop = np.median(border, axis=0)
    spread = np.percentile(abs(border - backdrop).max(axis=-1), 90)
    if spread > 0.13:
        return None
    fg = abs(rgb - backdrop).max(axis=-1) > max(0.16, 2 * spread)
    if not 64 <= fg.sum() <= 0.85 * fg.size:
        return None
    labels, count = ndimage.label(fg)
    if count == 0:
        return None
    foreground = labels == 1 + np.bincount(labels.ravel())[1:].argmax()
    if foreground.sum() < 0.72 * fg.sum():
        return None
    rows, cols = np.nonzero(foreground)
    mask = foreground[rows.min() : rows.max() + 1, cols.min() : cols.max() + 1]
    height, width = mask.shape
    if min(height, width) < 6:
        return foreground
    y, x = np.ogrid[:height, :width]
    y, x = (y + 0.5) * (2 / height) - 1, (x + 0.5) * (2 / width) - 1
    filled = ndimage.binary_fill_holes(mask)
    # Undo the anisotropic scaling used by the fixed 64×64 feature grid.
    equal = 0.85 < width * aspect / height < 1.18
    hollow = mask.sum() < 0.80 * filled.sum()
    ellipse = x * x + y * y <= 1
    templates = [
        (23 if equal else 26, np.ones_like(filled)),
        (31 if hollow else 27 if equal else 28, ellipse),
        (30, abs(x) + abs(y) <= 1),
        *((29, abs(u) <= (1 + v) / 2) for u, v in ((x, y), (x, -y), (y, x), (y, -x))),
    ]
    quality, shape = max(
        (np.count_nonzero(filled & ref) / np.count_nonzero(filled | ref), idx)
        for idx, ref in templates
    )
    if quality > 0.82:
        semantic[shape] = min(1, (quality - 0.82) / 0.12)
    return foreground


def _image_features(data: bytes) -> np.ndarray:
    with Image.open(io.BytesIO(data)) as image:
        width, height = image.size
        if width * height > 48_000_000:
            raise ValueError("Segment image exceeds 48 megapixels")
        oriented = ImageOps.exif_transpose(image)
        ratio = oriented.width / oriented.height
        rgba = oriented.convert("RGBA").resize((64, 64), Image.Resampling.LANCZOS)
        thumb = Image.new("RGB", rgba.size, "white")
        thumb.paste(rgba, mask=rgba.getchannel("A"))
    grey = np.asarray(thumb.convert("L"), dtype=float) / 255
    palette = _colors(np.asarray(thumb.convert("HSV"), dtype=float) / 255)
    blocks = palette.reshape(2, 32, 2, 32, 16).mean(axis=(1, 3))
    colors = palette.mean(axis=(0, 1))
    # Separate local color layout, edge direction and low-frequency luminance.
    dy, dx = np.gradient(grey)
    angles = np.floor(np.arctan2(dy, dx) * (8 / np.pi)).astype(int) % 8
    y, x = np.indices(angles.shape)
    cells = (y // 16) * 4 + x // 16
    edges = np.bincount(
        (8 * cells + angles).ravel(), weights=np.hypot(dx, dy).ravel(), minlength=128
    )
    dct = dctn(grey, norm="ortho")[:8, :8].ravel()
    dct[0] = 0
    dct[np.abs(dct) < 1e-8] = 0
    # Color-conditioned brightness clarifies objects with equal hue but different shades.
    shade = np.minimum((grey * 4).astype(int), 3)
    shades = np.stack([palette[shade == i].sum(axis=0) for i in range(4)])
    vector = np.zeros(_DIM)
    vector[_IMAGE] = np.concatenate(
        [
            0.85 * unit(np.sqrt(blocks.ravel())),
            0.55 * unit(np.sqrt(shades.ravel())),
            0.85 * unit(np.sqrt(edges)),
            0.8 * unit(dct),
        ]
    )
    semantic = vector[_VISUAL_WORDS]
    foreground = _silhouette(np.asarray(thumb, dtype=float) / 255, semantic, ratio)
    if foreground is not None:
        semantic[:16] = unit(0.25 * colors + 0.75 * palette[foreground].mean(axis=0))
    else:
        semantic[:16] = unit(colors)
    semantic[16:21] = 0.55 * np.clip(
        [
            (0.38 - grey.mean()) * 4,
            (grey.mean() - 0.65) * 4,
            (colors[12:15].sum() - 0.65) * 4,
            (0.75 - colors[12:15].sum()) * 2,
            (grey.std() - 0.18) * 5,
        ],
        0,
        1,
    )
    if ratio > 1.1 or ratio < 0.9:
        semantic[21 if ratio > 1.1 else 22] = 0.28
    return unit(vector)


def _audio_features(signal: np.ndarray) -> np.ndarray:
    signal = samples(signal)
    vector = np.zeros(_DIM)
    attrs = vector[_SOUND_WORDS]
    if np.max(abs(signal)) < 1e-5:
        attrs[0] = 1.0
        return vector
    if len(signal) < 1024:
        signal = np.pad(signal, (0, 1024 - len(signal)))
    # At most 128 evenly spaced, overlapping or separated frames per evidence item.
    count = min(128, 1 + (len(signal) - 1024) // 320)
    idx = np.linspace(0, len(signal) - 1024, count, dtype=int)
    frames = signal[_FRAME_IDX[None, :] + idx[:, None]]
    spectrum = np.abs(rfft(frames * _WINDOW, n=2048, axis=1))
    average = spectrum.mean(axis=0)
    if not average.any():
        attrs[0] = 1.0
        return vector
    # Triangular smoothing on a log-frequency grid for perceptual pitch matching.
    left = _LOG_BINS.astype(int)
    frac = _LOG_BINS - left
    bands = np.bincount(left, weights=average * (1 - frac), minlength=192)
    bands += np.bincount(np.minimum(left + 1, 191), weights=average * frac, minlength=192)
    bank = np.add.reduceat(spectrum, np.searchsorted(_FREQUENCY, _CENTERS[::4]), axis=1)
    compressed = np.log1p(100.0 * bank / max(bank.max(), 1e-8))
    # Temporal change and envelope modulation complement stationary spectral similarity.
    variation = compressed.std(axis=0)
    variation[variation < 1e-4] = 0
    envelope = np.sqrt(np.mean(np.square(frames), axis=1))
    centered = envelope - envelope.mean()
    fluctuation = float(envelope.std() / max(envelope.mean(), 1e-8))
    rhythm = np.zeros(32)
    if count > 4 and fluctuation > 0.12:
        hz = np.fft.rfftfreq(count, d=(len(signal) - 1024) / ((count - 1) * 16000))
        rhythm = np.interp(np.arange(1, 33) / 4, hz, np.abs(rfft(centered)), left=0, right=0)
    vector[_AUDIO] = np.concatenate(
        [
            unit(bands),
            0.5 * unit(compressed.mean(axis=0)),
            0.22 * unit(variation),
            0.30 * unit(rhythm),
        ]
    )
    center = float(np.dot(average, _FREQUENCY) / average.sum())
    tonal = np.clip(float(average.max() / average.sum()) * 6.5, 0, 1)
    attrs[1 if center < 280 else 2 if center < 1400 else 3] = 0.45
    attrs[4:7] = [0.32 * tonal, 0.32 * (1 - tonal), 0.4 * min(1.0, fluctuation)]
    return unit(vector)


def _unit_rows(features: np.ndarray) -> np.ndarray:
    return features / np.maximum(np.linalg.norm(features, axis=1, keepdims=True), 1e-8)


def _acoustic_views(matrix: np.ndarray, ids: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return the stored channel and a timbre-focused view with equal per-row energy."""
    wave = matrix[ids, _AUDIO]
    original = np.concatenate((wave, matrix[ids, _SOUND_WORDS]), axis=1)
    energy = wave[:, 192:240]
    # A loud harmonic can otherwise dominate changes in spectral shape or rhythm.
    # Centering the log-energy bands removes their common level. Unlike the
    # stored pitch bins, these views are only used to compare two waveforms.
    balanced = np.concatenate(
        (
            _unit_rows(np.sqrt(np.maximum(wave[:, :192], 0))),
            _unit_rows(energy - energy.mean(axis=1, keepdims=True)),
            _unit_rows(wave[:, 240:288]),
            _unit_rows(wave[:, 288:]),
        ),
        axis=1,
    )
    return original, _unit_rows(balanced) * np.linalg.norm(original, axis=1, keepdims=True)


def _balance_audio(rows: np.ndarray, queries: np.ndarray, dots: np.ndarray) -> None:
    # Only waveforms produce log-energy bands. Text, explicit Hz queries and
    # silence have their own matching semantics and keep the original score.
    bands = slice(_AUDIO.start + 192, _AUDIO.start + 240)
    qids = np.flatnonzero(queries[:, bands].any(axis=1))
    if not qids.size:
        return
    ids = np.flatnonzero(rows[:, bands].any(axis=1))
    if not ids.size:
        return
    base, balanced = _acoustic_views(rows, ids)
    qbase, qbalanced = _acoustic_views(queries, qids)
    delta = np.einsum("ij,kj->ik", balanced, qbalanced, optimize=False)
    delta -= np.einsum("ij,kj->ik", base, qbase, optimize=False)
    # Keep raw spectral agreement as the stronger cue for a noisy excerpt.
    # Both views are bounded by the same audio energy, so this leaves visual
    # and text weights intact.
    dots[np.ix_(ids, qids)] += delta / 3


class LocalEncoder:
    name = "local-v2"
    dimension = _DIM

    @staticmethod
    def tonal_agreement(rows: np.ndarray, queries: np.ndarray) -> np.ndarray:
        """Trust pitch only for concentrated spectra and a sound-only probe."""
        bands = slice(_AUDIO.start, _AUDIO.start + 192)

        def select(matrix):
            spectrum = _unit_rows(matrix[:, bands])
            energy = np.partition(spectrum, -5, axis=1)[:, -5:] ** 2
            return spectrum, np.clip((energy.sum(axis=1) - 0.55) / 0.20, 0, 1)

        right, qweight = select(queries)
        qweight[np.any(queries[:, _IMAGE], axis=1)] = 0
        if not qweight.any():
            return np.zeros((len(rows), len(queries)), dtype=np.float32)
        left, weight = select(rows)
        cosine = np.einsum("ij,kj->ik", left, right)
        return np.clip((cosine - 0.8) / 0.15, 0, 1) * weight[:, None] * qweight

    @staticmethod
    def similarities(rows: np.ndarray, queries: np.ndarray) -> np.ndarray:
        """Cosine on requested channels. An extra soundtrack mustn't bury a frame hit."""

        # A typed query may carry a colour, pitch or sound feature. Only
        # discard trailing channels when *all* their coefficients are zero.
        if queries[:, _TEXT:].any():
            return LocalEncoder._all_channels(rows, queries)

        text, probes = rows[:, :_TEXT], queries[:, :_TEXT]
        requested = np.einsum("ij,ij->i", probes, probes) > 1e-9
        projected = np.einsum("ij,ij->i", text, text)[:, None] * requested
        dots = np.einsum("ij,kj->ik", text, probes, optimize=False)
        return dots / np.sqrt(np.maximum(0.25, projected))

    @staticmethod
    def _all_channels(rows: np.ndarray, queries: np.ndarray) -> np.ndarray:
        def energy(matrix):
            def squared(index):
                return np.einsum("ij,ij->i", matrix[:, index], matrix[:, index])

            return np.stack(
                (
                    squared(slice(0, _TEXT)),
                    squared(_IMAGE) + squared(_VISUAL_WORDS),
                    squared(_AUDIO) + squared(_SOUND_WORDS),
                ),
                axis=1,
            )

        requested = (energy(queries) > 1e-9).astype(np.float32)
        projected = np.einsum("ij,kj->ik", energy(rows), requested, optimize=False)
        dots = np.einsum("ij,kj->ik", rows, queries, optimize=False)
        _balance_audio(rows, queries, dots)
        # Cap amplification for near-silent channels or very sparse text cues.
        return dots / np.sqrt(np.maximum(0.25, projected))

    @staticmethod
    def encode(segments: list[Segment]) -> np.ndarray:
        output = np.zeros((len(segments), _DIM), dtype=np.float32)
        for row, segment in enumerate(segments):
            if text := segment_text(segment):
                output[row] += _text_features(text)
            if segment.frames:
                # Pool the shot and retain evidence of motion even when a preview looks static.
                by_frame = {data: _image_features(data) for data in dict.fromkeys(segment.frames)}
                sequence = np.stack([by_frame[data] for data in segment.frames])
                scene = unit(sequence.mean(axis=0))
                if len(sequence) > 1:
                    motion = np.mean(np.linalg.norm(np.diff(sequence, axis=0), axis=1))
                    scene[_VISUAL_WORDS][24] = 0.35 * min(1.0, motion * 2)
                    scene[_VISUAL_WORDS][25] = 0.35 * max(0.0, 1 - motion * 2)
                if segment.image is not None:
                    image = by_frame.get(segment.image)
                    scene += 0.5 * (image if image is not None else _image_features(segment.image))
                output[row] += unit(scene)
            elif segment.image is not None:
                output[row] += _image_features(segment.image)
            if segment.audio is not None:
                audio = _audio_features(segment.audio)
                # Silent soundtracks carry no discriminating information for visual matches.
                silent = (segment.image or segment.frames) and audio[_SOUND_WORDS][0]
                weight = 0.1 if silent else 1.0
                output[row] += weight * audio
            if not output[row].any():
                raise ValueError("Provide text, an image, or an audio waveform")
        return output
