"""Natural-language retrieval of single shots and short, ordered sequences."""

from __future__ import annotations

import math
import re

from .lexical import norm

# Require explicit sequencing language. A bare "and" can be simultaneous.
_THEN = re.compile(
    r"(?i)(?:\b(?:and\s+)?then\s+(?:the\s+)?(?:view|shot|screen|scene|camera|footage|video)\s+cuts?\s+to\b"
    r"|\b(?:and\s+)?(?:then|afterwards|subsequently|finally)\b|\bnext(?=,)"
    r"|\bfollowed\s+by\b|\b(?:the\s+)?(?:shot\s+)?cuts?\s+to\b"
    r"|(?:接着|紧接着|然后|而后|随后|最后)(?:是|再)?|再(?=出现|看到|切到|看见|听到))"
)
_PUNCT = " \t\r\n.,;:，。；："
_FIRST = re.compile(r"^(?:first\b|先是|先|首先)", re.I)
_AFTER = re.compile(r"^after\s+(.+?)[,;]\s*(.+)$", re.I | re.S)
_CN_AFTER = re.compile(r"^(?:在)?(.+?)(?:之后|以后)[，,]\s*(.+)$", re.S)


def split_events(query: str) -> list[str]:
    """Resolve only overt, clause-level transitions in English and Chinese."""
    text = query.strip()
    match = _AFTER.match(text) or _CN_AFTER.match(text)
    if match:
        first, tail = match.groups()
        parts = [first, *_THEN.split(tail)]
    else:
        parts = _THEN.split(text)
    parts = [part.strip(_PUNCT) for part in parts if part.strip(_PUNCT)]
    if not 2 <= len(parts) <= 4:
        return [text]
    parts[0] = _FIRST.sub("", parts[0]).strip(_PUNCT)
    if any(len(p) < 2 or not any(c.isalnum() for c in p) for p in parts):
        return [text]
    if len({norm(p) for p in parts}) != len(parts):
        return [text]
    return parts


def _window(h):
    return (
        h["start"] is not None and h["end"] is not None and h["end"] > h["start"] and h["score"] > 0
    )


def _overlap(left, right):
    inter = min(left["end"], right["end"]) - max(left["start"], right["start"])
    union = max(left["end"], right["end"]) - min(left["start"], right["start"])
    return inter > 0.7 * union


def align(lists, limit, max_gap):
    """Grow ordered paths in one revision, permitting at most two intervening shots per step."""
    rows = [[h for h in hits if _window(h)] for hits in lists]
    paths = [(math.log(h["score"]), [h]) for h in rows[0]]
    for hits in rows[1:]:
        lookup = {(h["document_id"], h["pos"]): h for h in hits}
        extended = []
        for score, path in paths:
            prev = path[-1]
            for skipped in range(3):
                nxt = lookup.get((prev["document_id"], prev["pos"] + 1 + skipped))
                if not nxt:
                    continue
                pause = nxt["start"] - prev["end"]
                if not -1e-6 <= pause <= max_gap + 1e-6:
                    continue
                penalty = 0.12 * skipped + 0.04 * max(0.0, pause)
                extended.append((score + math.log(nxt["score"]) - penalty, [*path, nxt]))
        paths = extended
    ranked = []
    by_id = [{h["id"]: h["score"] for h in hits} for hits in rows]
    for score, path in paths:
        if len(path) > 1:
            forward = math.prod(h["score"] for h in path)
            backward = math.prod(
                s.get(h["id"], 0.0) for s, h in zip(by_id, reversed(path), strict=True)
            )
            if forward <= backward:
                continue
        ranked.append(
            {
                "document_id": path[0]["document_id"],
                "start": path[0]["start"],
                "end": path[-1]["end"],
                "score": math.exp(score / len(path)),
                "segments": path,
            }
        )
    found = []
    for hit in sorted(ranked, key=lambda h: -h["score"]):
        if len(rows) > 1 and any(
            h["document_id"] == hit["document_id"] and _overlap(h, hit) for h in found
        ):
            continue
        found.append(hit)
        if len(found) >= limit:
            break
    return found


def search(kb, who, query, collection, limit, max_gap, as_of, min_query_score=None):
    query = query.strip()
    if not 1 <= len(query) <= 4096 or not 1 <= limit <= 100 or not 0 <= max_gap <= 21600:
        raise ValueError("Expected 1..4096 characters, limit 1..100 and max_gap 0..21600 seconds")
    if min_query_score is not None and (
        isinstance(min_query_score, bool)
        or not isinstance(min_query_score, (float, int))
        or not 0 <= min_query_score <= 1
    ):
        raise ValueError("min_query_score must be a number from 0 to 1")

    def retrieve(text, count):
        return kb.search(
            who,
            text,
            collection=collection,
            modalities=["audio", "video"],
            mode="dense",
            limit=count,
            as_of=as_of,
        )

    events = split_events(query)
    # The calibrated quantity is the best full-query match. Querying the
    # individual events alone can hide an unsupported part of the description.
    if len(events) == 1:
        hits = [retrieve(query, limit)]
        if min_query_score and (not hits[0] or hits[0][0]["score"] < min_query_score):
            return []
    else:
        if min_query_score:
            whole = retrieve(query, 1)
            if not whole or whole[0]["score"] < min_query_score:
                return []
        hits = [retrieve(text, 100) for text in events]
    return align(hits, limit, max_gap)
