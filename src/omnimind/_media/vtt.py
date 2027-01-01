"""Separate explicit WebVTT voice spans before rendering visible cue text."""

from __future__ import annotations

import re
from collections.abc import Iterator
from html import unescape
from html.entities import html5
from itertools import chain

from .common import MediaError

TIMESTAMP = re.compile(r"<(?:[0-9]{2,}:)?[0-5][0-9]:[0-5][0-9]\.[0-9]{3}>")
# Recognize even invalid voice boundaries for splitting. Only a strictly valid
# opening tag and a complete cue can establish who said the enclosed words.
_BOUNDARY = re.compile(r"</?[vV](?=[.\s/>])[^<>]*>")
_CLASSES = r"(?:\.[^.\s<>/]+)*"
_OPEN = re.compile(rf"<v({_CLASSES})[ \t]([^\r\n\f<>]*)>")
_TAG = re.compile(r"<[^<>]*>")
_STYLE = re.compile(rf"<(b|i|u|c|ruby|rt){_CLASSES}>")
_LANG = re.compile(rf"<lang{_CLASSES}[ \t]+[a-zA-Z0-9-]+[ \t]*>")
_REFERENCE = re.compile(r"&(?:(?:#[0-9]+|#[xX][0-9a-fA-F]+|[a-zA-Z][a-zA-Z0-9]*);)?")


def _reference(match: re.Match) -> str:
    # HTML's tolerant decoder accepts prefixes of invalid names (e.g. &notit;).
    # Require a complete reference, including the semicolon, even in classes.
    raw = match[0]
    if raw.startswith("&#"):
        return unescape(raw) or "\ufffd"
    return html5[raw[1:]]


def _valid_classes(value: str) -> bool:
    try:
        return all(
            part.isprintable() and "\ufffd" not in part
            for part in map(_reference, _REFERENCE.finditer(value))
        )
    except (KeyError, ValueError):
        return False


def _label(tag: str) -> str | None:
    match = _OPEN.fullmatch(tag)
    if not match or not _valid_classes(match[1]) or match[2].rstrip(" \t").endswith("/"):
        return None
    # HTML decoding can silently discard numeric control references. Never
    # turn a damaged or overlong name into a shorter, different speaker.
    try:
        name = _REFERENCE.sub(_reference, match[2])
    except (KeyError, ValueError):
        return None
    name = re.sub(r"[ \t]+", " ", name).strip(" ")
    if 1 <= len(name) <= 80 and name.isprintable() and "\ufffd" not in name:
        return name
    return None


def _balanced(body: str) -> bool:
    """Only complete nested cue styles and inline timestamps may surround words."""
    stack = []
    offset = 0
    if "-->" in body:
        return False
    for tag in _TAG.finditer(body):
        if body.find("<", offset, tag.start()) != -1:
            return False
        offset = tag.end()
        token = tag[0]
        if TIMESTAMP.fullmatch(token):
            continue
        if "&" in token and not _valid_classes(token):
            return False
        if stack and token == f"</{stack[-1]}>":
            stack.pop()
        elif len(stack) >= 64:
            return False
        elif style := _STYLE.fullmatch(token):
            stack.append(style[1])
        elif _LANG.fullmatch(token):
            stack.append("lang")
        else:
            return False
    return not stack and body.find("<", offset) == -1


def voice_turns(raw: str, limit: int) -> Iterator[tuple[str, str | None]]:
    """An ambiguous cue retains its words and turn boundaries without attribution."""
    markers = _BOUNDARY.finditer(raw)
    first = next(markers, None)
    if first is None:
        yield raw, None
        return

    # Validate the whole cue before emitting its first turn. A final unsigned
    # line or a second unclosed voice invalidates attribution throughout.
    turns = []
    valid = True
    voice = None
    offset = opened = 0
    for marker in chain((first,), markers, (None,)):
        body = raw[offset : marker.start() if marker else len(raw)]
        if body.strip(" \t\r\n"):
            if len(turns) >= limit:
                raise MediaError("Subtitle turn budget exceeded")
            turns.append((body, voice))
            if voice is None or not _balanced(body):
                valid = False
        if marker is None:
            break
        offset = marker.end()
        if marker[0] == "</v>":
            if voice is None:
                valid = False
            voice = None
        else:
            opened += 1
            label = _label(marker[0])
            if voice is not None or label is None:
                valid = False
            voice = label

    if voice is not None and opened != 1:
        valid = False
    for body, name in turns:
        yield body, name if valid else None
