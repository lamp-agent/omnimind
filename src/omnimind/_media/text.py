"""Text, Markdown, static HTML and subtitle readers."""

from __future__ import annotations

import re
from collections.abc import Iterator
from html.parser import HTMLParser
from pathlib import Path

from ..types import Segment
from .common import Limits, MediaError
from .vtt import TIMESTAMP, voice_turns

_BOUNDARY = re.compile(r"\n\n+|\n|[。！？；…]|[.!?;]\s+|\s")
_NOTE = re.compile(r"^[ \t\n]*NOTE(?:[ \t\n]|$)")
_CUE = re.compile(
    r"^(?P<start>(?:\d+:)?\d{2}:\d{2}[.,]\d{3})\s+-->\s+"
    r"(?P<end>(?:\d+:)?\d{2}:\d{2}[.,]\d{3})(?:[ \t].*)?$",
    re.MULTILINE,
)


class VisibleHTML(HTMLParser):
    """Extract static visible text without fetching or executing page resources."""

    _hidden = {"script", "style", "template", "noscript", "svg"}
    _block = {"br", "p", "div", "li", "tr", "h1", "h2", "h3", "h4", "section"}

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.hidden: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self._hidden:
            self.hidden.append(tag)
        if self.hidden:
            return
        if tag in self._block:
            self.parts.append("\n")
        if tag in {"td", "th"}:
            self.parts.append(" ")
        if tag == "img" and (alt := dict(attrs).get("alt")):
            self.parts.append(alt)

    def handle_endtag(self, tag: str) -> None:
        if self.hidden and tag == self.hidden[-1]:
            self.hidden.pop()
        if not self.hidden and tag in self._block:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.hidden:
            self.parts.append(data)


def _plain_html(raw: str, *, webvtt: bool = False) -> str:
    if webvtt:
        # Remove cue timing markup before decoding entities so escaped text stays literal.
        raw = TIMESTAMP.sub("", raw)
    parser = VisibleHTML()
    parser.feed(raw)
    parser.close()
    return re.sub(r"[ \t]+", " ", "".join(parser.parts))


def subtitle_turns(raw: str, *, webvtt: bool, limit: int) -> Iterator[tuple[str, str | None]]:
    turns = voice_turns(raw, limit) if webvtt else ((raw, None),)
    for markup, voice in turns:
        body = _plain_html(markup.replace("\x00", ""), webvtt=webvtt)
        if body.strip():
            yield body, voice


def chunks(
    body: str,
    *,
    width: int = 1000,
    overlap: int = 120,
    page: int | None = None,
    meta: dict | None = None,
) -> Iterator[Segment]:
    """Prefer paragraph boundaries, then sentences. Track original Unicode offsets."""
    start = 0
    while start < len(body):
        stop = min(start + width, len(body))
        if stop < len(body):
            candidates = {}
            for marker in _BOUNDARY.finditer(body, start + width // 2, stop):
                sep = marker[0]
                rank = (
                    3
                    if sep.startswith("\n\n")
                    else 2
                    if sep.startswith("\n")
                    else int(not sep.isspace())
                )
                candidates[rank] = marker.end()
            stop = candidates[max(candidates)] if candidates else stop
        raw = body[start:stop]
        text = raw.strip()
        if text:
            left = start + len(raw) - len(raw.lstrip())
            yield Segment(
                text=text,
                page=page,
                meta={**(meta or {}), "char_start": left, "char_end": left + len(text)},
            )
        if stop == len(body):
            break
        start = max(start + 1, stop - overlap)


def _decode(data: bytes) -> str:
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        text = data.decode("utf-16")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("gb18030")
    if "\x00" in text or any(ord(c) < 32 and c not in "\r\t\n\f" for c in text):
        raise MediaError("Expected a text file")
    return text


def _seconds(timestamp: str) -> float:
    pieces = timestamp.replace(",", ".").split(":")
    return (
        float(pieces[-1])
        + 60 * int(pieces[-2])
        + (3600 * int(pieces[0]) if len(pieces) == 3 else 0)
    )


def read_text(path: Path, limits: Limits) -> Iterator[Segment]:
    with path.open("rb") as f:
        data = f.read(limits.text_bytes + 1)
    if len(data) > limits.text_bytes:
        raise MediaError("Text file exceeds byte budget")
    raw = _decode(data)
    suffix = path.suffix.lower()
    if suffix in {".html", ".htm"}:
        yield from chunks(_plain_html(raw), meta={"kind": "html"})
    elif suffix in {".vtt", ".srt"}:
        cue_index = 0
        for block in re.split(r"\n[ \t]*\n", raw.replace("\r\n", "\n").replace("\r", "\n")):
            if suffix == ".vtt" and _NOTE.match(block):
                continue
            match = _CUE.search(block)
            if match is None:
                continue
            begin, end = (_seconds(match[key]) for key in ("start", "end"))
            if not 0 <= begin < end <= limits.seconds:
                raise MediaError("Invalid subtitle timing")
            for body, voice in subtitle_turns(
                block[match.end() :], webvtt=suffix == ".vtt", limit=limits.segments
            ):
                meta = {"kind": "subtitle", "cue_index": cue_index}
                if voice:
                    meta["voice"] = voice
                cue_index += 1
                for part in chunks(body, meta=meta):
                    part.start, part.end = begin, end
                    yield part
    else:
        yield from chunks(raw)
