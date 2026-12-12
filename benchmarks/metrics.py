"""Evidence-level metrics independent of storage implementation and retrieval strategy."""

from __future__ import annotations

import math
import random
import statistics
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Document:
    key: str
    path: Path
    title: str = ""


@dataclass(frozen=True)
class Target:
    doc: str
    page: int | None = None
    span: tuple[float, float] | None = None
    grade: int = 1


@dataclass(frozen=True)
class Query:
    key: str
    group: str
    targets: tuple[Target, ...]
    text: str = ""
    media: Path | None = None
    # An empty tuple tests abstention. None skips QA (e.g. public retrieval sets).
    facts: tuple[str, ...] | None = None


def iou(pred: tuple[float, float], gold: tuple[float, float]) -> float:
    intersection = max(0.0, min(pred[1], gold[1]) - max(pred[0], gold[0]))
    union = max(pred[1], gold[1]) - min(pred[0], gold[0])
    return intersection / union if union > 0 else 0.0


def _match(hit: dict[str, Any], target: Target) -> float:
    if hit["doc"] != target.doc or target.page is not None and hit.get("page") != target.page:
        return 0.0
    if target.span is None:
        return 1.0
    a, b = hit.get("start"), hit.get("end")
    if a is None or b is None or a >= b:
        return 0.0
    return iou((a, b), target.span)


def credits(hits: list[dict[str, Any]], targets: tuple[Target, ...], threshold: float) -> list[int]:
    """Assign one grade per hit. Repeated chunks cannot claim the same gold item twice."""
    remaining = list(targets)
    grades = []
    for hit in hits:
        target = max(remaining, key=lambda t: _match(hit, t), default=None)
        if target and _match(hit, target) >= threshold:
            grades.append(target.grade)
            remaining.remove(target)
        else:
            grades.append(0)
    return grades


def _dcg(grades: list[int]) -> float:
    return sum(g / math.log2(r + 1) for r, g in enumerate(grades, 1))


def rank_scores(
    hits: list[dict[str, Any]], targets: tuple[Target, ...], k: int, threshold: float
) -> dict[str, float]:
    if not targets or not 0 < threshold <= 1 or k <= 0:
        raise ValueError("Invalid rank metric input")
    top = hits[:k]
    gains = credits(top, targets, threshold)
    ideal = sorted((t.grade for t in targets), reverse=True)[:k]
    count = sum(bool(g) for g in gains)
    scores = {
        "hit@1": float(bool(gains and gains[0])),
        "recall@k": count / len(targets),
        "precision@k": count / k,
        "all@k": float(count == len(targets)),
        "mrr@k": next((1 / r for r, g in enumerate(gains, 1) if g), 0.0),
        "ndcg@k": _dcg(gains) / _dcg(ideal),
    }
    if timed := [t for t in targets if t.span is not None]:
        scores["tiou@1"] = max((_match(top[0], t) for t in timed), default=0.0) if top else 0.0
        scores["best_tiou@k"] = max((_match(h, t) for h in top for t in timed), default=0)
        if len(timed) == len(targets):
            # A document miss has no meaningful error in seconds. Always pair the
            # conditional median with coverage and an unconditional tolerance rate.
            candidate = top[0] if top else {}
            onset = candidate.get("start")
            errors = [
                abs(t.span[0] - onset)
                for t in timed
                if onset is not None and candidate.get("doc") == t.doc
            ]
            scores["timed_document@1"] = float(bool(errors))
            scores["within_3s@1"] = float(bool(errors and min(errors) <= 3))
            if errors:
                scores["start_error_s"] = min(errors)
    return scores


def _canonical(s: str) -> str:
    return "".join(unicodedata.normalize("NFKC", s).casefold().split())


def answer_scores(
    query: Query,
    answer: str,
    grounded: bool,
    citations: list[dict[str, Any]],
    threshold: float,
) -> dict[str, float]:
    """Match all fact strings AND check the evidence independently. No generative judge."""
    if query.facts is None:
        raise ValueError("Reference answer missing")
    if not query.targets:
        return {"abstention": float(not grounded and not citations)}
    normalized = _canonical(answer)
    facts = all(_canonical(f) in normalized for f in query.facts)
    valid = sum(bool(g) for g in credits(citations, query.targets, threshold))
    precision = valid / len(citations) if citations else 0.0
    coverage = valid / len(query.targets)
    return {
        "fact_match": float(facts),
        "citation_precision": precision,
        "citation_recall": coverage,
        "supported_fact_match": float(grounded and facts and coverage == precision == 1.0),
    }


def aggregate(rows: list[dict[str, float]]) -> dict[str, float]:
    by_key: dict[str, list[float]] = {}
    for row in rows:
        for key, value in row.items():
            by_key.setdefault(key, []).append(value)
    summary = {key: round(statistics.fmean(values), 6) for key, values in by_key.items()}
    if "start_error_s" in by_key:
        summary["median_start_error_s"] = round(statistics.median(by_key["start_error_s"]), 6)
        summary["mean_start_error_s"] = summary.pop("start_error_s")
    if "ms" in by_key:
        times = sorted(by_key["ms"])
        summary["p50_ms"] = round(statistics.median(times), 3)
        summary["p95_ms"] = round(times[math.ceil(0.95 * len(times)) - 1], 3)
        summary["mean_ms"] = summary.pop("ms")
    return summary


def paired_delta(a: list[float], b: list[float], samples: int, seed: int) -> dict[str, float]:
    """Resample aligned query pairs. Descriptive intervals assume independent queries."""
    diffs = [x - y for x, y in zip(a, b, strict=True)]
    rng = random.Random(seed)
    dist = sorted(statistics.fmean(rng.choices(diffs, k=len(diffs))) for _ in range(samples))
    return {
        "delta": round(statistics.fmean(diffs), 6),
        "low": round(dist[int(0.025 * samples)], 6),
        "high": round(dist[int(0.975 * samples)], 6),
    }
