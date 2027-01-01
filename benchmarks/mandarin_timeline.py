"""Assess Mandarin quote retrieval and source timing, including out-of-scope recordings."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import tempfile
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omnimind import __version__, lexical
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.storage import ReadingScope

from . import mandarin_data as data
from . import speech_timeline as timeline
from .moment_quotes import Case
from .speech_timeline import COLLECTION, READER, WRITER

MODES = ("lexical", "literal", "han")


def _fetch(kb, docs, phrase, mode, exclude=None):
    reader = READER
    if exclude is not None:
        reader = ReadingScope(
            tenant=READER.tenant,
            collections=READER.collections,
            subject=READER.subject,
            revisions=tuple(doc for doc, (track, _, _) in docs.items() if track != exclude),
        )
    if mode == "lexical":
        rows = kb.search(reader, phrase, collection=COLLECTION, mode=mode, limit=6)
        truncated = len(rows) > 5
    else:
        response = locate_quotes(
            kb,
            reader,
            MomentQuoteRequest(
                phrase=phrase, match=mode, channel="speech", collection=COLLECTION, limit=5
            ),
        )
        rows, truncated = response["hits"], response["truncated"]
    spans = []
    for row in rows:
        span = timeline._verify(kb, docs, row, mode, reader=reader)
        if span.track == exclude:
            raise ValueError("Excluded track was returned")
        if mode == "literal" and row["quote"] != phrase:
            raise ValueError("Unexpected literal text")
        if mode == "han" and not (
            len(row["quote"]) == len(phrase)
            and lexical.norm(row["quote"]) == lexical.norm(phrase)
            and row.get("normalized") is (row["quote"] != phrase)
        ):
            raise ValueError("Unexpected script variant")
        spans.append(span)
    return (spans[:5], truncated), bool(rows and rows[0].get("normalized"))


def _first(hits, target):
    return int(
        bool(hits)
        and hits[0].track == target.track
        and target.start * 2 <= hits[0].start + hits[0].end < target.end * 2
    )


def _paired(groups, control, treatment):
    """Cluster bootstrap: keep every question on a sampled track together."""
    diffs = [a - b for a, b in zip(treatment, control, strict=True)]
    if not diffs or len(groups) != len(diffs):
        raise ValueError("Missing paired timing observations")
    _, ids = np.unique(groups, return_inverse=True)
    totals = np.bincount(ids, weights=diffs)
    counts = np.bincount(ids)
    draws = np.random.default_rng(131).integers(len(totals), size=(10_000, len(totals)))
    means = totals[draws].sum(axis=1) / counts[draws].sum(axis=1)
    return {
        "wins": diffs.count(1),
        "losses": diffs.count(-1),
        "ties": diffs.count(0),
        "tracks_with_queries": len(totals),
        "difference": round(sum(diffs) / len(diffs), 8),
        "track_bootstrap_95": np.quantile(means, [0.025, 0.975]).round(8).tolist(),
    }


def _evaluate(kb, docs, probes, truth):
    results, first = {}, {}
    cases = [Case(p.phrase, p.index) for p in probes]
    groups = [truth[p.index].track for p in probes]
    for mode in MODES:
        positive, first[mode] = [], []
        changed_empty = withheld_empty = variants = changed_cut = withheld_cut = 0
        for p in probes:
            target = truth[p.index]
            prediction, variant = _fetch(kb, docs, p.phrase, mode)
            (changed, cut1), _ = _fetch(kb, docs, p.changed, mode)
            (withheld, cut2), _ = _fetch(kb, docs, p.phrase, mode, target.track)
            positive.append(prediction)
            first[mode].append(_first(prediction[0], target))
            variants += variant
            changed_empty += not changed
            withheld_empty += not withheld
            changed_cut += cut1
            withheld_cut += cut2
        scored = timeline._score(cases, truth, positive)
        if scored["midpoint_at_1"] != sum(first[mode]):
            raise ValueError("Inconsistent first interval")
        # Negatives are reported separately for the two different controls.
        results[mode] = {
            "present": {
                k: v for k, v in scored.items() if k not in {"negatives", "negative_empty"}
            },
            "variant_at_1": variants,
            "edited_empty": changed_empty,
            "edited_truncated": changed_cut,
            "source_withheld_empty": withheld_empty,
            "source_withheld_truncated": withheld_cut,
        }
    paired = _paired(groups, first["literal"], first["han"])
    return {"results": results, "han_minus_literal_midpoint_at_1": paired}


def run(root: Path, split: str, model: Path | None):
    with tempfile.TemporaryDirectory() as d:
        folder = Path(d)
        probes, tracks, truth, manifest = data.prepare(root, split, folder)
        if model is None:
            return manifest
        with (model / "model.bin").open("rb") as f:
            model_hash = hashlib.file_digest(f, "sha256").hexdigest()
        env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
        env.update(
            OMNIMIND_ENCODER="local",
            OMNIMIND_AUDIO_MODE="off",
            OMNIMIND_ASR_MODEL=str(model.resolve()),
            OMNIMIND_ASR_LANGUAGE="zh",
            HF_HUB_OFFLINE="1",
        )
        with (
            patch.dict(os.environ, env, clear=True),
            closing(KnowledgeBase(folder / "catalog")) as kb,
        ):
            docs = {}
            for i, (path, samples) in enumerate(tracks):
                doc = kb.ingest(WRITER, path, COLLECTION, title="Recording")
                docs[doc["id"]] = (i, doc["version"], samples)
                print(f"Indexed {i + 1}/{len(tracks)} tracks", file=sys.stderr, flush=True)
            if len(docs) != len(tracks):
                raise ValueError("Expected distinct indexed tracks")
            return {
                "inputs": manifest,
                "omnimind": __version__,
                "encoder": kb.encoder.name,
                "enrichment": kb.enricher.name,
                "model_sha256": model_hash,
                "versions": {
                    package: version(package)
                    for package in ("opencc", "faster-whisper", "ctranslate2", "pyarrow", "av")
                },
                **_evaluate(kb, docs, probes, truth),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--split", default="validation", choices=list(data.FILES))
    setup = parser.add_mutually_exclusive_group(required=True)
    setup.add_argument("--check-data", action="store_true")
    setup.add_argument("--model", type=Path, help="Local faster-whisper directory")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Choose a new output file")
    report = run(args.data, args.split, args.model)
    raw = json.dumps(report, indent=2, sort_keys=True, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8", newline="\n") as out:
            out.write(raw + "\n")
    else:
        print(raw)


if __name__ == "__main__":
    main()
