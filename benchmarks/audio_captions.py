"""Evaluate real, uploader-written descriptions against 256 CC0 FSD50K recordings.

See docs/audio-captions.md for the protocol, data attribution and limitations.
Network access is opt-in. Models and transcripts are never downloaded here.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import importlib.metadata
import json
import os
import platform
import re
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

import httpx

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

from .metrics import Target, aggregate, rank_scores

PROTOCOL = "fsd50k-eval-cc0-descriptions-v1"
REVISION = "ccf1acaff12f3f4a4c10052dddafbb6d22152c9b"
BASE = f"https://huggingface.co/datasets/Fhrozen/FSD50k/resolve/{REVISION}"
CC0 = "http://creativecommons.org/publicdomain/zero/1.0/"
META = "fsd-eval-metadata.json"
META_SHA = "ced921d00c4f7ace86b92c259689a1a40a8452808e93235021165ad2d8b77e6c"
IDS_SHA = "bf47a286ec7743c50618d5d27e4f5520996fb196861b5daeec515bc26a39c655"
AUDIO_SHA = "4a957613911ba43277e36c956d2349761272eaa2017ef604f2585d61f9364130"
N = 256
N_SEGMENTS = 534
LIMIT = 100
K = 10
ARTIFACTS = {"metadata": META_SHA, "selection": IDS_SHA, "audio": AUDIO_SHA}
FINGERPRINT = hashlib.sha256((PROTOCOL + META_SHA + IDS_SHA + AUDIO_SHA).encode()).hexdigest()
COMMON = set(
    "a an the and with in of to on is from was at are by my this it that when some off into then for as while".split()
)
EXCLUDED = re.compile(r"https?[:/]|www\.|[<>@#\[\]{}]|\.com|\.org|\d{5,}", re.I)


def _key(role: str, uid: str) -> str:
    return hashlib.sha256(f"{PROTOCOL}:{role}:{uid}".encode()).hexdigest()


def _words(text: str) -> tuple[str, ...]:
    return tuple(re.findall("[a-z]+", text.casefold()))


def _select(rows: dict, n: int) -> list[str]:
    """Choose once, without listening, using tags, or scoring any candidate."""
    if not rows or not all(uid.isascii() and uid.isdigit() for uid in rows):
        raise ValueError("Expected numeric Freesound IDs")
    frequencies = Counter(_words(r["description"]) for r in rows.values())
    selected = []
    authors = set()
    for uid in sorted(rows, key=lambda item: _key("select", item)):
        row = rows[uid]
        author = row["uploader"].strip().casefold()
        text = row["description"].strip()
        words = _words(text)
        if (
            row["license"] != CC0
            or not author
            or author in authors
            or not 8 <= len(words) <= 24
            or frequencies[words] != 1
            or len(set(words) & COMMON) < 2
            or not all(c.isascii() or c in "’‘“”–—" for c in text)
            or EXCLUDED.search(text)
        ):
            continue
        authors.add(author)
        selected.append(uid)
        if len(selected) == n:
            return selected
    raise ValueError("Insufficient eligible FSD50K recordings")


def _digest(path: Path) -> str:
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def _get(client: httpx.Client, url: str, path: Path, size: int, digest: str = "") -> None:
    """Store individual complete responses atomically. Refuse unexpected data."""
    if path.exists():
        return
    for attempt in range(3):
        try:
            with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
                output = Path(tmp) / "payload"
                with client.stream("GET", url) as response, output.open("wb") as writer:
                    response.raise_for_status()
                    for chunk in response.iter_bytes(65536):
                        if writer.tell() + len(chunk) > size:
                            raise ValueError("Oversized FSD50K file")
                        writer.write(chunk)
                if digest and _digest(output) != digest:
                    raise ValueError("Incorrect FSD50K metadata checksum")
                if not digest:
                    with output.open("rb") as audio:
                        header = audio.read(12)
                    if header[:4] != b"RIFF" or header[8:] != b"WAVE":
                        raise ValueError("Expected an original WAV recording")
                output.replace(path)
            return
        except httpx.HTTPError:
            if attempt == 2:
                raise RuntimeError(
                    "FSD50K download interrupted. Retry to reuse completed files."
                ) from None
            time.sleep(2**attempt)


@dataclass(frozen=True)
class Pair:
    path: Path
    digest: str
    query_id: str
    description: str


def prepare(root: Path, download: bool = False) -> list[Pair]:
    folder = root / "fsd-eval"
    metadata = root / META
    if download:
        folder.mkdir(exist_ok=True, parents=True)
        with httpx.Client(follow_redirects=True, timeout=60) as client:
            _get(
                client,
                f"{BASE}/metadata/eval_clips_info_FSD50K.json",
                metadata,
                4_542_354,
                META_SHA,
            )
    if not metadata.is_file():
        raise FileNotFoundError("FSD50K metadata missing. Use --download first.")
    if _digest(metadata) != META_SHA:
        raise ValueError("Unexpected FSD50K metadata")
    rows = json.loads(metadata.read_bytes())
    selected = _select(rows, N)
    if hashlib.sha256("\n".join(selected).encode()).hexdigest() != IDS_SHA:
        raise ValueError("Unexpected FSD50K subset")
    paths = {uid: folder / (_key("audio", uid) + ".wav") for uid in selected}
    if download:
        with (
            httpx.Client(follow_redirects=True, timeout=60) as client,
            ThreadPoolExecutor(4) as pool,
        ):

            def fetch(uid: str) -> None:
                _get(client, f"{BASE}/clips/eval/{uid}.wav", paths[uid], 2_700_000)

            for i, _ in enumerate(pool.map(fetch, selected), 1):
                if i % 32 == 0:
                    print(f"Checked {i}/{N} downloads", file=sys.stderr, flush=True)

    digest = hashlib.sha256()
    pairs = []
    for uid, path in paths.items():
        if not path.is_file():
            raise FileNotFoundError("Missing FSD50K recording. Try --download.")
        checksum = _digest(path)
        digest.update(bytes.fromhex(checksum))
        pairs.append(Pair(path, checksum, _key("query", uid), rows[uid]["description"].strip()))
    if len(set(p.digest for p in pairs)) != N or digest.hexdigest() != AUDIO_SHA:
        raise ValueError("Unexpected FSD50K audio. Use a fresh cache.")
    return pairs


class _Raw:
    name = "fsd-raw-v1"

    @staticmethod
    def enrich(batch):
        return batch


def _index(kb, principal, pairs: list[Pair]) -> tuple[dict[str, str], int]:
    names = {pair.path.name for pair in pairs}
    previous = {doc["source"]: doc for doc in kb.documents(principal, "benchmark")}
    if previous.keys() - names:
        raise ValueError("Foreign data in benchmark index")
    keys = {}
    segments = 0
    with kb.connection():
        for i, pair in enumerate(sorted(pairs, key=lambda pair: pair.path.name), 1):
            name = pair.path.name
            doc = previous.get(name) or kb.ingest(
                principal, pair.path, "benchmark", title="recording", source=name
            )
            if doc["sha256"] != pair.digest or doc["title"] != "recording" or doc["id"] in keys:
                raise ValueError("Unexpected recording in benchmark index")
            keys[doc["id"]] = name
            segments += doc["segments"]
            if i % 32 == 0:
                print(f"Indexed {i}/{len(pairs)}", file=sys.stderr, flush=True)
    if segments != N_SEGMENTS:
        raise ValueError(f"FSD50K segmentation changed ({segments} segments)")
    return keys, len(previous)


def _rank(hits: list[dict], keys: dict[str, str], target: str) -> dict:
    # Multiple time windows from one recording can occupy only one rank.
    seen = dict.fromkeys(keys[hit["document_id"]] for hit in hits)
    ranked = [{"doc": name} for name in list(seen)[:K]]
    scores = rank_scores(ranked, (Target(target),), K, 0.5)
    scores["recall@5"] = float(any(r["doc"] == target for r in ranked[:5]))
    scores["nonempty"] = float(bool(ranked))
    return scores


def _index_home(index: Path) -> None:
    marker = index / ".audio-caption-benchmark"
    if index.exists():
        if not marker.is_file() or marker.read_text() != FINGERPRINT:
            raise ValueError("Choose a new benchmark index or a verified FSD50K cache")
    else:
        index.mkdir(parents=True, exist_ok=False)
        marker.write_text(FINGERPRINT)


CLOTHO = "https://zenodo.org/records/4783391/files/clotho_metadata_"
AUDIT_FILES = {
    "clotho-development.csv": (
        CLOTHO + "development.csv",
        "b054a8d9d0f88436e7cf6341c82a70e9e975c3b3ddd560d9b04f2cd5fdc75949",
    ),
    "clotho-validation.csv": (
        CLOTHO + "validation.csv",
        "066026ae1bc20277614ae9d4fffea085d959f0b5e40120751b8d3e717f5faa97",
    ),
    "clotho-evaluation.csv": (
        CLOTHO + "evaluation.csv",
        "1b8a7c184d3b6472a57a21c4c38ff13ba0613e6014a9bf4379251387f435aa70",
    ),
    "esc50.csv": (
        "https://raw.githubusercontent.com/karolpiczak/ESC-50/33c8ce9eb2cf0b1c2f8bcf322eb349b6be34dbb6/meta/esc50.csv",
        "ca660da60191a97de289983a05821c9382d852a38a2ba8428980816b68cf6246",
    ),
}
EXCLUSION_SHA = "cb9c1ea717b5cfb515c1425b5cdddcba50d3b534a23ecc653ae02a29056be510"


def _overlap(root: Path, download: bool) -> tuple[set[str], dict]:
    """Intersect source identifiers only. The 256-document gallery remains fixed."""
    excluded = set()
    sources = {}
    if _digest(root / META) != META_SHA:
        raise ValueError("Expected the original FSD50K metadata")
    selected = set(_select(json.loads((root / META).read_bytes()), N))
    for name, (url, digest) in AUDIT_FILES.items():
        path = root / name
        if download:
            with httpx.Client(follow_redirects=True, timeout=60) as client:
                _get(client, url, path, 1_000_000, digest)
        if not path.is_file() or _digest(path) != digest:
            raise ValueError("Missing or unverified source metadata. Use --download.")
        with path.open(encoding="latin-1", newline="") as file:
            column = "src_file" if name == "esc50.csv" else "sound_id"
            ids = [r[column] for r in csv.DictReader(file)]
        common = selected.intersection(ids)
        excluded.update(_key("query", uid) for uid in common)
        sources[name] = {
            "sha256": digest,
            "matches": len(common),
            "unknown_ids": sum(not s.isdigit() for s in ids),
        }
    if hashlib.sha256("\n".join(sorted(excluded)).encode()).hexdigest() != EXCLUSION_SHA:
        raise ValueError("Unexpected overlap exclusion mask")
    return excluded, sources


def _summary(rows: list[dict]) -> dict:
    return {
        "n": len(rows),
        "counts": {
            name: int(sum(r["scores"][name] for r in rows))
            for name in ("hit@1", "recall@5", "recall@k", "nonempty")
        },
        "overall": aggregate([row["scores"] for row in rows]),
    }


def sensitivity(report: dict, root: Path, *, download: bool = False, trace: bool = False) -> dict:
    """Recompute exactly the registered subset from a complete primary trace."""
    if report["fingerprint"] != FINGERPRINT or "trace" not in report:
        raise ValueError("Use a primary FSD50K report produced with --trace")
    mode = report["audio_mode"]
    rows = report["trace"]["retrieval"][mode]
    excluded, sources = _overlap(root, download)
    expected = {_key("query", uid) for uid in _select(json.loads((root / META).read_bytes()), N)}
    if (
        len(rows) != N
        or {r["id"] for r in rows} != expected
        or _summary(rows) != report["retrieval"][mode]
    ):
        raise ValueError("Unexpected FSD50K query set or summary")
    kept = [row for row in rows if row["id"] not in excluded]
    result = {key: value for key, value in report.items() if key != "trace"}
    result.update(
        fingerprint=hashlib.sha256((FINGERPRINT + EXCLUSION_SHA).encode()).hexdigest(),
        queries=len(kept),
        retrieval={mode: _summary(kept)},
        sensitivity={
            "source_overlaps": sources,
            "excluded_queries": len(excluded),
            "excluded_sha256": EXCLUSION_SHA,
            "primary_fingerprint": FINGERPRINT,
        },
    )
    if trace:
        result["trace"] = {"retrieval": {mode: kept}}
    return result


def evaluate(pairs: list[Pair], index: Path, *, trace: bool = False) -> dict:
    if len(pairs) != N or len({p.query_id for p in pairs}) != N:
        raise ValueError("Wrong number of distinct FSD50K trials")
    _index_home(index)
    principal = Principal("bench", frozenset({"benchmark"}), True)
    mode = os.getenv("OMNIMIND_AUDIO_MODE", "off")
    rows = []
    with closing(KnowledgeBase(index, enricher=_Raw())) as kb:
        if kb.sound.mode != mode:
            raise ValueError("Requested audio mode is not active")
        keys, reused = _index(kb, principal, pairs)
        audio_encoder = kb.sound.encoder.name if mode != "off" else None
        if reused and audio_encoder:
            kb.sound.fill(kb, principal, "benchmark")
        for i, pair in enumerate(sorted(pairs, key=lambda p: p.query_id), 1):
            hits = kb.search(
                principal, pair.description, collection="benchmark", limit=LIMIT, mode="dense"
            )
            scores = _rank(hits, keys, pair.path.name)
            rows.append({"id": pair.query_id, "scores": scores})
            if i % 32 == 0:
                print(f"Queried {i}/{N}", file=sys.stderr, flush=True)
        encoder = kb.encoder.name

    report = {
        "protocol": PROTOCOL,
        "suite": "fsd50k-descriptions",
        "source": "10.5281/zenodo.4060432",
        "mirror": "Fhrozen/FSD50k",
        "revision": REVISION,
        "selection": "CC0, distinct uploaders, unique descriptions",
        "sha256": ARTIFACTS,
        "fingerprint": FINGERPRINT,
        "k": K,
        "candidates": LIMIT,
        "rank_unit": "document",
        "min_tiou": None,
        "queries": len(rows),
        "documents": len(pairs),
        "mode": "dense",
        "audio_mode": mode,
        "audio_encoder": audio_encoder,
        "omnimind": __version__,
        "index": {"encoder": encoder, "segments": N_SEGMENTS, "previously_indexed": reused},
        "retrieval": {mode: _summary(rows)},
        "python": platform.python_version(),
        "packages": {p: importlib.metadata.version(p) for p in ("av", "numpy", "scipy")},
    }
    if audio_encoder or encoder.startswith("gemma"):
        for pkg in ("torch", "transformers"):
            try:
                report["packages"][pkg] = importlib.metadata.version(pkg)
            except importlib.metadata.PackageNotFoundError:
                report["packages"][pkg] = "unavailable"
    if trace:
        report["trace"] = {"retrieval": {mode: rows}}
    return report


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/audio-captions"))
    parser.add_argument(
        "--download", action="store_true", help="Fetch missing files from the pinned mirror"
    )
    parser.add_argument(
        "--prepare-only", action="store_true", help="Validate inputs without loading an encoder"
    )
    parser.add_argument(
        "--encoder", choices=["local", "gemma"], default=os.getenv("OMNIMIND_ENCODER", "local")
    )
    parser.add_argument(
        "--audio-mode",
        choices=["off", "clap", "hybrid"],
        default=os.getenv("OMNIMIND_AUDIO_MODE", "off"),
    )
    parser.add_argument("--index", type=Path, help="Reuse a dedicated benchmark catalog")
    parser.add_argument(
        "--trace",
        action="store_true",
        help="Include private per-query scores for paired comparisons",
    )
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--audit-trace", type=Path, help="Apply the frozen source overlap check to a primary trace"
    )
    args = parser.parse_args(argv)
    if args.encoder not in {"local", "gemma"} or args.audio_mode not in {"off", "clap", "hybrid"}:
        parser.error("Use a local encoder and a supported audio mode")
    if args.output and (
        args.output.resolve() in {(args.root / f).resolve() for f in (META, *AUDIT_FILES)}
        or (args.audit_trace and args.output.resolve() == args.audit_trace.resolve())
        or (args.root / "fsd-eval").resolve() in args.output.resolve().parents
        or (args.index and args.index.resolve() in args.output.resolve().parents)
    ):
        parser.error("Store the report outside the inputs and catalog")
    if args.audit_trace and args.prepare_only:
        parser.error("Use --audit-trace only on a complete primary trace")
    if args.audit_trace:
        result = sensitivity(
            json.loads(args.audit_trace.read_text(encoding="utf8")),
            args.root,
            download=args.download,
            trace=args.trace,
        )
    else:
        pairs = prepare(args.root, args.download)
    if args.prepare_only:
        result = {"protocol": PROTOCOL, "pairs": len(pairs), "fingerprint": FINGERPRINT}
    elif not args.audit_trace:
        if os.getenv("OMNIMIND_TRANSLATION_PATH"):
            parser.error("Disable translation for this English benchmark")
        os.environ.update(
            OMNIMIND_ENCODER=args.encoder, OMNIMIND_AUDIO_MODE=args.audio_mode, OMNIMIND_ANN="exact"
        )
        with tempfile.TemporaryDirectory(dir=args.root) as tmp:
            result = evaluate(pairs, args.index or Path(tmp) / "index", trace=args.trace)
    payload = json.dumps(result, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(payload, encoding="utf8")
    print(payload if not args.output else f"Wrote {args.output.name}")


if __name__ == "__main__":
    main()
