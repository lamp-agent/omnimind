"""MomentBench 0.2.5 retrieval track, licensed NASA subset, aggregate output only."""

from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import math
import os
import platform
import random
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile, TemporaryDirectory
from urllib.request import Request, urlopen

import av

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.enrich import Enricher
from omnimind.types import Principal

REVISION = "8f84c4659ec0c7e1e78c8b40cfff4651972c395e"
BASE = f"https://huggingface.co/datasets/Mixpeek/momentbench/resolve/{REVISION}/"
PROTOCOL = "momentbench-0.2.5-nasa16-v1"
DOMAINS = ("aerospace", "robotics")
# NASA's source XMP metadata for these four releases flags third-party music.
EXCLUDE = frozenset(
    {
        "nasa-viper-lander-exit-test",
        "nasa-perseverance-twin-rover",
        "nasa-artemis-i-launch-recap",
        "nasa-viper-slope-lab-testing",
    }
)
FILES = {
    "corpus_manifests/sample_manifest.json": (
        28587,
        "9d133abb16f760f3ef0611882b43b604d9323702ebb0fd976b58ca6cab80b2cf",
    ),
    "queries/scored/aerospace_v0.2_scored.json": (
        409637,
        "5e639f771d3c8eed245efd701b7960cfe7f6f64fd889110eef9b60ce68573ec8",
    ),
    "queries/scored/robotics_v0.2_scored.json": (
        134614,
        "26cfb17382d1f3e47956021c3b25a0ce8921ae9b1002a16f3051fa3a95bd624b",
    ),
    "ATTRIBUTION.md": (7379, "2815203a3f2e4a74f07033cded88c3ed178125ac5ddd883b23f780849d4effc2"),
}
PRINCIPAL = Principal("evaluation", frozenset({"moments"}), True)


@dataclass(frozen=True)
class Span:
    asset: str
    start: float
    end: float

    def __post_init__(self):
        if not self.asset or not 0 <= self.start < self.end < math.inf:
            raise ValueError("Invalid video interval")


@dataclass(frozen=True)
class Query:
    text: str
    domain: str
    split: str
    tier: int
    gold: tuple[Span, ...]


def _verify(path: Path, size: int, sha: str) -> None:
    if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
        raise ValueError(f"Expected {path.name} of size {size}. See --download.")
    with path.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != sha:
            raise ValueError(f"SHA-256 mismatch for {path.name}")


def _range(url: str, start: int, stop: int, size: int) -> bytes:
    request = Request(
        url, headers={"Range": f"bytes={start}-{stop}", "Accept-Encoding": "identity"}
    )
    with urlopen(request, timeout=40) as response:
        expected = f"bytes {start}-{stop}/{size}"
        if response.status != 206 or response.headers.get("Content-Range") != expected:
            raise ValueError("Unexpected media byte range")
        data = response.read(stop - start + 2)
        if len(data) != stop - start + 1:
            raise ValueError("Truncated or oversized media byte range")
        return data


def _asset(path: Path, relative: str, size: int, sha: str, download: bool) -> None:
    if download and not path.exists():
        path.parent.mkdir(exist_ok=True, parents=True)
        # A partial transfer must never be mistaken for a verified media source.
        with NamedTemporaryFile(dir=path.parent, delete=False) as target:
            tmp = Path(target.name)
            try:
                if relative in FILES:
                    with urlopen(BASE + relative, timeout=40) as response:
                        target.write(response.read(size + 1))
                else:
                    step = 8 * 1024**2
                    for start in range(0, size, step):
                        for attempt in range(4):
                            try:
                                data = _range(
                                    BASE + relative, start, min(start + step, size) - 1, size
                                )
                                break
                            except (OSError, ValueError):
                                if attempt == 3:
                                    raise
                                time.sleep(2**attempt)
                        target.write(data)
                target.close()
                _verify(tmp, size, sha)
                # Install without replacing an operator-provided file.
                path.hardlink_to(tmp)
            finally:
                target.close()
                tmp.unlink(missing_ok=True)
    _verify(path, size, sha)


def _select(assets: list[dict], questions: list[dict]) -> tuple[list[dict], list[Query]]:
    nasa = {a["asset_id"]: a for a in assets if a["vertical"] in DOMAINS}
    videos = {k: a for k, a in nasa.items() if k not in EXCLUDE}
    if any(
        a["license_status"] != "confirmed" or a["license"] != "public_domain"
        for a in videos.values()
    ):
        raise ValueError("Unexpected media license")
    seen = set()
    queries = []
    for row in questions:
        if (
            row["query_id"] in seen
            or row["split"] not in ("public", "rolling")
            or not row["text"].strip()
        ):
            raise ValueError("Invalid or duplicate scored query")
        seen.add(row["query_id"])
        gold = tuple(Span(g["asset_id"], g["t_in"], g["t_out"]) for g in row["gold_moments"])
        if any(g.asset not in nasa or g.end > nasa[g.asset]["duration_s"] + 0.05 for g in gold):
            raise ValueError("Target outside the source corpus")
        if any(g.asset not in videos for g in gold):
            continue  # Never turn omitted positives into no-answer questions.
        if (row["tier"] == 3) != (not gold):
            raise ValueError("Unexpected abstention label")
        queries.append(Query(row["text"], row["vertical"], row["split"], row["tier"], gold))
    return sorted(videos.values(), key=lambda v: v["file"]["sha256"]), queries


def prepare(root: Path, download: bool = False):
    for name, (size, digest) in FILES.items():
        _asset(root / Path(name).name, name, size, digest, download)
    assets = json.loads((root / "sample_manifest.json").read_bytes())
    questions = []
    for domain in DOMAINS:
        questions.extend(json.loads((root / f"{domain}_v0.2_scored.json").read_bytes()))
    videos, queries = _select(assets, questions)
    if (len(videos), len(queries), sum(not q.gold for q in queries)) != (16, 157, 24):
        raise ValueError("Unexpected NASA subset")

    def validate(video):
        spec = video["file"]
        path = root / "videos" / spec["name"]
        _asset(path, "videos/" + spec["name"], spec["bytes"], spec["sha256"], download)
        with av.open(str(path)) as stream:
            if (
                not stream.streams.video
                or not stream.streams.audio
                or stream.streams.subtitles
                or not stream.duration
                or abs(stream.duration / av.time_base - video["duration_s"]) > 0.05
                or not any(frame.to_ndarray().any() for frame in stream.decode(audio=0))
            ):
                raise ValueError("Video duration, audio, or subtitle validation failed")

    with ThreadPoolExecutor(max_workers=4 if download else 1) as pool:
        list(pool.map(validate, videos))
    return videos, queries


def _iou(a: Span, b: Span) -> float:
    if a.asset != b.asset:
        return 0.0
    overlap = max(0.0, min(a.end, b.end) - max(a.start, b.start))
    return overlap / ((a.end - a.start) + (b.end - b.start) - overlap)


@dataclass(frozen=True)
class Trial:
    query: Query
    first: float
    best: float
    empty: bool
    failed: bool
    video_hit: bool


def _score(query: Query, ranked: list[Span] | None) -> Trial:
    """None denotes a failed prediction. Only an explicit [] is an abstention."""
    if ranked is None:
        return Trial(query, 0.0, 0.0, False, True, False)
    if not query.gold:
        value = float(not ranked)
        return Trial(query, value, value, not ranked, False, False)
    ranked = ranked[:5]
    overlaps = [max(_iou(prediction, g) for g in query.gold) for prediction in ranked]
    right_video = any(p.asset == g.asset for p in ranked for g in query.gold)
    return Trial(
        query,
        overlaps[0] if overlaps else 0.0,
        max(overlaps, default=0.0),
        not ranked,
        False,
        right_video,
    )


def _interval(scores: list[int], clusters: list[str] | None = None) -> list[float]:
    groups = defaultdict(list)
    for i, value in enumerate(scores):
        groups[clusters[i] if clusters else i].append(value)
    rng = random.Random(0)
    data = [(sum(s), len(s)) for s in groups.values()]
    rates = []
    for _ in range(2000):
        selected = rng.choices(data, k=len(data))
        rates.append(sum(n for n, _ in selected) / sum(d for _, d in selected))
    rates.sort()
    return [round(rates[i], 6) for i in (50, 1950)]


def _summary(trials: list[Trial], *, clustered=False) -> dict:
    count = len(trials)
    if not count:
        return {"n": 0}
    hits = [int(t.first >= 0.5) for t in trials]

    def avg(values):
        return round(sum(values) / count, 6)

    result = {
        "n": count,
        "hit1": sum(hits),
        "hit5": sum(t.best >= 0.5 for t in trials),
        "recall@1": avg(hits),
        "recall@5": avg(t.best >= 0.5 for t in trials),
        "recall@1-tiou0.3": avg(t.first >= 0.3 for t in trials),
        "recall@1-tiou0.7": avg(t.first >= 0.7 for t in trials),
        "mean_best_tiou@5": avg(t.best for t in trials),
        "query_ci95": _interval(hits),
        "empty": sum(t.empty for t in trials),
        "failures": sum(t.failed for t in trials),
    }
    if clustered:
        keys = [t.query.gold[0].asset for t in trials]
        result.update(asset_clusters=len(set(keys)), asset_ci95=_interval(hits, keys))
    return result


def _report(trials: list[Trial], windows: dict[str, list[Span]]) -> dict:
    positives = [t for t in trials if t.query.gold]
    ceiling = sum(
        any(_iou(g, w) >= 0.5 for g in t.query.gold for w in windows[g.asset]) for t in positives
    )
    return {
        "all": _summary(trials),
        "positive": _summary(positives, clustered=True),
        "tier": {str(i): _summary([t for t in trials if t.query.tier == i]) for i in (1, 2, 3, 4)},
        "positive_split": {
            s: _summary([t for t in positives if t.query.split == s]) for s in ("public", "rolling")
        },
        "positive_domain": {
            s: _summary([t for t in positives if t.query.domain == s]) for s in DOMAINS
        },
        "diagnostics": {
            "positive_right_video_in_first5": sum(t.video_hit for t in positives),
            "positive_reachable_with_one_window": ceiling,
        },
    }


def _paired(trials: list[Trial], dense: list[Trial], split: str | None = None) -> dict:
    """Compare each positive with its own single-window run, clustering by source."""
    pairs = []
    for new, old in zip(trials, dense, strict=True):
        if new.query != old.query:
            raise ValueError("Unpaired MomentBench questions")
        if new.query.gold and (not split or new.query.split == split):
            pairs.append((new, old))
    if not pairs:
        return {"n": 0}
    sources = [t.query.gold[0].asset for t, _ in pairs]

    def compare(field):
        changes = [
            int(getattr(new, field) >= 0.5) - int(getattr(old, field) >= 0.5) for new, old in pairs
        ]
        return {
            "gained": changes.count(1),
            "lost": changes.count(-1),
            "delta": round(sum(changes) / len(pairs), 6),
            "asset_ci95": _interval(changes, sources),
        }

    return {
        "n": len(pairs),
        "asset_clusters": len(set(sources)),
        "recall@1": compare("first"),
        "recall@5": compare("best"),
    }


def _open_index(index: Path):
    encoder, enricher = Encoder(), Enricher()
    key = "|".join([PROTOCOL, __version__, encoder.name, enricher.name])
    marker = index / ".moment-index"
    if index.exists():
        if not marker.is_file() or marker.read_text(encoding="utf8") != key:
            raise ValueError("Use a new MomentBench index or a matching benchmark-only cache")
    else:
        index.mkdir(parents=True)
        marker.write_text(key, encoding="utf8")
    return KnowledgeBase(index, encoder=encoder, enricher=enricher)


def _index(kb, videos, root):
    prior = {d["source"]: d for d in kb.documents(PRINCIPAL, "moments")}
    if prior.keys() - {v["file"]["sha256"] for v in videos}:
        raise ValueError("Unexpected video in evaluation cache")
    ids = {}
    for i, video in enumerate(videos, 1):
        spec = video["file"]
        name = spec["sha256"]
        doc = prior.get(name) or kb.ingest(
            PRINCIPAL, root / "videos" / spec["name"], "moments", title="item", source=name
        )
        if doc["title"] != "item" or doc["sha256"] != name or doc["id"] in ids:
            raise ValueError("Invalid indexed video identity")
        ids[doc["id"]] = video["asset_id"]
        print(f"Indexed {i}/{len(videos)} ({doc['segments']} windows)", file=sys.stderr, flush=True)
    return ids, len(prior)


def _run(kb, queries, ids, mode):
    trials = []
    for query in queries:
        try:
            if mode == "moments":
                hits = kb.moments(PRINCIPAL, query.text, collection="moments", limit=5)
            else:
                hits = kb.search(PRINCIPAL, query.text, collection="moments", limit=5, mode=mode)
        except (ValueError, RuntimeError, OSError):
            trials.append(_score(query, None))
            continue
        ranked = [Span(ids[h["document_id"]], h["start"], h["end"]) for h in hits]
        trials.append(_score(query, ranked))
    return trials


def evaluate(root, index, videos, queries, mode, *, paired=False):
    if paired and mode != "moments":
        raise ValueError("Paired comparison requires moment retrieval")
    with closing(_open_index(index)) as kb:
        started = time.monotonic()
        ids, cached = _index(kb, videos, root)
        indexed = time.monotonic()
        trials = _run(kb, queries, ids, mode)
        retrieved = time.monotonic()
        dense = _run(kb, queries, ids, "dense") if paired else None
        finished = time.monotonic()
        # Gold-dependent diagnostics run only after every search has returned.
        windows = defaultdict(list)
        with kb.connection() as db:
            for doc, key in ids.items():
                windows[key] = [
                    Span(key, *row)
                    for row in db.execute(
                        "SELECT start,end FROM chunks WHERE doc=? ORDER BY pos", (doc,)
                    )
                ]
        result = {
            "encoder": kb.encoder.name,
            "enrichment": kb.enricher.name,
            "search": mode,
            "indexed": len(ids),
            "cached": cached,
            "windows": sum(map(len, windows.values())),
            "index_seconds": round(indexed - started, 3),
            "query_seconds": round(retrieved - indexed, 3),
            "scores": _report(trials, windows),
        }
        if dense is not None:
            result["paired_dense"] = {
                "query_seconds": round(finished - retrieved, 3),
                "scores": _report(dense, windows),
                "positive": _paired(trials, dense),
                "positive_split": {s: _paired(trials, dense, s) for s in ("public", "rolling")},
            }
        return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("work/video-time"))
    parser.add_argument("--index", type=Path, help="A dedicated resumable benchmark directory")
    parser.add_argument(
        "--download", action="store_true", help="Download missing verified NASA subset files"
    )
    parser.add_argument("--prepare-only", action="store_true")
    parser.add_argument("--encoder", choices=("local", "gemma"), default="local")
    search = parser.add_mutually_exclusive_group()
    search.add_argument("--mode", choices=("dense", "hybrid"), default="dense")
    search.add_argument(
        "--moments",
        dest="mode",
        action="store_const",
        const="moments",
        help="Request temporal spans through KnowledgeBase.moments",
    )
    parser.add_argument("--split", choices=("public", "rolling", "both"), default="both")
    parser.add_argument(
        "--paired",
        action="store_true",
        help="Rerun dense search for a paired comparison with --moments",
    )
    parser.add_argument("--asr", type=Path, help="Optional local Whisper directory for English ASR")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    if args.paired and (args.mode != "moments" or args.prepare_only):
        parser.error("--paired requires --moments without --prepare-only")
    if args.output and args.output.exists():
        parser.error("Choose a new output filename")
    videos, queries = prepare(args.root, args.download)
    if args.split != "both":
        queries = [query for query in queries if query.split == args.split]
    info = {
        "protocol": PROTOCOL,
        "revision": REVISION,
        "manifest_sha256": FILES["corpus_manifests/sample_manifest.json"][1],
        "documents": len(videos),
        "duration_seconds": round(sum(v["duration_s"] for v in videos), 2),
        "queries": len(queries),
        "omnimind": __version__,
    }
    if args.split != "both":
        info["split"] = args.split
    if args.mode == "moments":
        from omnimind import moments

        info["moments_sha256"] = hashlib.sha256(Path(moments.__file__).read_bytes()).hexdigest()
    if not args.prepare_only:
        os.environ.update(
            OMNIMIND_ENCODER=args.encoder,
            OMNIMIND_AUDIO_MODE="off",
            OMNIMIND_ANN="exact",
            OMNIMIND_VLM_URL="",
            OMNIMIND_VLM_MODEL="",
            OMNIMIND_RERANK_MODEL="",
            OMNIMIND_OCR="0",
            OMNIMIND_ASR_MODEL=str(args.asr or ""),
            OMNIMIND_ASR_LANGUAGE="en",
        )
        packages = ["av", "numpy", "pillow", "scipy"]
        if args.encoder == "gemma":
            packages.extend(["torch", "transformers", "torchvision"])
            info["device"] = os.getenv("OMNIMIND_GEMMA_DEVICE", "cpu")
        if args.asr:
            packages.extend(["faster-whisper", "ctranslate2"])
        info["python"] = platform.python_version()
        info["packages"] = {k: importlib.metadata.version(k) for k in packages}
        with TemporaryDirectory(dir=args.root) as scratch:
            info.update(
                evaluate(
                    args.root,
                    args.index or Path(scratch) / "index",
                    videos,
                    queries,
                    args.mode,
                    paired=args.paired,
                )
            )
    encoded = json.dumps(info, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        with args.output.open("x", encoding="utf8") as f:
            f.write(encoded)
    print(encoded if not args.output else f"Wrote {args.output.name}")


if __name__ == "__main__":
    main()
