"""Compare a calibrated full-query peak against a cross-recording margin on MomentBench."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omnimind import __version__, moments

from . import moment as m
from . import moment_calibration as calibration

PROTOCOL = "momentbench-nasa16-margin-v1"
BUDGET = Decimal("0.10")
_SNAPSHOT = {
    "public": "7589aee1488ec2d6f1531fb942827bfdb70b56f640c8dc9ce0bee48192ee23d5",
    "public-events": "f5896f1f1dc6fa681c68dc16ac14e4fdadf99e166b50719aaa4feb5910e71e3e",
    "rolling": "3da5cc19beba615d1befcb1a109fabf0094b0d1dfc034959d9b396374259a6ed",
}
_ENCODER = "gemma2:768:v1:bfloat16:2a23fb7c122e76b4d88de935"
_EXPECTED = {"public": ((40, 72), (60, 91)), "rolling": ((9, 13),)}


def _adjust(hits):
    """Keep the original score if the top 100 contain no other recording."""
    if not hits:
        return 0.0
    leader = hits[0]
    peak = leader["score"]
    other = next(
        (h["score"] for h in hits[1:100] if h["document_id"] != leader["document_id"]), peak
    )
    return round(peak + (peak - other) * 0.5, 8)


def _collect(root, queries, split, ids, retrieve):
    negatives = iter(calibration._negative_sources(root, split))
    rows = {"peak": [], "margin": []}
    for query in queries:
        if query.split != split:
            continue
        hits, ordered = retrieve(query)
        if query.gold:
            source = query.gold[0].asset
        else:
            text, source = next(negatives, (None, None))
            if text != query.text or not source:
                raise ValueError("Negative source mismatch")

        def trial(candidates, query=query):
            return m._score(
                query, [m.Span(ids[h["document_id"]], h["start"], h["end"]) for h in candidates[:5]]
            )

        observed = calibration.Observation(
            source,
            source in ids.values(),
            hits[0]["score"] if hits else 0.0,
            trial(hits),
            trial(ordered) if ordered is not None else None,
        )
        rows["peak"].append(observed)
        rows["margin"].append(replace(observed, peak=_adjust(hits)))
    if next(negatives, None) is not None:
        raise ValueError("Extra negative metadata")
    return rows


def _metrics(rows, thresholds):
    # The gap-augmented score is not itself a cosine similarity.
    if any(not 0 <= t <= 1.5 for t in thresholds):
        raise ValueError("Invalid decision cutoff")
    result = {"dense": calibration._score(rows, thresholds, "dense")}
    if any(row.ordered is not None for row in rows):
        result["ordered"] = calibration._score(rows, thresholds, "ordered")
    return result


def _fit_public(rows):
    scores = {}
    for name, values in rows.items():
        cutoff = calibration.fit(values, BUDGET)
        by_source = {
            source: calibration.fit([r for r in values if r.source != source], BUDGET)
            for source in {r.source for r in values if r.positive}
        }
        scores[name] = {
            "cutoff": cutoff,
            "metrics": _metrics(values, [cutoff] * len(values)),
            "leave_source_out": _metrics(values, [by_source.get(r.source, cutoff) for r in values]),
        }
    return scores


def _change_intervals(rows, scores):
    """Source-clustered, fixed-threshold changes in recall or negative rejection."""
    paired = []
    for a, b in zip(rows["peak"], rows["margin"], strict=True):
        keep = int(b.peak >= scores["margin"]["cutoff"]) - int(a.peak >= scores["peak"]["cutoff"])
        paired.append((a, keep))
    result = {}
    for mode in ("dense", "ordered"):
        values = []
        for attr in ("first", "best"):
            diffs = [
                (r.source, k * int(getattr(getattr(r, mode), attr) >= 0.5))
                for r, k in paired
                if r.positive
            ]
            values.append(m._interval([n for _, n in diffs], [s for s, _ in diffs]))
        result[mode] = {"recall@1": values[0], "recall@5": values[1]}
    for present in (False, True):
        diffs = [
            (r.source, 0 if r.dense.empty else -k)
            for r, k in paired
            if not r.positive and (not present or r.source_present)
        ]
        result["reject_present" if present else "reject_all"] = m._interval(
            [n for _, n in diffs], [s for s, _ in diffs]
        )
    return result


def _baseline(rows, split):
    values = rows["peak"]
    metrics = _metrics(values, [0.0] * len(values))
    counts = (sum(r.positive for r in values), sum(not r.positive for r in values))
    expected = (105, 22) if split == "public" else (28, 2)
    if counts != expected:
        raise ValueError("Unexpected evaluation split counts")
    return {
        "positive": counts[0],
        "negative": counts[1],
        "negative_source_present": sum(not r.positive and r.source_present for r in values),
        "ungated": metrics,
    }


def _load(directory, key):
    path = directory / f"{key}.npz"
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != _SNAPSHOT[key]:
            raise ValueError("Unexpected archived score checksum")
        f.seek(0)
        with np.load(f, allow_pickle=False) as data:
            return {name: data[name] for name in data.files}


def _clauses(text, scores):
    """The archived splitter emitted a separate subject for two compound cuts."""
    parts = moments.split_events(text)
    if len(scores) == len(parts):
        return scores
    old = re.split(
        r"\b(?:and\s+)?then\b|\b(?:the\s+)?(?:shot\s+)?cuts?\s+to\b", text.strip(), flags=re.I
    )
    if len(scores) == len(old) == 3 and len(parts) == 2:
        old = [v.strip(" \t\r\n.,;:") for v in old]
        old[0] = re.sub(r"^first\b", "", old[0], flags=re.I).strip(" \t\r\n.,;:")
        if [old[0], old[2]] == parts:
            return scores[[0, 2]]
    raise ValueError("Archived clauses do not match the parser")


def _replay(root, directory, split):
    for relative, (size, digest) in m.FILES.items():
        m._verify(root / Path(relative).name, size, digest)
    data = _load(directory, split)
    events = _load(directory, "public-events") if split == "public" else None
    keys = list(data["query_ids"])
    raw = [
        q
        for domain in m.DOMAINS
        for q in json.loads((root / f"{domain}_v0.2_scored.json").read_bytes())
        if q["query_id"] in keys and q["split"] == split
    ]
    videos, questions = m._select(json.loads((root / "sample_manifest.json").read_bytes()), raw)
    ids = {a["asset_id"]: a["asset_id"] for a in videos}
    if (
        [q["query_id"] for q in raw] != keys
        or len(questions) != len(keys)
        or len(ids) != 16
        or set(data["asset"]) != set(ids)
        or events is not None
        and list(events["query_ids"]) != keys
    ):
        raise ValueError("Archive does not match the pinned questions and gallery")
    windows = [
        {
            "id": int(seq),
            "document_id": str(asset),
            "pos": int(pos),
            "start": float(start),
            "end": float(end),
        }
        for seq, asset, pos, start, end in zip(
            data["seq"], data["asset"], data["pos"], data["start"], data["end"], strict=True
        )
    ]

    def rank(scores):
        selected = sorted(np.flatnonzero(scores > 1e-5), key=lambda i: (-scores[i], i))[:400]
        hits = [{**windows[i], "score": round(min(1.0, float(scores[i])), 7)} for i in selected]
        return sorted(hits, key=lambda h: (-h["score"], h["id"]))[:100]

    positions = iter(range(len(keys)))

    def retrieve(query):
        i = next(positions)
        raw_scores = data["scores"][i]
        hits = rank(raw_scores)
        if events is None:
            return hits, None
        start, stop = events["offsets"][i : i + 2]
        groups = _clauses(query.text, events["scores"][start:stop])
        if len(groups) == 1 and not np.array_equal(groups[0], raw_scores):
            raise ValueError("Full-question score mismatch")
        return hits, moments.align([rank(group) for group in groups], 5, 3.0)

    rows = _collect(root, questions, split, ids, retrieve)
    metrics = _baseline(rows, split)["ungated"]
    if tuple((v["hit1"], v["hit5"]) for v in metrics.values()) != _EXPECTED[split]:
        raise ValueError("Failed to reproduce the published ungated localization counts")
    return rows


def _run(collect, encoder, archived):
    public = collect("public")
    scores = _fit_public(public)
    intervals = _change_intervals(public, scores)
    rolling = collect("rolling")
    if {r.source for r in public["peak"]} & {r.source for r in rolling["peak"]}:
        raise ValueError("Overlapping calibration and rolling source groups")
    return {
        "protocol": PROTOCOL,
        "omnimind": __version__,
        "encoder": encoder,
        "revision": m.REVISION,
        "inputs": "archived_scores" if archived else "live_index",
        "public": {**_baseline(public, "public"), **scores, "change_ci95": intervals},
        "rolling": {
            **_baseline(rolling, "rolling"),
            **{
                name: _metrics(rows, [scores[name]["cutoff"]] * len(rows))
                for name, rows in rolling.items()
            },
        },
    }


def run(root: Path, index: Path | None, archive: Path | None):
    if archive is not None:
        return _run(lambda split: _replay(root, archive, split), _ENCODER, True)
    if index is None or not (index / ".moment-index").is_file():
        raise ValueError("Create a matching benchmark index first")
    videos, questions = m.prepare(root)
    with (
        patch.dict(
            os.environ,
            {
                "OMNIMIND_ENCODER": "gemma",
                "OMNIMIND_ANN": "exact",
                "OMNIMIND_AUDIO_MODE": "off",
                "OMNIMIND_ASR_MODEL": "",
                "OMNIMIND_OCR": "0",
                "OMNIMIND_RERANK_MODEL": "",
                "OMNIMIND_TRANSLATION_PATH": "",
                "OMNIMIND_VLM_URL": "",
                "OMNIMIND_VLM_MODEL": "",
                "HF_HUB_OFFLINE": "1",
            },
        ),
        closing(m._open_index(index)) as kb,
    ):
        docs = kb.documents(m.PRINCIPAL, "moments")
        by_digest = {v["file"]["sha256"]: v["asset_id"] for v in videos}
        if (
            kb.encoder.name != _ENCODER
            or len(docs) != 16
            or {d["source"] for d in docs} != set(by_digest)
            or any(d["title"] != "item" or d["sha256"] != d["source"] for d in docs)
            or sum(d["segments"] for d in docs) != 899
        ):
            raise ValueError("Expected the complete 899-window Gemma BF16 gallery")
        ids = {d["id"]: by_digest[d["source"]] for d in docs}

        def collect(split):
            def retrieve(query):
                frozen = {"collection": "moments"}
                hits = kb.search(
                    m.PRINCIPAL,
                    query.text,
                    modalities=["audio", "video"],
                    mode="dense",
                    limit=100,
                    **frozen,
                )
                paths = (
                    kb.moments(m.PRINCIPAL, query.text, limit=5, **frozen)
                    if split == "public"
                    else None
                )
                return hits, paths

            return _collect(root, questions, split, ids, retrieve)

        return _run(collect, kb.encoder.name, False)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/video-time"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--index", type=Path)
    group.add_argument("--archive", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Choose a new output file")
    report = json.dumps(run(args.root, args.index, args.archive), sort_keys=True, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8", newline="\n") as file:
            file.write(report + "\n")
    else:
        print(report)


if __name__ == "__main__":
    main()
