"""Time-aligned, bounded media decoding; all timestamps use the common file clock."""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

import av
import numpy as np

from ..types import Segment
from .common import Limits, MediaError, check_size, jpeg
from .subtitles import annotated, select_track

RATE = 16_000
_AUDIO_SECONDS = 8
_OVERLAP_SECONDS = 0.5
_MAX_SHOT = 4
_SCAN_HZ = 6
_AUDIO_FORMATS = {
    ".aac": "aac",
    ".flac": "flac",
    ".m4a": "mov",
    ".mp3": "mp3",
    ".oga": "ogg",
    ".ogg": "ogg",
    ".opus": "ogg",
    ".wav": "wav",
    ".wma": "asf",
}
_VIDEO_FORMATS = {
    ".mp4": "mov",
    ".mov": "mov",
    ".m4v": "mov",
    ".mkv": "matroska",
    ".webm": "matroska",
    ".avi": "avi",
    ".mpeg": "mpeg",
    ".mpg": "mpeg",
    ".flv": "flv",
    ".wmv": "asf",
}
AUDIO = frozenset(_AUDIO_FORMATS)
VIDEO = frozenset(_VIDEO_FORMATS)


@contextmanager
def _open(path: Path, limits: Limits):
    # Pass a file-like object, never an FFmpeg URL. Exclude playlist demuxers and
    # nested protocols. A content-addressed object may have no extension.
    demuxer = (_AUDIO_FORMATS | _VIDEO_FORMATS).get(path.suffix.lower())
    with (
        path.open("rb") as f,
        av.open(
            f,
            mode="r",
            format=demuxer,
            container_options={
                "protocol_whitelist": "pipe",
                "format_whitelist": ",".join(
                    sorted(set((*_AUDIO_FORMATS.values(), *_VIDEO_FORMATS.values())))
                ),
            },
        ) as container,
    ):
        if len(container.streams) > 128:
            raise MediaError("Too many media streams")
        if container.duration is not None and container.duration > limits.seconds * av.time_base:
            raise MediaError("Media duration exceeds budget")
        yield container


def _origin(container) -> float:
    if container.start_time is not None:
        return container.start_time / av.time_base
    return min(
        (
            float(s.start_time * s.time_base)
            for s in container.streams
            if s.time_base is not None and s.start_time is not None
        ),
        default=0.0,
    )


def _time(frame, origin: float, fallback: float) -> float:
    if frame.pts is None or frame.time_base is None:
        return fallback
    return float(frame.pts * frame.time_base) - origin


def _blocks(container, limits: Limits, seek: float = 0.0) -> Iterator[tuple[int, np.ndarray]]:
    """Yield mono blocks keyed by absolute output sample number. Preserve track offsets."""
    if not container.streams.audio:
        return
    stream = container.streams.audio[0]
    origin = _origin(container)
    if seek >= 1:
        container.seek(round((seek + origin - 1) * av.time_base), backward=True)
    if stream.codec_context.channels > 64:
        raise MediaError("Audio has too many channels")
    resampler = av.AudioResampler(format="fltp", layout="mono", rate=RATE)

    def frames():
        for i, frame in enumerate(container.decode(stream)):
            if i >= limits.frames:
                raise MediaError("Audio frame budget exceeded")
            yield from resampler.resample(frame)
        yield from resampler.resample(None)

    fallback = 0
    total = 0
    for frame in frames():
        part = frame.to_ndarray()[0]
        left = round(_time(frame, origin, fallback / RATE) * RATE)
        # Match coarse container ticks that jitter by less than one millisecond.
        if fallback and abs(left - fallback) <= RATE // 1000:
            left = fallback
        fallback = left + len(part)
        total += len(part)
        if max(total, fallback) > limits.seconds * RATE + RATE // 4:
            raise MediaError("Audio sample budget exceeded")
        if left < 0:
            part, left = part[-left:], 0
        if len(part):
            data = np.nan_to_num(part, copy=True)
            yield left, np.clip(data, -1.0, 1.0)


class _AudioCursor:
    """Sequential windows over timestamped blocks, retaining only the next block."""

    def __init__(self, blocks: Iterator[tuple[int, np.ndarray]]):
        self._blocks = blocks
        self.current = next(blocks, None)

    def take(self, left: int, right: int) -> tuple[np.ndarray | None, int]:
        if not self.current or self.current[0] >= right:
            return None, left
        audio = np.zeros(right - left, dtype=np.float32)
        written = left
        while self.current is not None:
            at, samples = self.current
            if at >= right:
                break
            lo, hi = max(left, at), min(right, at + len(samples))
            if hi > lo:
                audio[lo - left : hi - left] = samples[lo - at : hi - at]
                written = max(hi, written)
            if at + len(samples) > right:
                self.current = (right, samples[right - at :])
                break
            self.current = next(self._blocks, None)
        return (audio if written > left else None), written


def audio_clip(path: Path, start: float, end: float) -> np.ndarray | None:
    """Decode one requested time range as mono float32, without reading the whole asset."""
    if not (math.isfinite(start) and math.isfinite(end) and 0 <= start < end <= start + 30):
        raise MediaError("Expected a positive audio interval of at most 30 seconds")
    try:
        limits = Limits()
        with _open(path, limits) as container:
            reader = _AudioCursor(_blocks(container, limits, seek=start))
            left = round(start * RATE)
            audio, last = reader.take(left, round(end * RATE))
            return audio[: last - left] if audio is not None else None
    except MediaError:
        raise
    except Exception as exc:
        raise MediaError("Cannot read audio clip") from exc


def _audio_boundary(data: np.ndarray) -> tuple[int, str]:
    """Prefer long pauses and persistent changes over splitting at a fixed boundary."""
    cap = _AUDIO_SECONDS * RATE
    fallback = (cap, "window") if len(data) > cap else (len(data), "end")
    if len(data) < RATE * 3:
        return fallback

    # A 50 ms analysis hop gives 20 Hz frequency bins. Require half a second of
    # consistent timbre on both sides of a transition to avoid splitting at transients.
    n = RATE // 20
    frames = data[: len(data) // n * n].reshape(-1, n)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    threshold = max(0.001, float(rms.max()) * 0.035)
    quiet = rms <= threshold
    edges = np.diff(quiet.astype(np.int8))
    starts = np.flatnonzero(edges == 1) + 1
    ends = np.flatnonzero(edges == -1) + 1
    if quiet[0]:
        ends = ends[1:]
    for start, end in reversed(list(zip(starts, ends, strict=False))):
        middle = int((start + end) // 2) * n
        if end - start >= 7 and RATE * 2 <= middle <= min(cap, len(data) - RATE):
            return middle, "pause"

    spectra = np.abs(np.fft.rfft(frames * np.hanning(n), axis=1))
    spectra /= np.maximum(np.linalg.norm(spectra, axis=1, keepdims=True), 1e-9)
    # Running ten-hop spectral means. Their L2 norms approach one only if the
    # individual normalized observations agree, unlike speech or broadband noise.
    sums = np.cumsum(np.pad(spectra, ((1, 0), (0, 0))), axis=0)
    mean = (sums[10:] - sums[:-10]) / 10
    left, right = mean[:-10], mean[10:]
    scores = np.minimum(np.linalg.norm(left, axis=1), np.linalg.norm(right, axis=1))
    scores -= np.sum(left * right, axis=1)
    candidates = np.flatnonzero(scores > 0.94) + 10
    for i in candidates:
        if RATE * 2 <= i * n <= min(cap, len(data) - RATE) and not quiet[i - 1 : i + 1].any():
            return int(i * n), "acoustic_change"
    return fallback


def _soundtrack(container, limits: Limits) -> Iterator[Segment]:
    reader = _AudioCursor(_blocks(container, limits))
    pending = np.empty(0, dtype=np.float32)
    left = 0
    while reader.current is not None or pending.size:
        if not pending.size and reader.current is not None:
            left = reader.current[0]
        # Keep a one-second lookahead for acoustic changes near the boundary.
        at = left + pending.size
        sound, end = reader.take(at, left + (_AUDIO_SECONDS + 1) * RATE)
        if sound is not None:
            pending = np.concatenate((pending, sound[: end - at]))
        if not pending.size:
            break
        length, reason = _audio_boundary(pending)
        yield Segment(
            modality="audio",
            audio=pending[:length].copy(),
            start=left / RATE,
            end=(left + length) / RATE,
            meta={"sample_rate": RATE, "kind": "audio_window", "cut": reason},
        )
        advance = length - (int(RATE * _OVERLAP_SECONDS) if reason == "window" else 0)
        left += advance
        pending = pending[advance:]


def _frame_stats(frame) -> tuple[np.ndarray, np.ndarray, float]:
    # Low-resolution stats cost the same for portrait, HD and 4K input.
    rgb = frame.reformat(width=48, height=32, format="rgb24").to_ndarray().astype(np.float32)
    histogram = (
        np.stack(
            [
                np.bincount(plane.astype(np.uint8).ravel() // 16, minlength=16)
                for plane in rgb.transpose(2, 0, 1)
            ]
        )
        / rgb.size
    )
    sharpness = float(np.abs(rgb[1:] - rgb[:-1]).mean() + np.abs(rgb[:, 1:] - rgb[:, :-1]).mean())
    quality = sharpness + min(32, float(rgb.std())) * 0.5
    return rgb, histogram, quality


def _is_cut(before: tuple, now: tuple, history: deque) -> bool:
    """Detect foreground replacements even when the background stays still.

    Reject small motions of edges by measuring the fraction of changed spatial cells.
    Require a jump over recent motion in addition to the fixed global transition rule.
    """
    delta = np.abs(before[0] - now[0]).mean(axis=-1)
    pixels = float(delta.mean())
    histogram = float(np.abs(before[1] - now[1]).sum()) / 2
    baseline = float(np.median(history)) if history else 0.0
    history.append(pixels)
    if (histogram > 0.35 and pixels >= 35) or pixels > 96:
        return True
    if pixels < max(10.0, 3.0 * baseline) or histogram < 0.065:
        return False
    changed = (delta > 34.0).reshape(8, 4, 12, 4).mean(axis=(1, 3))
    return bool(np.count_nonzero(changed >= 0.38) >= 10)


def _preview(frame, limits: Limits) -> bytes:
    ratio = min(1.0, limits.preview_edge / max(frame.width, frame.height))
    img = frame.reformat(
        width=max(1, round(ratio * frame.width)),
        height=max(1, round(ratio * frame.height)),
        format="rgb24",
    ).to_image()
    rotation = getattr(frame, "rotation", 0)
    if rotation:
        img = img.rotate(rotation, expand=True)
    return jpeg(img, limits)


def _shots(video, stream, audio: _AudioCursor, limits: Limits) -> Iterator[Segment]:
    """Emit one visual representative and its synchronised waveform per scene/window."""
    check_size(stream.codec_context.width, stream.codec_context.height, limits)
    offset = _origin(video)
    step = 1 / float(stream.average_rate or 25)
    previous = best = None
    motion = deque(maxlen=8)
    at = start = end = sample = 0.0
    quality = -1.0
    best_time = 0.0
    frames: list[bytes] = []
    times: list[float] = []
    small = replace(limits, preview_edge=min(512, limits.preview_edge))

    def emit(until: float, reason: str) -> Segment:
        image = _preview(best, limits)
        sound, _ = audio.take(round(start * RATE), round(until * RATE))
        info = {
            "kind": "shot",
            "frame_time": best_time,
            "cut": reason,
            "frame_times": times.copy(),
            "width": best.width,
            "height": best.height,
        }
        if sound is not None:
            info["sample_rate"] = RATE
        return Segment(
            modality="video",
            image=image,
            audio=sound,
            start=start,
            end=until,
            meta=info,
            frames=tuple(frames),
        )

    for i, frame in enumerate(video.decode(stream)):
        if i >= limits.frames:
            raise MediaError("Video frame budget exceeded")
        check_size(frame.width, frame.height, limits)
        at = max(0.0, _time(frame, offset, end))
        duration = getattr(frame, "duration", 0)
        delta = float(duration * frame.time_base) if duration and frame.time_base else step
        if delta <= 0 or max(delta, at - end if best is not None else 0) > 30:
            raise MediaError("Invalid or excessively sparse video clock")
        end = max(end, at + delta)
        if end > limits.seconds + 0.25:
            raise MediaError("Video duration exceeds budget")
        if at + 1e-6 < sample:
            continue
        sample = max(at, sample + 1 / _SCAN_HZ) if sample > 0 else at + 1 / _SCAN_HZ
        stats = _frame_stats(frame)
        if best is None:
            start = at
        else:
            age = at - start
            cut = _is_cut(previous, stats, motion) and age >= 0.25
            if cut:
                motion.clear()
            if cut or age >= _MAX_SHOT - 1e-6:
                yield emit(at, "scene" if cut else "window")
                start, quality = at, -1.0
                frames.clear()
                times.clear()
        if len(frames) < 8 and at + 1e-6 >= start + 0.5 * len(frames):
            frames.append(_preview(frame, small))
            times.append(at)
        previous = stats
        if stats[2] > quality:
            best, best_time, quality = frame, at, stats[2]
    if best is not None and end > start:
        yield emit(end, "end")


def _segments(media, path, limits):
    # Audio-only WebM and MP4 are legal. Ignore static album art in audio containers.
    if not media.streams.video or path.suffix.lower() in AUDIO:
        yield from _soundtrack(media, limits)
        return
    stream = media.streams.video[0]
    if media.streams.audio:
        # Independent streaming iterators avoid assuming any particular packet interleave.
        with _open(path, limits) as tracks:
            yield from _shots(media, stream, _AudioCursor(_blocks(tracks, limits)), limits)
    else:
        yield from _shots(media, stream, _AudioCursor(iter(())), limits)


def read_av(path: Path, limits: Limits) -> Iterator[Segment]:
    with _open(path, limits) as media:
        segments = _segments(media, path, limits)
        track = select_track(media)
        if track is None:
            yield from segments
        else:
            with _open(path, limits) as cues:
                yield from annotated(segments, cues, track, _origin(media), limits)
