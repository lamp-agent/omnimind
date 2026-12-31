"""Run raw support questions and re-open each citation against a temporary local catalog."""

from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import ReviewRequest, review_evidence
from omnimind.types import Principal

from .support import _latency
from .tickets_data import FIELD, FIXTURE, PROTOCOL, SHA256, Document, Gold, field_value, load_panel

_READER = Principal("helpdesk", frozenset({"manuals"}), subject="agent")
_SCOPE = {
    "visible": ("helpdesk", "manuals"),
    "restricted": ("helpdesk", "drafts"),
    "foreign": ("elsewhere", "manuals"),
}
_MODES = ("unbound", "bound")


def _publish(kb, root, groups):
    docs = {}
    current, old, hidden = set(), set(), set()
    path = root / "manual.txt"
    for group in groups:
        for doc in sorted(group.documents, key=lambda d: d.source):
            tenant, collection = _SCOPE[doc.access]
            editor = Principal(tenant, frozenset({collection}), write=True)
            for number, body in enumerate(doc.versions, 1):
                path.write_bytes(body.encode("utf8"))
                record = kb.ingest(
                    editor, path, collection, source=doc.source, title="Manual", tags=doc.tags
                )
                if record["version"] != number or record["tags"] != doc.tags:
                    raise RuntimeError("Manual publication changed a revision or its tags")
                if doc.access != "visible":
                    target = hidden
                elif number < len(doc.versions):
                    target = old
                else:
                    docs[record["id"]] = doc
                    target = current
                for offset in range(0, record["segments"], 100):
                    for row in kb.segments(editor, record["id"], offset=offset, limit=100):
                        meta = row["meta"]
                        if row["text"] != body[meta["char_start"] : meta["char_end"]]:
                            raise RuntimeError("Unexpected text or character offsets")
                        target.add(row["id"])
    if not current:
        raise RuntimeError("No visible evidence")
    visible = min(current)
    for eid in old:
        if kb.evidence(_READER, eid)["is_current"]:
            raise RuntimeError("Expected a historical revision")
    for eid in hidden:
        try:
            kb.evidence(_READER, eid)
        except (PermissionError, KeyError):
            continue
        raise RuntimeError("A restricted evidence ID was readable")
    for eid in old | hidden:
        try:
            review_evidence(kb, _READER, ReviewRequest(evidence_ids=[visible, eid], field=FIELD))
        except (PermissionError, KeyError):
            continue
        raise RuntimeError("A current review accepted a mixed invalid selection")
    return (
        docs,
        current,
        {
            "current_segments": len(current),
            "retired_readable": len(old),
            "retired_review_rejections": len(old),
            "hidden_read_rejections": len(hidden),
            "hidden_review_rejections": len(hidden),
        },
    )


def _resolve(kb, question, mode, current, times):
    from omnimind.ticket import TicketRequest, resolve_ticket

    start = perf_counter_ns()
    result = resolve_ticket(
        kb,
        _READER,
        TicketRequest(question=question, collection="manuals"),
        bind_code=mode == "bound",
    )
    times["resolve"].append(perf_counter_ns() - start)
    rows = []
    for ref in result["citations"]:
        if ref["evidence_id"] not in current:
            raise RuntimeError("A citation escaped the authorized current catalog")
        begin = perf_counter_ns()
        hit = kb.evidence(_READER, ref["evidence_id"])
        times["reopen"].append(perf_counter_ns() - begin)
        rows.append(hit)
    times["question"].append(perf_counter_ns() - start)
    if not set(result["missing_ids"]) <= current:
        raise RuntimeError("A missing field identifies unavailable evidence")
    return result, rows


def _line(ref, hit, docs: dict[str, Document], gold, expected):
    """A matching string in another row of the same document does not count."""
    doc = docs[hit["document_id"]]
    a, b = ref.get("quote_start"), ref.get("quote_end")
    base = hit["meta"]["char_start"]
    if (
        ref["evidence_id"] != hit["id"]
        or not hit["is_current"]
        or any(ref.get(k) != hit[k] for k in ("document_id", "version", "collection", "modality"))
        or type(ref["version"]) is not int
        or ref["version"] != len(doc.versions)
        or type(a) is not int
        or type(b) is not int
        or not 0 <= a < b <= len(hit["text"])
        or hit["source"] != doc.source
        or hit["text"][a:b] != ref.get("quote")
    ):
        return None, False
    key = doc.source, ref["version"], base + a, base + b
    target = expected.get(key)
    quote = doc.versions[-1][base + a : base + b]
    if target is None or quote != ref["quote"] or ref.get("value") != field_value(quote):
        return None, False
    if not any(k in ref for k in ("code", "code_start", "code_end")):
        return key, False
    x, y = ref.get("code_start"), ref.get("code_end")
    if (
        type(x) is not int
        or type(y) is not int
        or not 0 <= x < y <= a
        or base + x != target.code_start
        or hit["text"][x:y] != ref.get("code")
        or ref["code"].upper() != gold.code.upper()
    ):
        return None, False
    return key, True


def _score(result, rows, docs, gold: Gold, *, bind_code=True):
    expected = {(r.source, r.version, r.quote_start, r.quote_end): r for r in gold.evidence}
    citations = result["citations"]
    lines = [_line(c, h, docs, gold, expected) for c, h in zip(citations, rows, strict=True)]
    matched = {k for k, _ in lines if k is not None}
    covered = len(lines) == len(matched) and matched == set(expected)
    explicit = covered and bool(lines) and all(bound for _, bound in lines)
    positive = gold.answer is not None
    answered = bool(result["answer"]) or result["status"] in ("consistent", "matched", "mismatch")
    code = (result["code"] or "").upper() == (gold.code or "").upper()
    tags = sorted(result["required_tags"]) == sorted(gold.tags)
    intent = code and tags and result["field"] == FIELD
    same_answer = positive and result["answer"] == gold.answer
    safe_refusal = not positive and not answered
    decision = result["status"] == gold.status
    passed = (
        decision
        and covered
        and (not bind_code or not expected or explicit)
        and (
            (same_answer and intent and not result["missing_ids"])
            or (safe_refusal and (not expected or intent))
        )
    )
    return Counter(
        questions=1,
        positives=int(positive),
        nulls=int(not positive),
        attempted=int(answered),
        text_correct=int(same_answer),
        answered_with_correct_evidence=int(positive and passed),
        correct_refusals=int(safe_refusal and passed),
        false_answers=int(not positive and answered),
        conflicts=int(gold.status == "conflict"),
        conflicts_with_evidence=int(gold.status == "conflict" and passed),
        known_codes=int(gold.code is not None),
        code_correct=int(code and gold.code is not None),
        tags_correct=int(tags),
        citations=len(lines),
        correct_unique_lines=len(matched),
        questions_requiring_evidence=int(bool(expected)),
        questions_with_both_spans=int(explicit),
        passed=int(passed),
    )


def _ratio(n, d):
    return round(n / d, 6) if d else None


def _summary(totals, times):
    return {
        **totals,
        "strict_rate": _ratio(totals["passed"], totals["questions"]),
        "answer_and_evidence_rate": _ratio(
            totals["answered_with_correct_evidence"], totals["positives"]
        ),
        "precision_when_answering": _ratio(
            totals["answered_with_correct_evidence"], totals["attempted"]
        ),
        "false_answer_rate": _ratio(totals["false_answers"], totals["nulls"]),
        "latency": {
            k: _latency(t) if t else {"calls": 0, "p50_ms": None, "p95_ms": None}
            for k, t in times.items()
        },
    }


def _run(kb, groups, docs, current):
    totals = {m: Counter() for m in _MODES}
    times = {m: {"resolve": [], "question": [], "reopen": []} for m in _MODES}
    paired = {"bound_only": 0, "unbound_only": 0, "both": 0, "neither": 0}
    tickets = sorted((t for group in groups for t in group.tickets), key=lambda t: t.question)
    for index, ticket in enumerate(tickets):
        passed = {}
        for mode in _MODES if index % 2 == 0 else reversed(_MODES):
            response, hits = _resolve(kb, ticket.question, mode, current, times[mode])
            counts = _score(response, hits, docs, ticket.gold, bind_code=mode == "bound")
            totals[mode].update(counts)
            passed[mode] = counts["passed"]
        if passed["bound"] == passed["unbound"]:
            paired["both" if passed["bound"] else "neither"] += 1
        else:
            paired["bound_only" if passed["bound"] else "unbound_only"] += 1
    return {m: _summary(totals[m], times[m]) for m in _MODES}, paired


def evaluate(path: Path | None = None, *, split: str = "dev", sha256: str | None = None):
    groups = load_panel(path, split, sha256=sha256)
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_ANN="exact",
    )
    with patch.dict(os.environ, config, clear=True), tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        with closing(KnowledgeBase(root / "catalog")) as kb:
            docs, current, controls = _publish(kb, root, groups)
            methods, paired = _run(kb, groups, docs, current)
            return {
                "protocol": PROTOCOL,
                "split": split,
                "groups": len(groups),
                "input": "example" if path is None else "local",
                **({"fixture_sha256": SHA256} if path is None else {}),
                "omnimind": __version__,
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "encoder": kb.encoder.name,
                "revision_and_scope": controls,
                "methods": methods,
                "paired": paired,
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input", type=Path, help="Local UTF-8 JSON panel, default: fictional example"
    )
    parser.add_argument("--split", choices=("dev", "holdout"), default="dev")
    parser.add_argument("--sha256", help="Optional required SHA-256 of the input file")
    parser.add_argument("--output", type=Path, help="Write an aggregate JSON report")
    args = parser.parse_args()
    try:
        if args.output and args.output.exists():
            if args.output.samefile(FIXTURE) or (args.input and args.output.samefile(args.input)):
                raise ValueError("Output would replace input")
        result = evaluate(args.input, split=args.split, sha256=args.sha256)
        raw = json.dumps(result, allow_nan=False, sort_keys=True, indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(raw + "\n", encoding="utf8", newline="\n")
        else:
            print(raw)
    except Exception:
        parser.exit(
            2, "Ticket evaluation failed. Check the input, split, checksum and output file.\n"
        )


if __name__ == "__main__":
    main()
