"""ESC-50 fold 1 event order stress test. Only write aggregate results."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import statistics
import sys
import tempfile
import wave
from collections import defaultdict
from pathlib import Path

from omnimind.types import Principal

from .audio_queries import FROZEN, SCENES
from .metrics import paired_delta

RATE = 44_100
FIRST = (0, 5)
SECOND = (16, 21)
GAP = SECOND[0] - FIRST[1]
DOMAIN = "sequence-v1/"
LANGUAGES = ("en", "zh")


def _hash(text: str) -> str:
    return hashlib.sha256((DOMAIN + text).encode()).hexdigest()


def pairings(data: Path) -> list[tuple[str, str]]:
    """Return filenames only, never using model output, loudness or event quality."""
    categories = defaultdict(list)
    with (data / "meta" / "esc50.csv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            if row["fold"] == "1":
                name = row["filename"]
                if not re.fullmatch(r"1-[0-9]+-[A-Z]-[0-9]+\.wav", name):
                    raise ValueError("Unexpected ESC-50 filename")
                categories[row["category"]].append(name)
    if set(categories) != {s[0] for s in SCENES} or any(
        len(set(files)) != 8 or len(files) != 8 for files in categories.values()
    ):
        raise ValueError("Expected eight fold-1 recordings per class")
    return [(label, min(categories[label], key=_hash)) for label in sorted(categories, key=_hash)]


def _read(path: Path) -> bytes:
    with wave.open(str(path), "rb") as source:
        if source.getparams()[:5] != (1, 2, RATE, RATE * 5, "NONE"):
            raise ValueError("Expected five seconds of 44.1 kHz mono 16-bit PCM")
        samples = source.readframes(RATE * 5)
    if len(samples) != RATE * 10:
        raise ValueError("Truncated ESC-50 recording")
    return samples


def _join(folder: Path, left: bytes, right: bytes) -> Path:
    samples = left + bytes(GAP * RATE * 2) + right
    path = folder / (hashlib.sha256(samples).hexdigest() + ".wav")
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        out.writeframes(samples)
    return path


def corpus(data: Path, folder: Path):
    selected = pairings(data)
    samples = {label: _read(data / "audio" / name) for label, name in selected}
    scenes = hashlib.sha256(
        json.dumps(SCENES, ensure_ascii=False, separators=(",", ":")).encode()
    ).hexdigest()
    if scenes != FROZEN["queries"]:
        raise ValueError("Changed scene panel")
    pairs = []
    digest = hashlib.sha256(scenes.encode())
    for i in range(0, 50, 2):
        a, b = selected[i][0], selected[i + 1][0]
        digest.update(f"{a}/{b}/".encode())
        for first, then in ((a, b), (b, a)):
            path = _join(folder, samples[first], samples[then])
            pairs.append((first, then, path))
            digest.update(path.stem.encode())
    if len({path for _, _, path in pairs}) != 50:
        raise ValueError("Duplicate event document")
    return pairs, digest.hexdigest()


FINGERPRINT = "34c23bb40ea471d50eafef412169b8ed992c70baf7eb7c27307bc81a34d134a7"


def _covered(hit: dict, interval: tuple[int, int]) -> bool:
    lo, hi = interval
    return min(hit["end"], hi) - max(hit["start"], lo) >= (hi - lo) * 0.5


def score(ranked: list[dict], expected: str, reverse: str) -> dict:
    ids = [row["first"]["document_id"] for row in ranked]
    if len(ids) != len(set(ids)) or any(
        row["first"]["document_id"] != row["then"]["document_id"]
        or row["first"]["end"] > row["then"]["start"] + 1e-6
        for row in ranked
    ):
        raise ValueError("Invalid ordered evidence")
    top = ids[:1] == [expected]
    strict = top and _covered(ranked[0]["first"], FIRST) and _covered(ranked[0]["then"], SECOND)
    return {
        "grounded@1": int(strict),
        "hit@1": int(top),
        "hit@5": int(expected in ids[:5]),
        "reversed@1": int(ids[:1] == [reverse]),
        "other@1": int(bool(ids) and ids[0] not in {expected, reverse}),
        "empty": int(not ids),
    }


def summarize(pairs: list[list[dict]]) -> dict:
    if not pairs or any(len(pair) != 2 for pair in pairs):
        raise ValueError("Each pair must include both directions")
    rows = [row for pair in pairs for row in pair]
    return {
        "n": len(rows),
        "counts": {key: sum(row[key] for row in rows) for key in rows[0]},
        "both_directions_grounded": sum(all(row["grounded@1"] for row in p) for p in pairs),
        "both_directions_hit": sum(all(row["hit@1"] for row in p) for p in pairs),
    }


def run(data: Path, folder: Path, check_only: bool = False) -> dict:
    from omnimind.core import KnowledgeBase

    docs, digest = corpus(data, folder)
    if digest != FINGERPRINT:
        raise ValueError("Unexpected dataset or event pairings")
    if check_only:
        return {"fingerprint": digest, "documents": len(docs)}
    if os.getenv("OMNIMIND_AUDIO_MODE") != "clap" or not os.getenv("OMNIMIND_TRANSLATION_PATH"):
        raise ValueError("Set CLAP mode and a local Chinese translation model")
    if os.getenv("OMNIMIND_ASR_MODEL") or os.getenv("OMNIMIND_RERANK_MODEL"):
        raise ValueError("Disable ASR and reranking")
    kb = KnowledgeBase(folder / "index")
    who = Principal("sequence", frozenset({"benchmark"}), True)
    ids = {}
    for i, (a, b, path) in enumerate(sorted(docs, key=lambda x: x[2].stem), 1):
        ids[a, b] = kb.ingest(who, path, "benchmark")["id"]
        if i % 10 == 0:
            print(f"Indexed {i}/50", file=sys.stderr, flush=True)
    if len(set(ids.values())) != len(docs):
        raise ValueError("Unexpected merged documents")
    with kb.connection() as db:
        chunks = db.execute(
            """SELECT c.start,c.end,a.vec IS NOT NULL,a.encoder FROM chunks c
               LEFT JOIN audio_vectors a USING(seq)"""
        ).fetchall()
    if not chunks or any(
        encoder != kb.sound.encoder.name or (start < FIRST[1] and end > SECOND[0])
        for start, end, _, encoder in chunks
    ):
        raise ValueError("Mixed or missing windows")
    description = {label: (en, zh) for label, en, zh in SCENES}
    panels = {}
    for lang, label in enumerate(LANGUAGES):
        scored = []
        for a, b, _ in docs:
            hits = kb.sequence(
                who,
                description[a][lang],
                description[b][lang],
                collection="benchmark",
                limit=5,
                max_gap=20,
            )
            scored.append(score(hits, ids[a, b], ids[b, a]))
        panels[label] = [scored[i : i + 2] for i in range(0, 50, 2)]
        print(f"Evaluated {label} panel", file=sys.stderr, flush=True)
    grouped = [en + zh for en, zh in zip(panels["en"], panels["zh"], strict=True)]
    means = [statistics.fmean(item["grounded@1"] for item in group) for group in grouped]
    interval = paired_delta(means, [0.0] * len(means), 10000, 42)
    return {
        "fingerprint": digest,
        "scene_fingerprint": FROZEN["queries"],
        "source_fold": 1,
        "pairs": 25,
        "documents": 50,
        "events_s": [FIRST, SECOND],
        "max_gap_s": 20,
        "windows": len(chunks),
        "audible_windows": sum(row[2] for row in chunks),
        "mixed_windows": 0,
        "encoder": kb.sound.encoder.name,
        "translation": True,
        "panels": {k: summarize(v) for k, v in panels.items()},
        "all_four_grounded_pairs": sum(value == 1 for value in means),
        "primary_grounded@1": {
            "mean": interval["delta"],
            "low": interval["low"],
            "high": interval["high"],
        },
        "bootstrap": {"unit": "event_pair", "samples": 10000, "seed": 42},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="audio-sequence-") as scratch:
        results = run(args.data, Path(scratch), args.check_only)
    text = json.dumps(results, sort_keys=True, indent=2)
    print(text)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
