"""Optional reader for dispersed details in long records.

Subqueries are derived from the question only. All context expansion runs
against the same principal and document revision as the ordinary search.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from . import lexical
from .answer import (
    _MAX_CLAIMS,
    _abstain,
    _extract,
    _Passage,
    _rank,
    _support,
    _synthesize,
    _terms,
    _windows,
)
from .types import Principal

if TYPE_CHECKING:
    from .core import KnowledgeBase


# Value spans often occur in an adjacent caption line or a table cell. They
# never count as query matches. The surrounding text still has to link them.
_VALUE = re.compile(
    r"""(?:[€$£¥₹]\s?\d+(?:[.,]\d+)*|\b\d+(?:[.,:]\d+)+\b|"""
    r"""["“「《\x60]([^"”」》\x60\r\n]{2,96})["”」》\x60]|"""
    r"""(?<!\*)\*([^*\r\n:：]{3,64})\*(?!\*))"""
)
_SPLIT = re.compile(r"[,;?!，。！？；、\n]+")
_WORD = re.compile(r"\w+")


def _facets(query: str) -> list[str]:
    """Use complete clauses when available. Otherwise split at a content-word boundary."""
    parts = [s.strip() for s in _SPLIT.split(query) if len(_terms(s)) >= 2]
    if len(parts) < 2:
        words = [m for m in _WORD.finditer(query) if _terms(m.group())]
        if len(words) < 6:
            return []
        pivot = words[len(words) // 2].start()
        parts = [query[:pivot].strip(), query[pivot:].strip()]
    return sorted(parts, key=lambda s: -len(_terms(s)))[:2]


def _collect(
    kb: KnowledgeBase,
    who: Principal,
    collection: str | None,
    seeds: list[_Passage],
    facets: list[str],
) -> list[dict]:
    ordered = {p.hit["id"]: p.hit for p in seeds}
    for facet in facets:
        for h in kb.search(who, facet, collection=collection, limit=4, mode="lexical"):
            if collection is None or h["collection"] == collection:
                ordered.setdefault(h["id"], h)

    expanded = set()
    for p in seeds:
        doc = p.hit.get("document_id")
        pos = p.hit.get("pos")
        if not doc or pos is None or doc in expanded or len(p.matched) < 2:
            continue
        expanded.add(doc)
        for h in kb.segments(who, doc, offset=max(0, pos - 1), limit=3):
            if h["document_id"] == doc and h["collection"] == p.hit["collection"]:
                if abs(h["pos"] - pos) == 1:
                    ordered.setdefault(h["id"], h)
        if len(expanded) == 4:
            break
    return list(ordered.values())


@dataclass
class _Detail:
    passage: _Passage
    value: str
    strength: float


def _detail(p: _Passage, terms: set[str], facets: list[set[str]]) -> _Detail | None:
    """Find compact windows where the question and a literal occur together."""
    top = None
    for quote in _windows(p.hit["text"][:32000]):
        if "?" in quote or "？" in quote:
            continue
        match = _VALUE.search(quote)
        if not match:
            continue
        local = _terms(quote) & terms
        value = match.group().strip()
        if not local or not _terms(value) - terms:
            continue
        focus = max((len(local & f) / len(f) for f in facets), default=0)
        score = len(local) + focus - len(quote) / 480
        if not top or score > top.strength:
            top = _Detail(replace(p, quote=quote, matched=local), value, score)
    return top


def _sources(passages: list[_Passage], limit: int) -> list[_Passage]:
    """Reserve context for complementary sources before revisiting a document."""
    seen: Counter = Counter()
    chosen = []
    pending = list(passages)
    covered = set()

    def merit(p):
        doc = p.hit.get("document_id", p.hit["id"])
        return (p.quality + 0.15 * len(p.matched - covered)) / (1 + seen[doc])

    while pending and len(chosen) < limit:
        best = max(pending, key=merit)
        pending.remove(best)
        chosen.append(best)
        covered |= best.matched
        seen[best.hit.get("document_id", best.hit["id"])] += 1
    return chosen


def _with_quote(result: dict, p: _Passage, limit: int) -> dict:
    cited = list(result["citations"])
    index = next((i for i, h in enumerate(cited, 1) if h["id"] == p.hit["id"]), None)
    if index is None:
        if len(cited) >= min(limit, _MAX_CLAIMS):
            return result
        cited.append(p.hit)
        index = len(cited)
    return {
        "grounded": True,
        "citations": cited,
        "supports": [*result["supports"], _support(p, index)],
        "answer": result["answer"] + f"\n{p.quote} [{index}]",
    }


def _corroboration(anchor: dict, evidence: str, details: list[_Detail]) -> _Passage | None:
    """Match direct values to a topic within the same source position or its neighbor."""
    observed = _terms(evidence)
    for detail in sorted(details, key=lambda d: -d.strength):
        p = detail.passage
        if len(p.matched & observed) < 2 or detail.value in evidence:
            continue
        same = anchor["id"] == p.hit["id"]
        adjacent = (
            anchor.get("document_id")
            and anchor["document_id"] == p.hit.get("document_id")
            and anchor.get("pos") is not None
            and p.hit.get("pos") is not None
            and abs(anchor["pos"] - p.hit["pos"]) == 1
        )
        if same or adjacent:
            return p
    return None


def _attach(result: dict, details: list[_Detail], limit: int) -> dict:
    p = _corroboration(result["citations"][0], result["answer"], details)
    return _with_quote(result, p, limit) if p else result


def _chat_context(pool: list[_Passage], details: list[_Detail], limit: int) -> list[_Passage]:
    """Reserve a slot for a nearby value without displacing a second source."""
    first = pool[0]
    detail = _corroboration(first.hit, first.quote, details)
    if not detail or any(p.quote == detail.quote for p in pool):
        return pool
    index = 1
    if len(pool) > 1 and pool[1].hit.get("document_id") != first.hit.get("document_id"):
        index = 2
    return [*pool[:index], detail, *pool[index:]][:limit]


def _witnesses(quote: str) -> set[str]:
    """Quoted identifiers and names occurring inside a sentence."""
    labels = set(lexical.entities(quote, ()))
    labels.update(
        lexical.norm(m.group(1)) for m in re.finditer(r"(?<=[a-z])\s+([A-Z][\w-]{3,})\b", quote)
    )
    return labels


def _bridge(result: dict, pool: list[_Passage], terms: set[str], limit: int) -> dict:
    """A corroborating record must repeat a non-query witness and a query phrase."""
    cited = result["citations"]
    docs = {h.get("document_id") for h in cited}
    if len(docs) != 2 or None in docs or len(cited) >= min(4, limit):
        return result
    shared = {w for w in _witnesses(result["answer"]) if _terms(w) - terms}
    if not shared:
        return result
    for p in pool:
        if not p.hit.get("document_id") or p.hit["document_id"] in docs:
            continue
        if len(p.matched) < 3 or not shared & _witnesses(p.quote):
            continue
        if p.quote.endswith(("?", "？")) or p.quote in result["answer"]:
            continue
        if any(
            len(p.matched & _terms(line)) >= 2 and _witnesses(line) & shared & _witnesses(p.quote)
            for line in result["answer"].splitlines()
        ):
            return _with_quote(result, p, limit)
    return result


def read(
    kb: KnowledgeBase,
    who: Principal,
    query: str,
    seeds: list[_Passage],
    collection: str | None,
    limit: int,
    url: str,
) -> dict:
    terms = _terms(query)
    # Reuse the index's stop-word policy without losing CJK character evidence.
    indexed = _terms(" ".join(lexical.terms(query)))
    terms = {t for t in terms if not t.isascii() or t in indexed}
    probes = _facets(query) if len(terms) >= 5 else []
    facets = [t for s in probes if (t := _terms(s) & terms)]
    hits = _collect(kb, who, collection, seeds, probes)
    original = {p.hit["id"]: p for p in seeds}
    passages, details = [], []
    for i, hit in enumerate(hits):
        part = _rank(hit, terms, i)
        if not part or not (part.matched & _terms(part.quote)):
            continue
        if hit["id"] in original:
            part.bridge = original[hit["id"]].bridge
        detail = _detail(part, terms, facets)
        if detail:
            details.append(detail)
            if detail.passage.matched >= part.matched and not _VALUE.search(part.quote):
                part = detail.passage
        if len(terms) >= 5 and len(part.matched) < 2 and not part.bridge:
            continue
        passages.append(part)
    if not passages:
        return _abstain(query)
    pool = _sources(passages, min(12, limit if url else max(limit * 2, 6)))
    if url:
        return _synthesize(url, query, _chat_context(pool, details, min(limit, 12)))

    # Preserve the original answer when it has declarative support. A quoted
    # question alone cannot supply a missing fact, even if it matches verbatim.
    base = _extract(query, _terms(query), seeds, limit)
    if base["grounded"] and not re.search(r"[?？]\s+\[1\]", base["answer"]):
        if len(base["citations"]) == 1:
            return _attach(base, details, limit)
        return _bridge(base, pool, terms, limit)

    result = _extract(query, terms, pool, limit)
    if not result["grounded"] or re.search(r"[?？]\s+\[1\]", result["answer"]):
        return _abstain(query)
    if len(result["citations"]) == 1:
        result = _attach(result, details, limit)
    # Require corroboration when an alternate segmentation or stop-word
    # analysis alone changed the decision. Never turn an echo into an answer.
    if not _VALUE.search(result["answer"]) and not _terms(query) <= _terms(result["answer"]):
        return _abstain(query)
    return result
