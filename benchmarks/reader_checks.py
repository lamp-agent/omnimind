"""Frozen bilingual business QA acceptance checks on one shared distractor index."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

FIXTURE = Path(__file__).with_name("reader_cases.json")
DIGEST = "36655091d5683e450b524ecbbf072cc206125e45e26b21f18769c0084b274f48"
SITES = Path(__file__).with_name("fixtures") / "sites.json"
SITES_DIGEST = "5da946e77c7b80fddd328a058e8e31e016177502c65d3d68f8e81ad409db3131"
HOLDOUT = SITES.with_name("sites-holdout.json")
HOLDOUT_DIGEST = "241b5b6efbbb4ce99242ea7ca610b7d73cb9db278056dd8745b40e60277204b7"
RELEASE = SITES.with_name("sites-release.json")
RELEASE_DIGEST = "def09918b3769d0f661f97353a07fcd0d19857da36acac9fe3426ace44002c52"
_PANELS = {
    "business": ("reader-checks-v1", FIXTURE, DIGEST),
    "sites": ("reader-sites-v1", SITES, SITES_DIGEST),
    "sites-holdout": ("reader-sites-holdout-v1", HOLDOUT, HOLDOUT_DIGEST),
    "sites-release": ("reader-sites-release-v1", RELEASE, RELEASE_DIGEST),
}
_GROUPS = ("single", "missing", "multi")
_LANGUAGES = ("en", "zh")
_MARKERS = re.compile(r" \[\d+\](?=\s|$)")


def load_fixture(path: Path = FIXTURE) -> dict:
    return _load_locked(path, DIGEST)


def _load_locked(path: Path, digest: str) -> dict:
    raw = json.loads(path.read_text(encoding="utf-8"))
    canonical = json.dumps(raw, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    if hashlib.sha256(canonical.encode()).hexdigest() != digest:
        raise ValueError("The frozen reader acceptance fixture has changed")
    return raw


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _contains(text: str, answer: str) -> bool:
    value = _norm(answer)
    prefix = r"(?<![a-z0-9])" if re.match("[a-z0-9]", value) else ""
    suffix = r"(?![a-z0-9])" if re.search("[a-z0-9]$", value) else ""
    return bool(value and re.search(prefix + re.escape(value) + suffix, _norm(text)))


def _bindings(result: dict, evidence: dict[str, tuple[str, str]]) -> list[tuple[str, str]]:
    """Resolve quotations against the archived segments, independent of hit metadata."""
    citations, supports = result["citations"], result["supports"]
    if not isinstance(result["grounded"], bool) or not (
        result["grounded"] == bool(citations) == bool(supports)
    ):
        raise ValueError("Grounded flag, citations and supports disagree")
    used, quotes = set(), []
    for support in supports:
        i, start, end = (support[k] for k in ("citation", "start", "end"))
        if any(type(k) is not int for k in (i, start, end)) or not 1 <= i <= len(citations):
            raise ValueError("Invalid support index")
        hit = citations[i - 1]
        source, text = evidence[hit["id"]]
        quote = support["quote"]
        if (
            text != hit["text"]
            or not 0 <= start < end <= len(text)
            or text[start:end] != quote
            or not quote.strip()
            or f"{quote} [{i}]" not in result["answer"]
        ):
            raise ValueError("Support does not match the archived segment and visible marker")
        used.add(i)
        quotes.append((source, quote))
    if len(used) != len(citations):
        raise ValueError("Unbound citation")
    return quotes


def score(
    case: dict,
    result: dict,
    evidence: dict[str, tuple[str, str]],
    retrieved: set[str],
) -> dict[str, int]:
    """Require every fact in a visible quotation from its own designated source."""
    quotes = _bindings(result, evidence)
    facts = case["facts"]
    if not facts:
        return {"n": 1, "correct_refusals": int(not result["grounded"])}
    required = {f["source"] for f in facts}
    observed = {source for source, _ in quotes}
    supported = sum(
        any(
            source == fact["source"] and any(_contains(quote, value) for value in fact["values"])
            for source, quote in quotes
        )
        for fact in facts
    )
    complete = supported == len(facts)
    row = {
        "n": 1,
        "sources_at_8": int(required <= retrieved),
        "all_facts_supported": int(complete),
        "only_expected_sources_and_all_facts": int(complete and required == observed),
        "false_refusals": int(not result["grounded"]),
    }
    if len(facts) == 1:
        text = _norm(_MARKERS.sub("", result["answer"])).rstrip(".。!?！？")
        row["exact_short_answer"] = int(
            complete and any(text == _norm(value) for value in facts[0]["values"])
        )
    else:
        row["partial_only"] = int(0 < supported < len(facts))
    return row


def _summaries(rows: list[tuple[dict, dict]]) -> dict:
    output = {}
    for language in (*_LANGUAGES, "combined"):
        groups = {}
        for group in _GROUPS:
            total = Counter()
            kinds: dict[str, Counter] = {}
            for case, row in rows:
                if case["group"] != group or language not in {"combined", case["language"]}:
                    continue
                total.update(row)
                kinds.setdefault(case["kind"], Counter()).update(row)
            groups[group] = dict(total)
            if language != "combined":
                groups[group]["by_kind"] = {k: dict(v) for k, v in kinds.items()}
        output[language] = groups
    return output


def evaluate(
    reader: str = "default",
    model: Path | None = None,
    *,
    panel: str = "business",
    outcomes: bool = False,
) -> dict:
    """Run one mode per invocation. Only a requested span run loads a neural reader."""
    if reader not in {"default", "span"} or (reader == "span") != (model is not None):
        raise ValueError("Only --reader span requires --model")
    if panel not in _PANELS:
        raise ValueError("Unknown reader panel")
    suite, path, digest = _PANELS[panel]
    fixture = _load_locked(path, digest)
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    clean.update(
        OMNIMIND_ANSWER_READER=reader,
        OMNIMIND_ANSWER_HOPS="1",
        OMNIMIND_ENCODER="local",
        OMP_NUM_THREADS="2",
        OPENBLAS_NUM_THREADS="2",
        MKL_NUM_THREADS="2",
        TOKENIZERS_PARALLELISM="false",
    )
    if model is not None:
        clean["OMNIMIND_SPAN_PATH"] = str(model.resolve())
        if margin := os.getenv("OMNIMIND_SPAN_MIN_MARGIN"):
            clean["OMNIMIND_SPAN_MIN_MARGIN"] = margin
    with patch.dict(os.environ, clean, clear=True), TemporaryDirectory(prefix="reader-") as tmp:
        from omnimind import __version__
        from omnimind.core import KnowledgeBase
        from omnimind.types import Principal

        root = Path(tmp)
        kb = KnowledgeBase(root / "index")
        who = Principal("checks", frozenset({"archive"}), True)
        report = {
            "suite": suite,
            "fixture_sha256": digest,
            "omnimind": __version__,
            "reader": reader,
            "documents": len(fixture["documents"]),
            "questions": len(fixture["cases"]),
            "encoder": kb.encoder.name,
            "hops": 1,
        }
        if model is not None:
            from omnimind.span_model import verify_span_model
            from omnimind.span_reader import _DEFAULT_MARGIN

            report["model"] = verify_span_model(model)
            report["margin"] = float(clean.get("OMNIMIND_SPAN_MIN_MARGIN", _DEFAULT_MARGIN))

        # The index receives only raw records and opaque keys, never case labels.
        evidence = {}
        for key, text in sorted(fixture["documents"].items()):
            path = root / (key + ".txt")
            path.write_text(text, encoding="utf-8")
            doc = kb.ingest(who, path, "archive", source=key, title="Record")
            for hit in kb.segments(who, doc["id"], limit=100):
                evidence[hit["id"]] = (key, hit["text"])

        rows = []
        elapsed = 0.0
        for case in fixture["cases"]:
            question = case["question"]
            hits = kb.search(who, question, collection="archive", limit=8)
            retrieved = {evidence[h["id"]][0] for h in hits}
            start = perf_counter()
            reply = kb.answer(who, question, collection="archive", limit=6)
            elapsed += perf_counter() - start
            rows.append((case, score(case, reply, evidence, retrieved)))
        kb.close()
        report["answer_seconds_including_first_load"] = round(elapsed, 3)
        report["counts"] = _summaries(rows)
        if outcomes:
            report["outcomes"] = {
                case["id"]: bool(
                    row["only_expected_sources_and_all_facts"]
                    if case["facts"]
                    else row["correct_refusals"]
                )
                for case, row in rows
            }
        return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", choices=tuple(_PANELS), default="business")
    parser.add_argument("--reader", choices=("default", "span"), default="default")
    parser.add_argument("--model", type=Path, help="Pinned local snapshot for the span run")
    parser.add_argument("--output", type=Path, help="New aggregate JSON report")
    parser.add_argument(
        "--outcomes",
        action="store_true",
        help="Include pass or fail by case ID for paired comparisons",
    )
    args = parser.parse_args()
    if (args.reader == "span") != (args.model is not None):
        parser.error("Supply --model exactly when selecting --reader span")
    report = evaluate(args.reader, args.model, panel=args.panel, outcomes=args.outcomes)
    if args.output:
        with args.output.open("x", encoding="utf-8") as out:
            print(json.dumps(report, indent=2, ensure_ascii=False), file=out)
    brief = {
        name: {
            g: {k: v for k, v in scores.items() if k != "by_kind"} for g, scores in groups.items()
        }
        for name, groups in report["counts"].items()
    }
    print(json.dumps({**report, "counts": brief}, indent=2))


if __name__ == "__main__":
    main()
