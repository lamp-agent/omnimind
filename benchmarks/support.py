"""Offline fault-code retrieval and field review on synthetic support manuals."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import sqlite3
import tempfile
import time
from collections import Counter
from contextlib import closing
from pathlib import Path
from statistics import median
from unittest.mock import patch

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
from omnimind.storage import ReadingScope
from omnimind.types import Principal

SEED = 20261226
SCHEMA = "omnimind-support-v1"
DIGEST = "7332e9021939aee2fb469949c3107932a15bb3c182f6d764143c53f64f3ec1fe"
CODES = ("E17", "E170", "AE17", "E17-2", "B-42", "Z4.A", "FX/311", "A_21")
TAGS = (("M1", "v1"), ("M1", "v2"), ("M2", "v1"), ("M2", "v2"))
FIELD = "处理办法"
LIMIT = 5
PASSES = 3
PUBLIC = "manuals"
READER = Principal("support", frozenset({PUBLIC}), subject="technician")


def _order(value):
    return hashlib.sha256(f"{SEED}:{value}".encode()).hexdigest()


def _manifest():
    """Derive the reference sets from card identities, never from the retrieved text."""
    cards, old, tickets = [], [], []
    references = {}
    reviews = {}

    def add(code, tags, value, role="primary", *, tenant="support", collection=PUBLIC):
        key = _order("/".join((code, *tags, role)))[:16]
        body = f"故障码: {code}\n" + (f"{FIELD}: {value}" if value else "处理办法说明: 待补充")
        cards.append(dict(source=key, tenant=tenant, collection=collection, tags=tags, body=body))
        return key

    for index, code in enumerate(CODES):
        for pair, tags in enumerate(TAGS):
            kind = (index + pair) % 4
            action = f"选择选项 {index + 1}{pair + 1}" if kind != 3 else None
            key = add(code, tags, action)
            if pair == 0:
                old.append({**cards[-1], "body": f"故障码: {code}\n{FIELD}: 旧操作"})
            values = {key: action}
            if kind == 2:
                values[add(code, tags, "选择备用选项", "other")] = "选择备用选项"
            expected = action if kind == 0 and index % 2 == 0 else None
            if kind == 1:
                expected = "选择备用选项"
            status = (
                "matched" if expected else "consistent",
                "mismatch",
                "conflict",
                "insufficient",
            )[kind]
            references[code, tags] = list(values)
            reviews[code, tags] = dict(expected=expected, values=values, status=status)
    extra = add("X59", TAGS[0], "查看状态")
    references["X59", TAGS[0]] = [extra]
    reviews["X59", TAGS[0]] = dict(expected=None, values={extra: "查看状态"}, status="consistent")
    add("E17", TAGS[0], "隐藏动作", "restricted", collection="drafts")
    add("E17", TAGS[0], "隐藏动作", "foreign", tenant="other")

    for code in (*CODES, "X59", "E17-4", "FX/311-2", "A_211"):
        any_tags = []
        for tags in TAGS:
            sources = references.get((code, tags), [])
            any_tags.extend(sources)
            tickets.append(
                dict(
                    code=code.lower(), tags=tags, sources=sources, review=reviews.get((code, tags))
                )
            )
        tickets.append(dict(code=code.lower(), tags=(), sources=any_tags, review=None))
    tickets.sort(key=lambda t: _order("/".join((t["code"], *t["tags"]))))
    return dict(
        schema=SCHEMA,
        seed=SEED,
        field=FIELD,
        title="手册",
        old=old,
        cards=sorted(cards, key=lambda card: card["source"]),
        tickets=tickets,
    )


def _digest(manifest):
    raw = json.dumps(manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _publish(kb, root, manifest):
    path = root / "card.txt"
    visible = {}
    previous = []
    hidden = []
    for card in manifest["old"] + manifest["cards"]:
        owner = Principal(card["tenant"], frozenset({"*"}), write=True)
        collection = card["collection"]
        path.write_bytes(card["body"].encode())
        doc = kb.ingest(
            owner,
            path,
            collection,
            source=card["source"],
            tags=list(card["tags"]),
            title=manifest["title"],
        )
        (hit,) = kb.segments(owner, doc["id"])
        if hit["text"] != card["body"] or hit["tags"] != list(card["tags"]):
            raise RuntimeError("Unexpected manual contents")
        if collection != PUBLIC or owner.tenant != READER.tenant:
            hidden.append(hit["id"])
        else:
            last = visible.get(card["source"])
            if doc["version"] != (2 if last else 1):
                raise RuntimeError("Unexpected source revision")
            if last:
                previous.append(last["id"])
            visible[card["source"]] = hit

    current = next(iter(visible.values()))["id"]
    for old in previous:
        if kb.evidence(READER, old)["is_current"]:
            raise RuntimeError("Expected a readable retired revision")
    for unavailable in previous + hidden:
        try:
            review_evidence(
                kb, READER, ReviewRequest(evidence_ids=[current, unavailable], field=FIELD)
            )
        except (KeyError, PermissionError):
            continue
        raise RuntimeError("Review accepted a mixed selection with an unavailable reference")
    return visible, {
        "current_public": len(visible),
        "retired_readable": len(previous),
        "retired_review_rejections": len(previous),
        "foreign_review_rejections": len(hidden),
    }


def _scopes(kb):
    docs = kb.documents(READER, PUBLIC)
    return {
        tags: ReadingScope(
            READER.tenant,
            READER.collections,
            subject=READER.subject,
            revisions=tuple(d["id"] for d in docs if set(tags).issubset(d["tags"])),
        )
        for tags in TAGS
    }


def _calls(kb, ticket, scopes):
    code, tags = ticket["code"], ticket["tags"]
    who = scopes[tags] if tags else READER
    bare = LookupRequest(code=code, collection=PUBLIC, limit=LIMIT)
    q = LookupRequest(code=code, collection=PUBLIC, required_tags=list(tags) or None, limit=LIMIT)
    calls = {
        "lexical": lambda: kb.search(who, code, collection=PUBLIC, mode="lexical", limit=LIMIT),
        "hybrid": lambda: kb.search(who, code, collection=PUBLIC, mode="hybrid", limit=LIMIT),
        "lookup": lambda: lookup(kb, READER, q),
    }
    if tags:
        calls["lookup_without_tags"] = lambda: lookup(kb, READER, bare)
    return calls


def _citation(row, hits):
    hit = hits[row["evidence_id"]]
    a, b = row["quote_start"], row["quote_end"]
    location = ("document_id", "collection", "version", "title", "modality", "page", "start", "end")
    return (
        all(row[k] == hit[k] for k in location)
        and type(a) is int
        and type(b) is int
        and 0 <= a < b <= len(hit["text"])
        and row["quote"] == hit["text"][a:b]
    )


def _ids(result, allowed, hits, code):
    literal = isinstance(result, dict)
    rows = result["hits"] if literal else result
    ids = [row["evidence_id" if literal else "id"] for row in rows]
    if len(ids) > LIMIT or len(set(ids)) != len(ids) or not set(ids) <= allowed:
        raise RuntimeError("Out-of-scope, duplicate or excessive hits")
    if literal and (
        result["truncated"]
        or not all(_citation(row, hits) and code in row["quote"].lower() for row in rows)
    ):
        raise RuntimeError("Truncation or invalid lookup quote")
    if not literal and any(hits[row["id"]]["document_id"] != row["document_id"] for row in rows):
        raise RuntimeError("Invalid revision in search result")
    return ids


def _score(ids, relevant):
    found = set(ids)
    return {
        "positives": int(bool(relevant)),
        "top1_hits": int(bool(ids) and ids[0] in relevant),
        "covered_all": int(bool(relevant) and relevant <= found),
        "exact_set": int(bool(relevant) and relevant == found),
        "negatives": int(not relevant),
        "negative_empty": int(not relevant and not ids),
        "returned": len(ids),
        "irrelevant": len(found - relevant),
    }


def _correct(result, values, hits):
    cited = result["citations"]
    present = {k: v for k, v in values.items() if v is not None}
    missing = {k for k, v in values.items() if v is None}
    return (
        set(result["missing_ids"]) == missing
        and len(result["missing_ids"]) == len(missing)
        and len(cited) == len(present)
        and {r["evidence_id"]: r["value"] for r in cited} == present
        and all(_citation(r, hits) and r["quote"] == f"{FIELD}: {r['value']}" for r in cited)
    )


def _checks(kb, ticket, docs, hits, selected, counts):
    review = ticket["review"]
    if review is None:
        return int(not selected)
    status = review["status"]
    values = {docs[key]["id"]: val for key, val in review["values"].items()}

    def check(ids):
        req = ReviewRequest(
            evidence_ids=ids,
            collection=PUBLIC,
            required_tags=list(ticket["tags"]),
            code=ticket["code"],
            field=FIELD,
            expected=review["expected"],
        )
        result = review_evidence(kb, READER, req)
        same = result["status"] == status
        bindings = all(
            row["code"].lower() == ticket["code"]
            and row["code"] == hits[row["evidence_id"]]["text"][row["code_start"] : row["code_end"]]
            and 0 <= row["code_start"] < row["code_end"] <= row["quote_start"]
            for row in result["citations"]
        )
        return same, same and bindings and _correct(result, values, hits)

    same, exact = check(list(values))
    counts[status].update(tickets=1, status_correct=int(same), fully_correct=int(exact))
    return int(bool(selected) and set(selected) == set(values) and check(selected)[1])


def _latency(ns):
    return {
        "calls": len(ns),
        "p50_ms": round(median(ns) / 1e6, 4),
        "p95_ms": round(sorted(ns)[math.ceil(len(ns) * 0.95) - 1] / 1e6, 4),
    }


def _run_task(kb, tickets, docs, tagged):
    hits = {h["id"]: h for h in docs.values()}
    scopes = _scopes(kb) if tagged else {}
    tasks = [(t, _calls(kb, t, scopes)) for t in tickets]
    methods = list(tasks[0][1])
    totals = {name: Counter() for name in methods}
    times = {name: [] for name in methods}
    warm = {}
    for repeat in range(PASSES + 1):
        for i, (ticket, calls) in enumerate(tasks):
            shift = (i + repeat) % len(methods)
            for name in methods[shift:] + methods[:shift]:
                start = time.perf_counter_ns()
                result = calls[name]()
                ns = time.perf_counter_ns() - start
                if repeat:
                    times[name].append(ns)
                tags = () if name == "lookup_without_tags" else ticket["tags"]
                allowed = {k for k, h in hits.items() if set(tags) <= set(h["tags"])}
                ids = _ids(result, allowed, hits, ticket["code"])
                if repeat == 0:
                    warm[i, name] = ids
                    relevant = {docs[key]["id"] for key in ticket["sources"]}
                    totals[name].update(_score(ids, relevant))
                elif ids != warm[i, name]:
                    raise RuntimeError("Retrieval order changed between passes")

    report = {
        "queries": len(tickets),
        "retrieval": {name: {**totals[name], "latency": _latency(times[name])} for name in methods},
    }
    if tagged:
        counts = {
            status: Counter()
            for status in ("matched", "mismatch", "consistent", "insufficient", "conflict")
        }
        report["lookup_and_review_correct"] = sum(
            _checks(kb, t, docs, hits, warm[i, "lookup"], counts) for i, (t, _) in enumerate(tasks)
        )
        report["field_review_on_reference_sets"] = counts
    return report


def evaluate():
    manifest = _manifest()
    if _digest(manifest) != DIGEST:
        raise ValueError("Support fixture checksum mismatch")
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_ANN="exact",
    )
    with patch.dict(os.environ, config, clear=True), tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        with closing(KnowledgeBase(root / "kb")) as kb:
            docs, checks = _publish(kb, root, manifest)
            report = {
                "protocol": SCHEMA,
                "synthetic": True,
                "seed": SEED,
                "manifest_sha256": DIGEST,
                "omnimind": __version__,
                "python": platform.python_version(),
                "sqlite": sqlite3.sqlite_version,
                "platform": platform.system(),
                "encoder": kb.encoder.name,
                "limit": LIMIT,
                "warmup_passes": 1,
                "timed_passes": PASSES,
                "revision_and_scope": checks,
            }
            for tagged, key in ((False, "code_only"), (True, "code_with_tags")):
                tasks = [t for t in manifest["tickets"] if bool(t["tags"]) == tagged]
                report[key] = _run_task(kb, tasks, docs, tagged)
            return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = json.dumps(evaluate(), ensure_ascii=False, allow_nan=False, indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data + "\n", encoding="utf8", newline="\n")
    else:
        print(data)


if __name__ == "__main__":
    main()
