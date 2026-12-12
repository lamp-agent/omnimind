"""Calibrate an optional full-query score cutoff on an existing local MomentBench index."""

from __future__ import annotations

import argparse
import json
import math
import os
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

from omnimind import __version__

from . import moment as m


@dataclass(frozen=True)
class Observation:
    source: str
    source_present: bool
    peak: float
    dense: m.Trial
    ordered: m.Trial | None = None

    @property
    def positive(self):
        return bool(self.dense.query.gold)


def fit(rows: list[Observation], budget: Decimal) -> float:
    """Use only answerable calibration queries. Keep ties at the selected score."""
    if not budget.is_finite() or not 0 < budget < 1:
        raise ValueError("Expected a rejection budget strictly between zero and one")
    scores = sorted(r.peak for r in rows if r.positive)
    if not scores:
        raise ValueError("Calibration needs at least one answerable query")
    k = int((len(scores) + 1) * budget)
    return scores[k - 1] if k else 0.0


def _score(rows, thresholds, attr):
    positive_kept = hit1 = hit5 = false_positives = present_false = 0
    for row, threshold in zip(rows, thresholds, strict=True):
        trial = getattr(row, attr)
        if trial is None or trial.failed:
            raise ValueError("Incomplete calibration run")
        if trial.empty or row.peak < threshold:
            continue
        if row.positive:
            positive_kept += 1
            hit1 += trial.first >= 0.5
            hit5 += trial.best >= 0.5
        else:
            false_positives += 1
            present_false += row.source_present
    return {
        "positive_returned": positive_kept,
        "hit1": hit1,
        "hit5": hit5,
        "false_positives": false_positives,
        "false_positives_source_present": present_false,
    }


def _metrics(rows, thresholds):
    if any(not math.isfinite(t) or not 0 <= t <= 1 for t in thresholds):
        raise ValueError("Expected a finite threshold from zero to one")
    result = {"dense": _score(rows, thresholds, "dense")}
    if any(row.ordered is not None for row in rows):
        result["ordered"] = _score(rows, thresholds, "ordered")
    return result


def _auroc(positive, negative):
    if not positive or not negative:
        return None
    wins = sum((a.peak > b.peak) + 0.5 * (a.peak == b.peak) for a in positive for b in negative)
    return round(wins / (len(positive) * len(negative)), 6)


def summarize(rows: list[Observation], budgets, fixed):
    if not rows:
        raise ValueError("Empty evaluation split")
    if any(not math.isfinite(r.peak) or not 0 <= r.peak <= 1 for r in rows):
        raise ValueError("Invalid dense score")
    pos = [r for r in rows if r.positive]
    neg = [r for r in rows if not r.positive]
    present = [r for r in neg if r.source_present]
    sources = {r.source for r in pos}
    selected = []
    for budget in budgets:
        threshold = fit(rows, budget)
        run = {
            "budget": float(budget),
            "min_query_score": threshold,
            "metrics": _metrics(rows, [threshold] * len(rows)),
        }
        if len(sources) >= 2:
            # Negative queries inherit the source of the near miss, even if omitted.
            held_out = {s: fit([r for r in pos if r.source != s], budget) for s in sources}
            run["leave_one_source_out"] = _metrics(
                rows, [held_out.get(r.source, threshold) for r in rows]
            )
        selected.append(run)
    return {
        "positive": len(pos),
        "positive_sources": len(sources),
        "negative": len(neg),
        "negative_source_present": len(present),
        "auroc": _auroc(pos, neg),
        "auroc_source_present": _auroc(pos, present),
        "baseline": _metrics(rows, [0.0] * len(rows)),
        "calibration": selected,
        "fixed": [
            {"min_query_score": t, "metrics": _metrics(rows, [t] * len(rows))} for t in fixed
        ],
    }


def _negative_sources(root, split):
    # Dataset metadata is for the grouped diagnostics only. It never enters retrieval.
    for domain in m.DOMAINS:
        for row in json.loads((root / f"{domain}_v0.2_scored.json").read_bytes()):
            if row["split"] == split and row["tier"] == 3:
                yield row["text"], row["metadata"]["altered_from"]["asset_id"]


def collect(kb, ids, queries, negative_sources, ordered):
    def score(query, ranked):
        spans = [m.Span(ids[h["document_id"]], h["start"], h["end"]) for h in ranked]
        return m._score(query, spans)

    negatives = iter(negative_sources)
    gallery = set(ids.values())
    rows = []
    for q in queries:
        # The same unsplit peak gates both runs. The composed path score is a different scale.
        hits = kb.search(
            m.PRINCIPAL,
            q.text,
            collection="moments",
            modalities=["audio", "video"],
            mode="dense",
            limit=5,
        )
        peak = hits[0]["score"] if hits else 0.0
        paths = kb.moments(m.PRINCIPAL, q.text, collection="moments", limit=5) if ordered else None
        if q.gold:
            source = q.gold[0].asset
        else:
            text, source = next(negatives, (None, None))
            if text != q.text or not source:
                raise ValueError("Unmatched negative query")

        rows.append(
            Observation(
                source,
                source in gallery,
                peak,
                score(q, hits),
                score(q, paths) if ordered else None,
            )
        )
    if next(negatives, None) is not None:
        raise ValueError("Unexpected negative metadata")
    return rows


def run(args):
    if not (args.index / ".moment-index").is_file():
        raise ValueError("Build a local benchmark index with python -m benchmarks.moment first")
    videos, queries = m.prepare(args.root)
    queries = [q for q in queries if q.split == args.split]
    by_digest = {v["file"]["sha256"]: v["asset_id"] for v in videos}
    os.environ.update(
        OMNIMIND_ENCODER=args.encoder,
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_ANN="exact",
        OMNIMIND_ASR_MODEL="",
        OMNIMIND_OCR="0",
        OMNIMIND_VLM_URL="",
        OMNIMIND_VLM_MODEL="",
        OMNIMIND_TRANSLATION_PATH="",
        OMNIMIND_RERANK_MODEL="",
        HF_HUB_OFFLINE="1",
    )
    with closing(m._open_index(args.index)) as kb:
        docs = kb.documents(m.PRINCIPAL, "moments")
        if (
            len(docs) != len(videos)
            or {d["source"] for d in docs} != set(by_digest)
            or any(d["title"] != "item" or d["sha256"] != d["source"] for d in docs)
        ):
            raise ValueError("Expected a complete, unmodified MomentBench gallery")
        ids = {d["id"]: by_digest[d["source"]] for d in docs}
        rows = collect(kb, ids, queries, _negative_sources(args.root, args.split), args.moments)
        return {
            "protocol": m.PROTOCOL,
            "revision": m.REVISION,
            "omnimind": __version__,
            "encoder": kb.encoder.name,
            "documents": len(ids),
            "windows": sum(d["segments"] for d in docs),
            "split": args.split,
            "results": summarize(rows, args.fit, args.fixed),
        }


def _budget(value):
    try:
        return Decimal(value)
    except InvalidOperation as exc:
        raise argparse.ArgumentTypeError("Expected a numeric budget") from exc


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/video-time"))
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--encoder", choices=("gemma", "local"), default="gemma")
    parser.add_argument("--split", choices=("public", "rolling"), default="public")
    parser.add_argument("--fit", type=_budget, nargs="+", default=[], metavar="BUDGET")
    parser.add_argument("--fixed", type=float, nargs="+", default=[], metavar="THRESHOLD")
    parser.add_argument("--moments", action="store_true", help="Also score ungated ordered paths")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if not (args.fit or args.fixed):
        parser.error("Pass --fit on public or --fixed with preselected thresholds")
    if args.fit and args.split != "public":
        parser.error("Only public may be used for fitting")
    if any(not v.is_finite() or not 0 < v < 1 for v in args.fit):
        parser.error("Budgets must be strictly between zero and one")
    if any(not math.isfinite(v) or not 0 <= v <= 1 for v in args.fixed):
        parser.error("Fixed thresholds must be in [0, 1]")
    if args.output and args.output.exists():
        parser.error("Choose a new output filename")
    encoded = json.dumps(run(args), indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8") as f:
            f.write(encoded)
    else:
        print(encoded, end="")


if __name__ == "__main__":
    main()
