"""Evaluate ordinary offline chat on the frozen ticket panel, without resolver hints.

Run this same module twice with the respective checkout's src first on PYTHONPATH.
Use --output before.json and --output after.json, then --compare before.json after.json.
Each run uses one split in a new catalog. Only anonymous decisions in question order
are retained for pairing. Run --split dev separately for development.

Ask the original question with the collection only. Missing context is a refusal
case, never filled in from the annotation. Accept one complete field or its value
with numbered citations. Each cited passage must support that field, with an
optional highlight of the same entry's code. Refusals must have no citations,
supports or panel remedies. This tests the fixed panel, not open-ended semantics.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from omnimind import __version__
from omnimind.core import KnowledgeBase

from .tickets import _READER, _publish
from .tickets_data import FIELD, SHA256, Gold, field_value, load_panel

PROTOCOL = "omnimind-chat-tickets-v1"
_ANSWER = re.compile(r"([^\[\]\r\n]+) (\[[1-9][0-9]*\](?: ?\[[1-9][0-9]*\])*)")
_FIELDS = ("id", "document_id", "version", "source", "collection", "modality", "text", "meta")
_GROUNDED = {"supported", "unsupported", "wrong_answer"}


def _tickets(groups):
    return sorted((t for g in groups for t in g.tickets), key=lambda t: t.question)


def _reopen(ref, resolve, docs, current):
    """Reopen the actual citation and check its segment against the published revision."""
    try:
        hit = resolve(ref["id"])
        doc = docs[hit["document_id"]]
        start, end = hit["meta"]["char_start"], hit["meta"]["char_end"]
        body = doc.versions[-1]
        if (
            hit["id"] in current
            and all(ref[k] == hit[k] for k in _FIELDS)
            and ref["is_current"] is hit["is_current"] is True
            and type(ref["version"]) is type(hit["version"]) is int
            and hit["version"] == len(doc.versions)
            and hit["source"] == doc.source
            and hit["collection"] == "manuals"
            and hit["modality"] == "text"
            and type(start) is type(end) is int
            and 0 <= start < end <= len(body)
            and hit["text"] == body[start:end]
        ):
            return hit
    except (KeyError, PermissionError, TypeError, ValueError):
        pass
    return None


def _target(hit, support, gold: Gold, docs):
    """Compare absolute offsets, even when a neighboring code has the identical remedy."""
    a, b = support.get("start"), support.get("end")
    if (
        type(a) is not int
        or type(b) is not int
        or not 0 <= a < b <= len(hit["text"])
        or hit["text"][a:b] != support.get("quote")
    ):
        return None
    origin = hit["meta"]["char_start"]
    body = docs[hit["document_id"]].versions[-1]
    for ref in gold.evidence:
        if ref.source != hit["source"] or ref.version != hit["version"]:
            continue
        code_at = ref.code_start - origin
        if (
            code_at < 0
            or hit["text"][code_at : code_at + len(gold.code)].upper() != gold.code.upper()
        ):
            continue
        if (a, b) == (code_at, code_at + len(gold.code)):
            return "code", ref
        line = body[ref.quote_start : ref.quote_end]
        # The panel validator already checks which code owns this complete field.
        value_start = ref.quote_start + len(line.rstrip()) - len(gold.answer)
        if (origin + a, origin + b) in (
            (ref.quote_start, ref.quote_end),
            (value_start, value_start + len(gold.answer)),
        ) and field_value(line) == gold.answer:
            return "remedy", ref
    return None


def _judge(result, gold: Gold, docs, current, resolve, remedies):
    if not isinstance(result, dict):
        return "invalid"
    refs, supports = result.get("citations"), result.get("supports")
    if not isinstance(refs, list) or not isinstance(supports, list):
        return "invalid"
    # Check all references, even on a wrong answer or a purported refusal.
    hits = [_reopen(ref, resolve, docs, current) for ref in refs]
    text = result.get("answer")
    if not isinstance(text, str) or not text.strip() or type(result.get("grounded")) is not bool:
        return "invalid"
    if not result["grounded"]:
        if (
            refs
            or supports
            or re.search(r"\[\d+\]|处理办法\s*[:：=]", text)
            or any(r in text for r in remedies)
        ):
            return "invalid"
        return "refused"
    match = _ANSWER.fullmatch(text)
    if not gold.answer or not match:
        return "wrong_answer"
    lines = {
        doc.versions[-1][ref.quote_start : ref.quote_end]
        for ref in gold.evidence
        for doc in docs.values()
        if doc.source == ref.source
    }
    if match[1] != gold.answer and match[1] not in lines:
        return "wrong_answer"
    markers = re.findall(r"\[(\d+)\]", match[2])
    expected = set(range(1, len(refs) + 1))
    if (
        not refs
        or None in hits
        or len({hit["id"] for hit in hits}) != len(refs)
        or len(markers) != len(refs)
        or set(markers) != {str(i) for i in expected}
    ):
        return "unsupported"
    used = {"remedy": {}, "code": {}}
    for support in supports:
        i = support.get("citation") if isinstance(support, dict) else None
        if type(i) is not int or i not in expected:
            return "unsupported"
        target = _target(hits[i - 1], support, gold, docs)
        if not target:
            return "unsupported"
        kind, ref = target
        if i in used[kind]:
            return "unsupported"
        used[kind][i] = ref
    if used["remedy"].keys() != expected or any(
        used["remedy"][i] != ref for i, ref in used["code"].items()
    ):
        return "unsupported"
    return "supported"


def _report(split, version, outcomes):
    if not isinstance(version, str) or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise ValueError("Invalid package version")
    tickets = _tickets(load_panel(None, split))
    if not isinstance(outcomes, list) or len(outcomes) != len(tickets):
        raise ValueError("Expected one decision per question")
    totals = Counter()
    for ticket, outcome in zip(tickets, outcomes, strict=True):
        positive = ticket.gold.answer is not None
        if (
            not isinstance(outcome, str)
            or outcome not in {*_GROUNDED, "refused", "invalid"}
            or (not positive and outcome in {"supported", "unsupported"})
        ):
            raise ValueError("Inconsistent ticket decision")
        totals.update(
            questions=1,
            positives=int(positive),
            nulls=int(not positive),
            grounded=int(outcome in _GROUNDED),
            answered_with_correct_evidence=int(outcome == "supported"),
            wrong_answers=int(positive and outcome == "wrong_answer"),
            unsupported_answers=int(outcome == "unsupported"),
            missed_answers=int(positive and outcome == "refused"),
            correct_refusals=int(not positive and outcome == "refused"),
            false_answers=int(not positive and outcome in _GROUNDED),
            invalid_responses=int(outcome == "invalid"),
            conflicts=int(ticket.gold.status == "conflict"),
            conflicts_refused=int(ticket.gold.status == "conflict" and outcome == "refused"),
        )
    totals["passed"] = totals["answered_with_correct_evidence"] + totals["correct_refusals"]
    return {
        "protocol": PROTOCOL,
        "fixture_sha256": SHA256,
        "omnimind": version,
        "split": split,
        "encoder": "local-v2",
        "reader": "default",
        "summary": dict(totals),
        "outcomes": outcomes,
    }


def evaluate(*, split="holdout"):
    groups = load_panel(None, split)
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_ANN="exact",
        OMNIMIND_ANSWER_READER="default",
        OMNIMIND_ANSWER_HOPS="1",
        HF_HUB_OFFLINE="1",
    )
    remedies = {
        field_value(line)
        for group in groups
        for doc in group.documents
        for body in doc.versions
        for line in body.splitlines()
        if line.startswith(FIELD + ":")
    }
    outcomes = []
    with patch.dict(os.environ, config, clear=True), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with closing(KnowledgeBase(root / "catalog")) as kb:
            if kb.encoder.name != "local-v2":
                raise RuntimeError("Expected the frozen local encoder")
            docs, current, _ = _publish(kb, root, groups)

            def resolve(uid):
                return kb.evidence(_READER, uid)

            for ticket in _tickets(groups):
                # The normal chat API gets no gold tags, codes, fields or answer choices.
                result = kb.answer(_READER, ticket.question, collection="manuals")
                outcomes.append(_judge(result, ticket.gold, docs, current, resolve, remedies))
    return _report(split, __version__, outcomes)


def compare(before, after):
    """Pair only reports from the same fixed panel, split and evaluation contract."""
    split = before["split"]
    for report in (before, after):
        expected = _report(split, report["omnimind"], report["outcomes"])
        if json.dumps(report, sort_keys=True) != json.dumps(expected, sort_keys=True):
            raise ValueError("Incompatible or inconsistent ticket reports")
    counts = {
        k: dict(gained=0, lost=0, both_passed=0, both_failed=0)
        for k in ("all", "positives", "nulls")
    }
    for ticket, a, b in zip(
        _tickets(load_panel(None, split)), before["outcomes"], after["outcomes"], strict=True
    ):
        positive = ticket.gold.answer is not None
        target = "supported" if positive else "refused"
        if (a == target) == (b == target):
            key = "both_passed" if a == target else "both_failed"
        else:
            key = "gained" if b == target else "lost"
        counts["all"][key] += 1
        counts["positives" if positive else "nulls"][key] += 1
    return {
        "protocol": PROTOCOL,
        "fixture_sha256": SHA256,
        "split": split,
        "before": {k: before[k] for k in ("omnimind", "summary")},
        "after": {k: after[k] for k in ("omnimind", "summary")},
        "paired": counts,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--split", choices=("dev", "holdout"), default="holdout")
    mode.add_argument("--compare", nargs=2, type=Path, metavar=("BEFORE", "AFTER"))
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        if args.output and args.output.exists():
            raise ValueError("Choose a new report path")
        if args.compare:
            result = compare(*(json.loads(path.read_bytes()) for path in args.compare))
        else:
            result = evaluate(split=args.split)
        raw = json.dumps(result, indent=2, sort_keys=True, allow_nan=False)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf8", newline="\n") as f:
                f.write(raw + "\n")
        else:
            print(raw)
    except (ValueError, TypeError, KeyError, OSError, RuntimeError):
        parser.exit(2, "Check the fixed chat ticket panel, report compatibility and output path.\n")


if __name__ == "__main__":
    main()
