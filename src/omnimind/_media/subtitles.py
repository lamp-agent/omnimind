"""Associate embedded text subtitles with their original media time ranges."""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..types import Segment
from .common import Limits, MediaError
from .text import _plain_html

_DECODERS = {"subrip", "srt", "webvtt", "mov_text", "ass", "ssa", "text"}


def select_track(container) -> int | None:
    for stream in container.streams.subtitles:
        if stream.codec_context and stream.codec_context.name in _DECODERS:
            return stream.index
    return None


def _payload(codec: str, raw: bytes) -> str:
    if codec == "mov_text":
        raw = raw[2 : 2 + int.from_bytes(raw[:2], "big")]
    text = raw.decode("utf-8", errors="replace").replace("\x00", "")
    if codec in {"ass", "ssa"}:
        # Matroska ASS packets start with read order, layer, style and positioning fields.
        text = text.split(",", 8)[-1]
        text = re.sub(r"\{[^{}]*\}", "", text).replace(r"\N", "\n").replace(r"\h", " ")
    return _plain_html(text, webvtt=codec == "webvtt").strip()


def _cues(container, index: int, origin: float, limits: Limits) -> Iterator[dict]:
    stream = container.streams[index]
    codec = stream.codec_context.name
    total = 0
    for i, packet in enumerate(container.demux(stream)):
        if packet.pts is None or not packet.time_base or not packet.size:
            continue
        total += packet.size
        if i >= limits.rows or total > limits.text_bytes or packet.size > 65536:
            raise MediaError("Subtitle track too large")
        start = float(packet.pts * packet.time_base) - origin
        duration = float((packet.duration or 0) * packet.time_base)
        text = _payload(codec, bytes(packet))
        if text and duration > 0 and start + duration > 0:
            yield {"start": max(0.0, start), "end": start + duration, "text": text}


def annotated(
    segments: Iterator[Segment], container, track: int, origin: float, limits: Limits
) -> Iterator[Segment]:
    """Streaming interval join. Carry cues across overlapping windows and scene cuts."""
    cues = _cues(container, track, origin, limits)
    following = next(cues, None)
    active: list[dict] = []
    for segment in segments:
        active = [cue for cue in active if cue["end"] > segment.start]
        while following and following["start"] < segment.end:
            if following["end"] > segment.start:
                active.append(following)
                if len(active) > 128:
                    raise MediaError("Too many overlapping subtitle cues")
            following = next(cues, None)
        if active:
            if sum(len(cue["text"]) for cue in active) > 32768:
                raise MediaError("Subtitle text budget exceeded")
            segment.meta["subtitles"] = active
            segment.text = "\n".join(dict.fromkeys(cue["text"] for cue in active))
        yield segment
