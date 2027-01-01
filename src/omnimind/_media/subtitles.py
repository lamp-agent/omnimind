"""Associate embedded text subtitles with their original media time ranges."""

from __future__ import annotations

import re
from collections.abc import Iterator

from ..types import Segment
from .common import Limits, MediaError
from .text import subtitle_turns

_DECODERS = {"subrip", "srt", "webvtt", "mov_text", "ass", "ssa", "text"}
_MAX_ACTIVE = 128


def select_track(container) -> int | None:
    for stream in container.streams.subtitles:
        if stream.codec_context and stream.codec_context.name in _DECODERS:
            return stream.index
    return None


def _payload(codec: str, raw: bytes) -> str:
    if codec == "mov_text":
        raw = raw[2 : 2 + int.from_bytes(raw[:2], "big")]
    text = raw.decode("utf-8", errors="replace")
    if codec in {"ass", "ssa"}:
        # Matroska ASS packets start with read order, layer, style and positioning fields.
        text = text.split(",", 8)[-1]
        text = re.sub(r"\{[^{}]*\}", "", text).replace(r"\N", "\n").replace(r"\h", " ")
    return text


def _cues(container, index: int, origin: float, limits: Limits) -> Iterator[dict]:
    stream = container.streams[index]
    codec = stream.codec_context.name
    total = rows = 0
    for i, packet in enumerate(container.demux(stream)):
        if packet.pts is None or not packet.time_base or not packet.size:
            continue
        total += packet.size
        if i >= limits.rows or total > limits.text_bytes or packet.size > 65536:
            raise MediaError("Subtitle track too large")
        start = float(packet.pts * packet.time_base) - origin
        duration = float((packet.duration or 0) * packet.time_base)
        if duration <= 0 or start + duration <= 0:
            continue
        raw = _payload(codec, bytes(packet))
        for body, voice in subtitle_turns(
            raw, webvtt=codec == "webvtt", limit=min(limits.rows - rows, _MAX_ACTIVE)
        ):
            rows += 1
            if rows > limits.rows:
                raise MediaError("Subtitle track too large")
            cue = {"start": max(0.0, start), "end": start + duration, "text": body.strip()}
            if voice:
                cue["voice"] = voice
            yield cue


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
                if len(active) > _MAX_ACTIVE:
                    raise MediaError("Too many overlapping subtitle cues")
            following = next(cues, None)
        if active:
            if sum(len(cue["text"]) for cue in active) > 32768:
                raise MediaError("Subtitle text budget exceeded")
            segment.meta["subtitles"] = active
            segment.text = "\n".join(dict.fromkeys(cue["text"] for cue in active))
        yield segment
