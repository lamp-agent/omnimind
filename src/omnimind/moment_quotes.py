"""Locate phrases in timed speech and subtitle records without calling a model."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Literal

from pydantic import Field, field_validator, model_validator

from . import lexical
from ._media.common import Limits
from .evidence_review import _edge, _Identifier, _Selection, _where
from .storage import FIELDS, JOIN, hit_view

if TYPE_CHECKING:
    from .storage import Catalog
    from .types import Principal


_CANDIDATES = 1024
_MAX_TIME = Limits().seconds + 0.25
_HAN_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")


class MomentQuoteRequest(_Selection):
    phrase: str = Field(min_length=2, max_length=160)
    channel: Literal["any", "speech", "subtitle"] = "any"
    voice: str | None = Field(
        None, min_length=1, max_length=80, description="Exact WebVTT voice label, case sensitive"
    )
    match: Literal["literal", "words", "han"] = "literal"
    evidence_ids: list[_Identifier] | None = Field(None, min_length=1, max_length=6)
    limit: int = Field(5, ge=1, le=20)

    @field_validator("phrase")
    @classmethod
    def literal(cls, value):
        if not value.isprintable() or value.strip() != value or not lexical.tokens(value):
            raise ValueError("Use a printable phrase containing a word or number")
        return value

    @field_validator("voice")
    @classmethod
    def subtitle_label(cls, value):
        if value is None:
            return None
        if value != value.strip() or not value.isprintable():
            raise ValueError("Use a printable WebVTT voice label without surrounding spaces")
        return re.sub(" +", " ", value)

    @field_validator("evidence_ids")
    @classmethod
    def distinct(cls, values):
        if values and len(set(values)) != len(values):
            raise ValueError("Choose different evidence IDs")
        return values

    @model_validator(mode="after")
    def check_options(self):
        if self.voice is not None and self.channel == "speech":
            raise ValueError("A WebVTT voice label requires subtitles")
        if self.match == "han" and (len(self.phrase) < 4 or not _HAN_RUN.fullmatch(self.phrase)):
            raise ValueError("Use 4–160 consecutive Han characters for this match mode")
        return self


# A comma in a number, code, contraction, acronym or negative expression can
# change the meaning. Only relax pauses in simple lowercase English word runs.
_PAUSE = r"(?:[ \t]*[,，][ \t]+|[ \t]+)"
_NEGATIVE = re.compile(
    r"\b(?:no|not|never|none|neither|nor|cannot|without|nothing|nobody|nowhere)\b|n['’]t\b",
    re.IGNORECASE,
)
_WORD = re.compile(r"[a-z]{2,}|a")


def _phrase(value: str, mode: str = "literal") -> re.Pattern:
    if mode == "han":
        return re.compile(re.escape(lexical.norm(value)))
    # Do not match the E17 part of X-E17, E170 or E17.2. Chinese labels
    # can touch an ASCII code. Consecutive spaces and line breaks are equivalent.
    alnum = "[a-zA-Z0-9]"
    join = "[-_./'’]"
    left = rf"(?<!{alnum})(?<!{alnum}{join})" if re.match(alnum, value[0]) else ""
    right = rf"(?!{alnum}|{join}{alnum})" if re.match(alnum, value[-1]) else ""
    space = r"\s+" if mode == "literal" else r"[ \t]+"
    literal = left + space.join(re.escape(piece) for piece in value.split()) + right
    if mode == "words":
        parts = re.split(_PAUSE, value)
        if (
            len(parts) >= 2
            and all(_WORD.fullmatch(p) for p in parts)
            and not _NEGATIVE.search(value)
        ):
            # Keep literal precedence. The second branch is case-sensitive and
            # runs over the original text so both offsets and spelling survive.
            relaxed = (
                r"(?<![\w./'’#@\u2010-\u2015-])"
                + _PAUSE.join(parts)
                + r"(?![\w/'’#@\u2010-\u2015-]|\.\w)"
            )
            return re.compile(rf"(?ai:{literal})|(?P<normalized>{relaxed})")
    return re.compile(literal, re.ASCII | re.IGNORECASE)


def _candidates(db, who, request):
    where, args = _where(who, request)
    ids = request.evidence_ids
    if ids:
        # Reject the whole selection before evaluating any matched text.
        placeholders = ",".join("?" for _ in ids)
        rows = db.execute(
            f"SELECT {FIELDS} FROM {JOIN} WHERE {where} AND c.id IN ({placeholders})",
            [*args, *ids],
        )
        found = {r["id"]: {**hit_view(r), "segments": r["segments"]} for r in rows}
        if len(found) != len(ids):
            raise KeyError("Evidence unavailable")
        if not all(
            h["modality"] in ("audio", "video") or h["meta"].get("kind") == "subtitle"
            for h in found.values()
        ):
            raise ValueError("Choose only audio, video or subtitle evidence")
        for eid in ids:
            yield found[eid]
        return

    # Preserve punctuation for the literal check below. The catalog's FTS text
    # also contains OCR and captions, so a raw FTS match is never a timed quote.
    terms = sorted(dict.fromkeys(lexical.tokens(request.phrase)), key=len, reverse=True)[:12]
    expression = " AND ".join(f'"{word}"' for word in terms)
    rows = db.execute(
        f"""SELECT {FIELDS} FROM words JOIN chunks c ON words.rowid=c.seq
        JOIN documents d ON d.id=c.doc WHERE words MATCH ? AND {where}
        AND c.modality IN ('audio','video','text') AND c.start >= 0 AND c.end > c.start
        ORDER BY words.rowid ASC LIMIT ?""",
        [f"body : ({expression})", *args, _CANDIDATES + 1],
    )
    for row in rows:
        yield {**hit_view(row), "segments": row["segments"]}


def _valid(start, end):
    return (
        type(start) in (int, float) and type(end) in (int, float) and 0 <= start < end <= _MAX_TIME
    )


def _words(row):
    """Use word timings only when they account for the complete utterance in order."""
    text = row["text"]
    lower = row["start"]
    offset = 0
    words = []
    alignment = row.get("words")
    if not isinstance(alignment, list):
        return []
    for word in alignment:
        if not isinstance(word, dict):
            return []
        token = word.get("text")
        start, end = word.get("start"), word.get("end")
        while offset < len(text) and text[offset].isspace():
            offset += 1
        if (
            not isinstance(token, str)
            or not token.strip()
            or not text.startswith(token, offset)
            or not _valid(start, end)
            or not lower <= start < end <= row["end"]
        ):
            return []
        words.append((offset, offset + len(token), start, end))
        lower = end
        offset += len(token)
    return [] if text[offset:].strip() else words


def _timed(hit, channel):
    if hit["modality"] == "text":
        if channel != "speech" and hit["meta"].get("kind") == "subtitle":
            yield "subtitle", hit
        return
    for source, field in (("speech", "utterances"), ("subtitle", "subtitles")):
        entries = hit["meta"].get(field)
        if channel in ("any", source) and isinstance(entries, list):
            for row in entries:
                if isinstance(row, dict):
                    yield source, row


def _aligned_pause(text, left, right, span):
    """Require one timestamp per word, in source order, even with attached punctuation."""
    tokens = list(_WORD.finditer(text, left, right))
    return len(span) == len(tokens) and all(
        a <= token.start() < token.end() <= b
        for (a, b, _, _), token in zip(span, tokens, strict=True)
    )


def _han_spans(text, phrase, pattern):
    """Compare contiguous Han text, always indexing the original timed row."""
    width = len(phrase)
    for run in _HAN_RUN.finditer(text):
        original = run[0]
        if len(original) < width:
            continue
        # Convert whole runs for context (e.g. 乾隆). Non-Han text outside a
        # run may expand under Unicode normalization and must not move a word.
        simplified = lexical.norm(original)
        left = 0
        while left + width <= len(original):
            right = left + width
            changed = not original.startswith(phrase, left)
            if changed and (
                len(original) != len(simplified)
                or not pattern.fullmatch(simplified, left, right)
                or not pattern.fullmatch(lexical.norm(original[left:right]))
            ):
                left += 1
                continue
            yield run.start() + left, run.start() + right, changed
            left = right


def _spans(db, hit, row, pattern, request, words):
    text = row["text"]
    if request.match == "han":
        yield from _han_spans(text, request.phrase, pattern)
        return
    # Very long external subtitle cues are split into overlapping chunks.
    # Check the true neighbours so an edge never turns E170 into E17.
    if row is hit:
        prefix = _edge(db, hit, before=True)
        suffix = _edge(db, hit, before=False)
        offset = len(prefix)
        content = prefix + text + suffix
    else:
        offset = 0
        content = text
    for match in pattern.finditer(content, offset):
        if match.end() > offset + len(text):
            break
        if len(match[0]) > 320:
            continue
        normalized = match.lastgroup == "normalized"
        if request.match == "words" and not words and pattern.search(content, match.start() + 1):
            break  # Repeated occurrences in this cue share a single timestamp.
        if normalized and _NEGATIVE.search(content):
            continue
        yield match.start() - offset, match.end() - offset, normalized


def _voice(hit, source, row):
    # Only a label explicitly attached to the matched subtitle belongs to it.
    # In particular, speech and subtitle evidence can share a video window.
    if source == "subtitle":
        label = (hit["meta"] if row is hit else row).get("voice")
        if (
            isinstance(label, str)
            and 1 <= len(label) <= 80
            and label.isprintable()
            and label == label.strip()
            and "  " not in label
        ):
            return label
    return None


def _matches(db, hit, pattern, request):
    if not _valid(hit["start"], hit["end"]):
        return
    for source, row in _timed(hit, request.channel):
        start, end = row.get("start"), row.get("end")
        text = row.get("text")
        if not isinstance(text, str) or not _valid(start, end):
            continue
        voice = _voice(hit, source, row)
        if request.voice is not None and request.voice != voice:
            continue
        words = _words(row) if source == "speech" else []
        for a, b, normalized in _spans(db, hit, row, pattern, request, words):
            pause = normalized and request.match == "words"
            if pause and source == "speech" and not words:
                continue
            precision = "cue" if source == "subtitle" else "utterance"
            left, right = start, end
            if words:
                span = [w for w in words if w[0] < b and w[1] > a]
                if pause and not _aligned_pause(text, a, b, span):
                    continue
                if span:
                    left, right = span[0][2], span[-1][3]
                    precision = "word"
            # A cue can span a cut. Cite only time within the selected window.
            begin, finish = max(left, hit["start"]), min(right, hit["end"])
            if begin < finish:
                yield {
                    "evidence_id": hit["id"],
                    **{
                        k: hit[k]
                        for k in ("document_id", "collection", "title", "version", "modality")
                    },
                    "channel": source,
                    "precision": precision,
                    "start": begin,
                    "end": finish,
                    "clipped": left != begin or right != finish,
                    "quote": text[a:b],
                    **({"voice": voice} if voice is not None else {}),
                    **({"normalized": normalized} if request.match != "literal" else {}),
                }
            if not words:
                break  # More matches in this cue have no independent timestamps.


def locate_quotes(kb: Catalog, who: Principal, request: MomentQuoteRequest) -> dict:
    """Return timed text leads. They do not certify what the original media contains."""
    pattern = _phrase(request.phrase, request.match)
    hits = []
    seen = set()
    truncated = False
    with kb.connection() as db:
        for i, hit in enumerate(_candidates(db, who, request)):
            if i >= _CANDIDATES:
                truncated = True
                break
            matches = _matches(db, hit, pattern, request)
            for item in sorted(matches, key=lambda h: (h["start"], h["end"], h["channel"])):
                # Consecutive audio windows can share a half-second of speech.
                key = tuple(item[k] for k in ("document_id", "channel", "start", "end"))
                # Speakers can have separate turns within the same caption interval.
                key += (item.get("voice"),)
                if key in seen:
                    continue
                if len(hits) == request.limit:
                    truncated = True
                    break
                seen.add(key)
                hits.append(item)
            if truncated:
                break
    return {
        "status": "located" if hits else "insufficient",
        "hits": hits,
        "truncated": truncated,
    }
