"""Compare explicit user-only question histories on MultiDoc2Dial validation.

The loader validates the archive up front. Ranking precedes filtering and grading.
Only the local test library, current question and prior user questions are visible
to the ranking code. Agent utterances and corpus relevance annotations are absent.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from collections import Counter, defaultdict, deque
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from omnimind.core import KnowledgeBase

from . import dialogue_data as data
from . import dialogue_retrieval as dr

PROTOCOL = {
    **dr.PROTOCOL,
    "primary": "two_current_three_history",
    "reference": "predicted_blend",
    "prior_questions": 3,
    "question_order": "current first, then newest to oldest",
}
METHODS = (
    "question",
    "predicted_blend",
    "one_prior",
    "three_prior",
    "two_current_three_recent",
    "two_current_three_history",
    "three_current_two_history",
    "two_current_one_recent_two_history",
)


def _reserve(*lists):
    """Fill each allocation from unseen IDs, then backfill in priority order."""
    unique = {}
    for pool, count in lists:
        for hit in pool:
            if count == 0:
                break
            if hit["id"] not in unique:
                unique[hit["id"]] = hit
                count -= 1
    for pool, _ in lists:
        for hit in pool:
            unique.setdefault(hit["id"], hit)
    return list(unique.values())[:5]


def _queries(question, previous):
    parts = [question.strip(), *(q.strip() for q in previous)]
    full = "\n".join(parts)
    if not all(parts) or len(full) > 2048:
        raise ValueError("Questions outside tool limits")
    return parts[0], "\n".join(parts[:2]), full


def _rank(kb, requests, mapping, documents):
    recent = defaultdict(lambda: deque(maxlen=PROTOCOL["prior_questions"]))
    leaders = {}
    rows = {}
    for dialogue, turn, question in requests:
        if (dialogue, turn) in rows or turn <= leaders.get(dialogue, (-1, None))[0]:
            raise ValueError("Non-increasing user turn order")
        prior_questions = list(reversed(recent[dialogue]))
        queries = _queries(question, recent[dialogue])
        recent[dialogue].appendleft(question)
        pools = {q: kb.search(dr.READER, q, limit=5) for q in dict.fromkeys(queries)}
        current, short, long = (pools[q] for q in queries)
        prior = leaders.get(dialogue, (None, None))[1]
        leaders[dialogue] = turn, current[0]["id"] if current else None
        blend = (
            kb.search_sources(
                dr.READER,
                queries[0],
                context_ids=[prior],
                include_other_sources=True,
                limit=5,
            )
            if prior
            else current
        )
        main = (
            kb.search_history(dr.READER, queries[0], prior_questions=prior_questions, limit=5)
            if prior_questions
            else current
        )
        expected = _reserve((current, 2), (long, 3))
        if [h["id"] for h in main] != [h["id"] for h in expected]:
            raise ValueError("History retrieval deviated from the independent ranking")
        ranked = (
            current,
            blend,
            short,
            long,
            _reserve((current, 2), (short, 3)),
            main,
            _reserve((current, 3), (long, 2)),
            _reserve((current, 2), (short, 1), (long, 2)),
        )
        rows[dialogue, turn] = {
            name: dr._positions(hits, mapping, documents)
            for name, hits in zip(METHODS, ranked, strict=True)
        }
    return rows


def _score(rows, corpus):
    if len(rows) != len(corpus.turns):
        raise ValueError("Incomplete ranking run")
    totals = defaultdict(lambda: {k: Counter() for k in METHODS})
    pairs = defaultdict(lambda: defaultdict(lambda: [0, 0]))
    diffs = defaultdict(Counter)
    digest = hashlib.sha256()
    for t in corpus.turns:
        ranked = rows[t.dialogue_id, t.turn_id]
        digest.update(
            json.dumps(
                [[(s.doc_id, s.start, s.end) for s in ranked[m]] for m in METHODS],
                separators=(",", ":"),
            ).encode()
            + b"\n"
        )
        if not (t.gold and t.previous):
            continue
        category = (
            "shared_span"
            if t.same_span
            else "new_spans"
            if t.transition == "same_document"
            else t.transition
        )
        measured = {m: dr._measure(ranked[m], t.gold) for m in METHODS}
        for group in ("all", category):
            for name, values in measured.items():
                totals[group][name].update(values)
                totals[group][name]["questions"] += 1
            for reference in (PROTOCOL["reference"], "question"):
                key = group + "_vs_" + reference
                delta = (
                    measured[PROTOCOL["primary"]][PROTOCOL["metric"]]
                    - measured[reference][PROTOCOL["metric"]]
                )
                pairs[key][t.dialogue_id][0] += delta
                pairs[key][t.dialogue_id][1] += 1
                diffs[key]["improved" if delta > 0 else "regressed" if delta < 0 else "tied"] += 1
    if totals["all"]["question"]["questions"] != corpus.counts["with_previous"]:
        raise ValueError("Incomplete evaluation")
    return {
        "counts": corpus.counts,
        "protocol": PROTOCOL,
        "aggregate": dict(totals),
        "predictions_sha256": digest.hexdigest(),
        "paired": {k: {**dr._paired(v), **diffs[k]} for k, v in pairs.items()},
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
        mapping, _ = dr._build(kb, corpus.documents, scratch)
        requests = [(t.dialogue_id, t.turn_id, t.question) for t in corpus.turns]
        rows = _rank(kb, requests, mapping, corpus.documents)
    return _score(rows, corpus)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(evaluate(args.root), indent=2, allow_nan=False, sort_keys=True))


if __name__ == "__main__":
    main()
