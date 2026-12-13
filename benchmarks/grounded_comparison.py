"""Reproduce paired Panel C test comparisons using a prepared, idle local catalog.

Run as a standalone process. Only fact and quote use the explicitly configured
loopback service. Keep its model, sampling and context settings fixed.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import math
import os
import random
import shutil
import sqlite3
import sys
from contextlib import closing, contextmanager
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from omnimind import __version__, span_model
from omnimind.answer import reader_mode

from . import grounded_qa as qa

READERS = ("fact", "default", "span", "quote")
DRAWS = 10_000
SEED = 42


def exact_p(wins, losses):
    """Two-sided exact McNemar, conditioned on the discordant pair count."""
    if any(type(n) is not int or n < 0 for n in (wins, losses)):
        raise ValueError("Invalid pair counts")
    discordant = wins + losses
    tail = sum(math.comb(discordant, k) for k in range(min(wins, losses) + 1))
    return min(1.0, 2 * tail / (1 << discordant))


def _counts(pairs):
    return {
        "n": len(pairs),
        "fact_wins": pairs.count((1, 0)),
        "control_wins": pairs.count((0, 1)),
        "both_pass": pairs.count((1, 1)),
        "both_fail": pairs.count((0, 0)),
    }


def _paired(groups, fact, control):
    pairs = list(zip(fact, control, strict=True))
    pos, neg = [], []
    for group, pair in zip(groups, pairs, strict=True):
        (pos if group else neg).append(pair)
    if not pos or len(pos) != len(neg):
        raise ValueError("Expected balanced answerability classes")
    counts = _counts(pairs)
    wins, losses = counts["fact_wins"], counts["control_wins"]
    # Draw whole question pairs within answerability strata. Each page occurs once.
    a = [x - y for x, y in pos]
    b = [x - y for x, y in neg]
    rng = random.Random(SEED)
    draws = sorted(
        sum(rng.choices(a, k=len(a))) + sum(rng.choices(b, k=len(b))) for _ in range(DRAWS)
    )
    n = len(pairs)
    return {
        **counts,
        "answerable": _counts(pos),
        "null": _counts(neg),
        "primary_delta_fact_minus_control": (wins - losses) / n,
        "mcnemar_exact_two_sided_p": exact_p(wins, losses),
        "bootstrap_delta_ci95": [draws[DRAWS // 40] / n, draws[DRAWS * 39 // 40] / n],
    }


def comparisons(groups, successes):
    if set(successes) != set(READERS):
        raise ValueError("Missing reader")
    for row in (groups, *successes.values()):
        if any(type(x) is not int or x not in (0, 1) for x in row):
            raise ValueError("Nonbinary outcome")
    results = {name: _paired(groups, successes["fact"], successes[name]) for name in READERS[1:]}
    # Family of three prespecified comparisons. Always report the raw p as well.
    field = "mcnemar_exact_two_sided_p"
    previous = 0.0
    for rank, row in enumerate(sorted(results.values(), key=lambda x: x[field])):
        adjusted = min(1.0, row[field] * (len(results) - rank))
        previous = row["holm_adjusted_p"] = max(previous, adjusted)
    return results


def _profiles(local_quote):
    """Validate all four environments before opening the library or selecting questions."""
    if not local_quote:
        raise ValueError("Explicit --local-quote is required")
    base = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    base.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_ANN="exact",
        OMNIMIND_ANSWER_HOPS="1",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_CACHE_MB="160",
        HF_HUB_OFFLINE="1",
        TOKENIZERS_PARALLELISM="false",
    )
    profiles = {}
    for reader in READERS:
        env = dict(base, OMNIMIND_ANSWER_READER=reader)
        generated = reader in {"fact", "quote"}
        if generated:
            for key in ("OMNIMIND_ANSWER_URL", "OMNIMIND_ANSWER_MODEL", "OMNIMIND_ANSWER_API_KEY"):
                if key in os.environ:
                    env[key] = os.environ[key]
        if reader in {"span", "quote"}:
            env["OMNIMIND_SPAN_PATH"] = os.getenv("OMNIMIND_SPAN_PATH", "")
        if reader == "span":
            env["OMNIMIND_SPAN_MIN_MARGIN"] = "8.0"
        with patch.dict(os.environ, env, clear=True):
            qa._quote_config(generated)
            reader_mode()
        profiles[reader] = env
    if span_model.verify_span_model() != "tinyroberta-squad2-int8":
        raise ValueError("Expected the pinned TinyRoBERTa SQuAD 2 INT8 snapshot")
    if any(find_spec(name) is None for name in ("pyarrow", "onnxruntime", "tokenizers")):
        raise RuntimeError("Install PyArrow and the project's span extra before scoring")
    return profiles


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _snapshot(root):
    if (root / ".nq-benchmark").read_text() != qa.PIN_C["corpus"]:
        raise ValueError("Expected the prepared Panel C index")
    for suffix in ("-wal", "-journal"):
        side = root / ("catalog.sqlite3" + suffix)
        if side.exists() and side.stat().st_size:
            raise ValueError("Stop writers and checkpoint the benchmark index first")
    return _sha(root / "catalog.sqlite3")


@contextmanager
def _replica(work, source, digest):
    """Allow schema initialization only in a fresh copy of a complete text index."""
    with TemporaryDirectory(dir=work, prefix=".comparison-") as tmp:
        root = Path(tmp)
        for name in (".nq-benchmark", "catalog.sqlite3"):
            shutil.copyfile(source / name, root / name)
        if _snapshot(root) != digest or _snapshot(source) != digest:
            raise ValueError("Catalog changed during comparison")
        # Refuse a partial index before build_index can ingest any missing documents.
        uri = (root / "catalog.sqlite3").resolve().as_uri() + "?mode=ro&immutable=1"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            rows = db.execute(
                "SELECT digest,source,segments FROM documents WHERE tenant=? AND collection=? "
                "AND retired_at IS NULL ORDER BY digest",
                (qa.WHO.tenant, qa.COLLECTION),
            ).fetchall()
            chunks = db.execute("SELECT COUNT(*) FROM chunks JOIN vectors USING(seq)").fetchone()[0]
        if (
            qa._sha(qa._dump([key for key, _, _ in rows])) != qa.PIN_C["corpus"]
            or any(name != key + ".txt" for key, name, _ in rows)
            or chunks != sum(n for _, _, n in rows)
        ):
            raise ValueError("Incomplete benchmark index")
        (root / "objects").mkdir()
        for key, name, _ in rows:
            target = root / "objects" / name
            shutil.copyfile(source / "objects" / name, target)
            if _sha(target) != key:
                raise ValueError("Stored original changed")
        yield root


def compare(work, *, local_quote, index_dir=None, source=None, source_a=None, source_b=None):
    profiles = _profiles(local_quote)
    original = index_dir or work / "index-local"
    digest = _snapshot(original)
    summaries, successes = {}, {}
    groups = None
    for reader, env in profiles.items():
        print(f"Panel C test, reader {reader}", file=sys.stderr, flush=True)
        strata, outcomes = [], []

        def record(answerable, success, *, strata=strata, outcomes=outcomes):
            if type(answerable) is not bool:
                raise ValueError("Missing answerability class")
            strata.append(int(answerable))
            outcomes.append(success)

        # evaluate pins the ordered question set, observes the first search, and
        # verifies the original cited coordinates before notifying the callback.
        with _replica(work, original, digest) as root, patch.dict(os.environ, env, clear=True):
            result = qa.evaluate(
                work,
                root,
                "test",
                panel="C",
                source=source,
                source_a=source_a,
                source_b=source_b,
                allow_local_quote=reader in {"fact", "quote"},
                _on_outcome=record,
            )
        if groups is None:
            groups = strata
        if (
            strata != groups
            or len(strata) != 2 * qa.PANEL["test"]
            or result["questions_sha256"] != qa.PIN_C["panels"]["test"]
            or result["reader"] != reader
            or result["primary"] != round(sum(outcomes) / len(strata), 6)
        ):
            raise ValueError("Reader outcomes disagree with the frozen split or aggregate")
        summaries[reader] = result
        successes[reader] = outcomes
        gc.collect()  # release the completed reader's catalog and dense cache
    if _snapshot(original) != digest:
        raise ValueError("Catalog changed during comparison")
    return {
        "omnimind": __version__,
        "catalog_sha256": digest,
        "order": list(READERS),
        "bootstrap": {"draws": DRAWS, "seed": SEED, "paired_within": "answerability"},
        "readers": summaries,
        "fact_vs_control": comparisons(groups, successes),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--local-quote", action="store_true", required=True)
    parser.add_argument("--work", type=Path, default=Path("work/nq-panelc"))
    parser.add_argument("--index-dir", type=Path)
    parser.add_argument("--data", type=Path, help="Local C shard")
    parser.add_argument("--source-a", type=Path)
    parser.add_argument("--source-b", type=Path)
    parser.add_argument("--output", type=Path, help="New aggregate JSON file (default stdout)")
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Choose a new output path")
    report = compare(
        args.work,
        local_quote=args.local_quote,
        index_dir=args.index_dir,
        source=args.data,
        source_a=args.source_a,
        source_b=args.source_b,
    )
    text = json.dumps(report, indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf-8") as stream:
            print(text, file=stream)
    else:
        print(text)


if __name__ == "__main__":
    main()
