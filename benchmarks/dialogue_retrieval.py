"""Measure source-restricted follow-ups on the pinned MultiDoc2Dial validation set."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

from . import dialogue_data as data

EDITOR = Principal("support", frozenset({"desks"}), True)
READER = Principal("support", frozenset({"desks"}))
METHODS = ("question", "predicted_only", "predicted_blend", "given_only", "given_blend")
PROTOCOL = {
    "archive_sha256": data.ARCHIVE_SHA256,
    "population": "validation with current and prior references",
    "limit": 5,
    "primary": "predicted_blend",
    "reference": "question",
    "metric": "complete_at_5",
    "seed": 20261213,
    "draws": 5000,
}


def _digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def _build(kb, docs, scratch):
    """Neutral filenames and titles. No reference annotations enter the index."""
    source_map, keys = {}, {}
    path = scratch / "passage.txt"
    for doc_id, body in sorted(docs.items(), key=lambda x: _digest(x[0])):
        path.write_bytes(body.encode())
        doc = kb.ingest(EDITOR, path, "desks", source=_digest(doc_id), title="—")
        source_map[doc["id"]] = doc_id
        keys[doc_id] = kb.segments(READER, doc["id"], limit=1)[0]["id"]
    if len(keys) != len(source_map):
        raise ValueError("Unexpected source collision")
    return source_map, keys


def _blend(wide, inside):
    """Two reserved slots for the previous source. Fill from the global pool first."""
    out = []
    seen = set()
    for part in (wide[:1], inside[:2], wide[1:], inside[2:]):
        for h in part:
            if h["id"] not in seen:
                seen.add(h["id"])
                out.append(h)
                if len(out) == 5:
                    return out
    return out


def _search(kb, query, previous_hit, given, wide):
    """Neither the reference answer nor any current relevance labels are available."""
    predicted = (
        kb.search_sources(READER, query, context_ids=[previous_hit["id"]], limit=5)
        if previous_hit
        else []
    )
    restricted = kb.search_sources(READER, query, context_ids=given, limit=5)

    def verify(ids, subset):
        if not ids:
            return wide
        blended = kb.search_sources(
            READER, query, context_ids=ids, include_other_sources=True, limit=5
        )
        if [h["id"] for h in blended] != [h["id"] for h in _blend(wide, subset)]:
            raise ValueError("Product order deviated from the frozen blend")
        return blended

    return {
        "question": wide,
        "predicted_only": predicted,
        "predicted_blend": verify([previous_hit["id"]] if previous_hit else [], predicted),
        "given_only": restricted,
        "given_blend": verify(given, restricted),
    }


def _positions(hits, mapping, docs):
    if len(hits) > 5 or len({h["id"] for h in hits}) != len(hits):
        raise ValueError("Returned evidence exceeds the budget or repeats")
    output = []
    for hit in hits:
        doc = mapping[hit["document_id"]]
        a, b = hit["meta"]["char_start"], hit["meta"]["char_end"]
        if (
            not (0 <= a < b <= len(docs[doc]))
            or docs[doc][a:b] != hit["text"]
            or not hit["is_current"]
        ):
            raise ValueError("Source offset does not resolve to the returned quotation")
        output.append(data.Span(doc, a, b))
    return output


def _measure(hits, gold):
    """Require a complete original supporting interval in at least one returned chunk."""
    if not gold:
        raise ValueError("Missing answer grounding")
    wanted = set(gold)
    found = set()
    marks = []
    for h in hits:
        found.update(
            s for s in wanted if s.doc_id == h.doc_id and h.start <= s.start and s.end <= h.end
        )
        marks.append(len(found))
    return {
        "results": len(hits),
        "document_at_1": int(bool(hits and any(s.doc_id == hits[0].doc_id for s in wanted))),
        "any_at_1": int(bool(marks and marks[0])),
        "any_at_5": int(bool(found)),
        "complete_at_5": int(found == wanted),
        "unique_spans_found": len(found),
        "unique_spans": len(wanted),
    }


def _paired(groups):
    pairs = np.asarray(list(groups.values()), dtype=np.int64)
    if pairs.ndim != 2 or pairs.shape[1] != 2 or np.any(pairs[:, 1] <= 0):
        raise ValueError("No eligible conversations")
    rng = np.random.default_rng(PROTOCOL["seed"])
    estimates = []
    for _ in range(PROTOCOL["draws"] // 50):
        draw = pairs[rng.integers(len(pairs), size=(50, len(pairs)))].sum(axis=1)
        estimates.extend(draw[:, 0] / draw[:, 1])
    return {
        "dialogues": len(pairs),
        "difference": float(pairs[:, 0].sum() / pairs[:, 1].sum()),
        "percentile_95": np.quantile(estimates, [0.025, 0.975]).tolist(),
    }


def _run(kb, corpus, mapping, keys):
    by_group = defaultdict(lambda: {k: Counter() for k in METHODS})
    by_dialogue = defaultdict(lambda: [0, 0])
    previous = {}
    diagnostics = Counter()
    digest = hashlib.sha256()
    for t in corpus.turns:
        # Use only the immediate preceding user request for the predicted source.
        # Reset to an empty prediction when the last global search was empty.
        wide = kb.search(READER, t.question, limit=5)
        last = previous.get(t.dialogue_id)
        previous[t.dialogue_id] = wide[0] if wide else None
        if not t.previous or not t.gold:
            continue
        docs = sorted({s.doc_id for s in t.previous})
        given = [keys[doc] for doc in docs]
        predicted = _search(kb, t.question, last, given, wide)
        rows = {m: _positions(predicted[m], mapping, corpus.documents) for m in METHODS}
        for m, spans in rows.items():
            digest.update(
                json.dumps(
                    [m, [(x.doc_id, x.start, x.end) for x in spans]], separators=(",", ":")
                ).encode()
                + b"\n"
            )
        diagnostics["questions"] += 1
        diagnostics["prior_prediction_available"] += int(last is not None)
        diagnostics["prior_prediction_matches_previous_document"] += int(
            bool(last and mapping[last["document_id"]] in docs)
        )
        category = (
            "shared_span"
            if t.same_span
            else "new_spans"
            if t.transition == "same_document"
            else t.transition
        )
        for group in ("all", category):
            group_metrics = by_group[group]
            for method, hits in rows.items():
                group_metrics[method].update(_measure(hits, t.gold))
                group_metrics[method]["questions"] += 1
        delta = (
            _measure(rows[PROTOCOL["primary"]], t.gold)[PROTOCOL["metric"]]
            - _measure(rows[PROTOCOL["reference"]], t.gold)[PROTOCOL["metric"]]
        )
        by_dialogue[t.dialogue_id][0] += delta
        by_dialogue[t.dialogue_id][1] += 1
        diagnostics["improved" if delta > 0 else "regressed" if delta < 0 else "tied"] += 1
    if diagnostics["questions"] != corpus.counts["with_previous"]:
        raise ValueError("Incomplete dialogue coverage")
    return {
        "protocol": PROTOCOL,
        "counts": corpus.counts,
        "diagnostics": dict(diagnostics),
        "aggregate": dict(by_group),
        "predictions_sha256": digest.hexdigest(),
        "paired": _paired(by_dialogue),
    }


def evaluate(root):
    corpus = data.load(root)
    env = {key: v for key, v in os.environ.items() if not key.startswith("OMNIMIND_")}
    env.update(
        OMNIMIND_ANN="exact",
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_CACHE_MB="64",
        OMNIMIND_OCR="0",
    )
    with patch.dict(os.environ, env, clear=True), TemporaryDirectory() as tmp:
        scratch = Path(tmp)
        kb = KnowledgeBase(scratch / "catalog")
        mapping, keys = _build(kb, corpus.documents, scratch)
        return _run(kb, corpus, mapping, keys)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.root), indent=2, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
