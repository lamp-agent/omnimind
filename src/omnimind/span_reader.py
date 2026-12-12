"""Local short-answer reader. All evidence and offsets originate in authorized hits."""

from __future__ import annotations

import math
import os
import re
import threading
from functools import lru_cache

from .answer import _abstain, _rank, _terms
from .lexical import norm
from .span_model import SpanModel

_LOCK = threading.Lock()
_MAX_PASSAGES = 8
_CONTEXT = 1200
_DEFAULT_MARGIN = 8.0


@lru_cache(maxsize=1)
def _load(directory: str) -> SpanModel:
    # No questions, excerpts, responses or tenant identities are cached.
    return SpanModel(directory)


def _model() -> SpanModel:
    directory = os.environ.get("OMNIMIND_SPAN_PATH", "").strip()
    if not directory:
        raise RuntimeError("Set OMNIMIND_SPAN_PATH for the span reader")
    with _LOCK:
        return _load(directory)


def _contexts(hits, query):
    """Keep distinct excerpts. For long OCR text, center on the most relevant window."""
    terms = _terms(query)
    seen = set()
    for rank, hit in enumerate(hits):
        text = hit["text"]
        if not text.strip():
            continue
        offset = 0
        if len(text) > _CONTEXT:
            passage = _rank(hit, terms, rank)
            if not passage:
                continue
            middle = text.index(passage.quote) + len(passage.quote) // 2
            offset = min(len(text) - _CONTEXT, max(0, middle - _CONTEXT // 2))
        context = text[offset : offset + _CONTEXT]
        if context in seen:
            continue
        yield hit, offset, context
        seen.add(context)
        if len(seen) >= _MAX_PASSAGES:
            break


def _candidates(hits, query):
    contexts = list(_contexts(hits, query))
    if not contexts:
        return []
    predictions = _model().predict(query, [c[2] for c in contexts])
    results = []
    for rank, ((hit, base, context), prediction) in enumerate(
        zip(contexts, predictions, strict=True)
    ):
        if prediction is None:
            continue
        text = prediction.text
        if (
            not 0 <= prediction.start < prediction.end <= len(context)
            or context[prediction.start : prediction.end] != text
            or not math.isfinite(prediction.margin)
        ):
            raise RuntimeError("Invalid source offsets or confidence from span reader")
        # A substring of the question alone is not a useful answer. Reserved
        # citation markers in arbitrary source text must not generate new links.
        if not text.strip() or re.search(r"\[\d+\]", text) or norm(text) in norm(query):
            continue
        score = prediction.margin - math.log1p(rank)
        start = base + prediction.start
        results.append(
            (score, hit, {"citation": 1, "start": start, "end": start + len(text), "quote": text})
        )
    return sorted(results, key=lambda result: -result[0])


def read(kb, who, query: str, collection, hops: str):
    """Return one exact answer or abstain. Never fall through to a hosted reader."""
    margin = float(os.getenv("OMNIMIND_SPAN_MIN_MARGIN", str(_DEFAULT_MARGIN)))
    if not math.isfinite(margin) or margin < 0:
        raise ValueError("OMNIMIND_SPAN_MIN_MARGIN must be finite and nonnegative")
    if len(query) > 1024:
        raise ValueError("Span questions must be at most 1024 characters")
    hits = kb.search(who, query, collection=collection, limit=16)
    if hops == "2":
        # Reserve two slots for nearby, explicitly linked evidence. Graph lookups
        # are scoped independently, then restricted to the requested collection.
        related = []
        seen = {h["id"] for h in hits[:6]}
        for seed in hits[:2]:
            for other in kb.related(who, seed["id"], limit=6):
                if collection and other["collection"] != collection:
                    continue
                if other["id"] not in seen and other["text"].strip():
                    related.append(other)
                    seen.add(other["id"])
                    break
        hits = [*hits[:6], *related, *hits[6:]]
    candidates = _candidates(hits, query)
    if not candidates or candidates[0][0] < margin:
        return _abstain(query)
    _, hit, support = candidates[0]
    return {
        "grounded": True,
        "citations": [hit],
        "supports": [support],
        "answer": support["quote"] + " [1]",
    }
