"""Offline native-media reachability on the two previously examined MOSAIC personas."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter, defaultdict
from itertools import zip_longest
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory
from time import perf_counter

from omnimind.core import KnowledgeBase

from . import mosaic, mosaic_media
from .mosaic import WHO

MODES = ("evidence", "document")
KINDS = ("image", "audio", "video")
K = 5


def transcript(session):
    """Serialize once, recording the content interval at its occurrence, never by string search."""
    text = session["timestamp"].replace("\n", "\r\n")
    spans = {}
    for index, message in enumerate(session["messages"]):
        text += "\r\n" + message["role"] + ": "
        start = len(text)
        content = mosaic._CONTROLS.sub(" ", message["content"])
        text += content.replace("\n", "\r\n")
        if message.get("multimodal_content"):
            if not content.strip():
                raise ValueError("Attachment without a visible message")
            spans[index] = start, len(text)
    return text, spans


def intersections(body, span, chunks):
    """Return every nonblank chunk-local intersection, including overlapped chunks."""
    left, right = span
    covered = set()
    ranges = {}
    for chunk in chunks:
        base, stop = chunk["meta"]["char_start"], chunk["meta"]["char_end"]
        if body[base:stop] != chunk["text"]:
            raise ValueError("Transcript offset mismatch")
        begin, end = max(left, base), min(right, stop)
        if begin < end and body[begin:end].strip():
            ranges[chunk["id"]] = begin - base, end - base
            covered.update(range(begin, end))
    if not ranges or any(i not in covered and not body[i].isspace() for i in range(left, right)):
        raise ValueError("Incomplete attachment anchor")
    return ranges


def _index(kb, dataset, sessions):
    """Inputs exclude questions, plans and gold labels. Filenames stay out of search fields."""
    refs, anchors, stats = {}, {}, Counter()
    path = kb.root / "session.txt"

    def ingest(file, sid, message=None):
        doc = kb.ingest(WHO, file, "memory", title="Conversation", source=f"item-{len(refs)}")
        refs[doc["id"]] = sid, message
        return [
            hit
            for i in range(0, doc["segments"], 100)
            for hit in kb.segments(WHO, doc["id"], offset=i, limit=100)
        ]

    for session in sessions:
        sid = session["session_id"]
        body, spans = transcript(session)
        path.write_bytes(body.encode("utf-8"))
        chunks = ingest(path, sid)
        stats["sessions"] += 1
        for j, span in spans.items():
            media = session["messages"][j]["multimodal_content"]
            windows = ingest(mosaic.media_file(dataset, media), sid, j)
            ranges = intersections(body, span, chunks)
            stats["attachments"] += 1
            stats["multiple_chunks"] += len(ranges) > 1
            stats["windows"] += len(windows)
            stats["multiple_windows"] += len(windows) > 1
            for window in windows:
                if window["modality"] != media["modality"]:
                    raise ValueError("Unexpected attachment modality")
                for text_id, interval in ranges.items():
                    anchors[text_id, window["id"]] = interval
    stats["edges"] = len(anchors)
    return refs, anchors, stats


def _bind(kb, anchors):
    for (text, medium), (start, end) in anchors.items():
        kb.bind_media(WHO, text, medium, start=start, end=end)


def _verify(kb, anchors):
    """Reopen the exact evidence, check bounds and verify direct priority in both directions."""
    edges = defaultdict(set)
    for text, medium in anchors:
        edges[text].add(medium)
        edges[medium].add(text)
    windows = set()
    for seed, targets in edges.items():
        hits = kb.related(WHO, seed, limit=len(targets))
        if {h["id"] for h in hits} != targets:
            raise ValueError("Direct neighbors missing")
        for hit in hits:
            witness = hit["scores"]["binding"]
            pair = witness["text_id"], witness["media_id"]
            if (witness["start"], witness["end"]) != anchors[pair]:
                raise ValueError("Inconsistent binding")
            if seed != pair[0]:
                continue
            text = kb.evidence(WHO, seed)["text"]
            if not text[witness["start"] : witness["end"]].strip():
                raise ValueError("Unresolvable source quote")
            if pair[1] in windows:
                continue
            windows.add(pair[1])
            media = kb.evidence(WHO, pair[1])
            if (
                media["document_id"] != hit["document_id"]
                or not kb.content(WHO, media["document_id"]).is_file()
            ):
                raise ValueError("Missing original source")
            if media["modality"] != "image" and not 0 <= media["start"] < media["end"]:
                raise ValueError("Invalid media times")
    return len(windows)


def expand(kb, seeds, k=K):
    """One related call per seed. Round-robin unique additions, no label-aware filtering."""
    pages = [kb.related(WHO, s["id"], limit=k) for s in seeds]
    seen = {s["id"] for s in seeds}
    result = list(seeds)
    for layer in zip_longest(*pages):
        for hit in layer:
            if hit is None or hit["id"] in seen:
                continue
            result.append(hit)
            seen.add(hit["id"])
            if len(result) == len(seeds) + k:
                return result
    return result


def _labels(item):
    """Scoring only. Require corroboration of the release's attachment-level labels."""
    gold = set(item["answer_session_ids"])
    required_facts = {e["fact_key"] for e in item["evidence_plan"] if e.get("required_for_answer")}
    required = {}
    for s in item["haystack_sessions"]:
        for j, m in enumerate(s["messages"]):
            a = m.get("multimodal_content")
            if not a:
                continue
            marked = a["_tier"] == "required"
            if marked != bool(m.get("has_answer")) or marked != (a["fact_key"] in required_facts):
                raise ValueError("Conflicting message and attachment labels")
            if marked:
                if s["session_id"] not in gold:
                    raise ValueError("Required attachment outside a gold session")
                required[s["session_id"], j] = a["modality"]
    if bool(gold) != bool(required) or bool(gold) != (item["answerability"] == "answerable"):
        raise ValueError("Unexpected pilot labels")
    return gold, required


def _measure(hits, refs, gold, required):
    sessions = {refs[h["document_id"]][0] for h in hits}
    media = [h for h in hits if h["modality"] in KINDS]
    seen = {refs[h["document_id"]] for h in media}
    found = required.keys() & seen
    return {
        "chunks": len(hits),
        "media_windows": len(media),
        "direct_media_windows": sum("binding" in h["scores"] for h in media),
        "attachments": len(seen),
        "any_attachment": bool(seen),
        "attachments_in_gold_sessions": sum(s in gold for s, _ in seen),
        "required_found": len(found),
        "any_required": bool(found),
        "all_required": bool(required) and len(found) == len(required),
        "all_gold_sessions": bool(gold) and gold <= sessions,
        "required_recall": len(found) / len(required) if required else None,
        **{"required_" + k: sum(required[x] == k for x in found) for k in KINDS},
    }


def run_question(kb, dataset, item):
    stats = Counter()
    t = perf_counter()
    refs, anchors, counts = _index(kb, dataset, item["haystack_sessions"])
    stats.update(counts)
    stats["ingest_s"] = perf_counter() - t
    t = perf_counter()
    seeds = {mode: kb.search(WHO, item["question"], limit=K, group_by=mode) for mode in MODES}
    stats["search_s"] = perf_counter() - t
    t = perf_counter()
    before = {mode: expand(kb, hits) for mode, hits in seeds.items()}
    stats["unbound_s"] = perf_counter() - t
    t = perf_counter()
    _bind(kb, anchors)
    stats["bind_s"] = perf_counter() - t
    t = perf_counter()
    after = {mode: expand(kb, hits) for mode, hits in seeds.items()}
    stats["bound_s"] = perf_counter() - t
    t = perf_counter()
    stats["reopened_windows"] = _verify(kb, anchors)
    stats["verify_s"] = perf_counter() - t
    if stats["reopened_windows"] != stats["windows"]:
        raise ValueError("Unverified media window")
    gold, required = _labels(item)
    stats.update("required_" + kind for kind in required.values())
    rows = {}
    for mode in MODES:
        current = kb.search(WHO, item["question"], limit=K, group_by=mode)
        if [h["id"] for h in current] != [h["id"] for h in seeds[mode]]:
            raise ValueError("Binding changed the original seed ranking")
        row = {
            name: _measure(values[mode], refs, gold, required)
            for name, values in (("search", seeds), ("unbound", before), ("bound", after))
        }
        old = {refs[h["document_id"]] for h in before[mode]}
        new = {refs[h["document_id"]] for h in after[mode]}
        row["changes"] = {
            "added_required": len((new - old) & required.keys()),
            "lost_required": len((old - new) & required.keys()),
            "lost_gold_sessions": len(({s for s, _ in old} - {s for s, _ in new}) & gold),
            "displaced_chunks": len(
                {h["id"] for h in before[mode]} - {h["id"] for h in after[mode]}
            ),
        }
        rows[mode] = row
    return bool(gold), stats, rows


def summarize(results):
    totals = Counter()
    for _, stats, _ in results:
        totals.update(stats)
    times = {key: round(totals.pop(key), 4) for key in list(totals) if key.endswith("_s")}
    report = {"counts": dict(totals), "seconds": times}
    for label, flag in [("answerable", True), ("unanswerable", False)]:
        rows = [r for answerable, _, r in results if answerable == flag]
        if not rows:
            continue
        part = {"questions": len(rows)}
        for mode in MODES:
            part[mode] = {}
            for name in ("search", "unbound", "bound", "changes"):
                values = [r[mode][name] for r in rows]
                scores = {
                    key: sum(v[key] for v in values)
                    for key in values[0]
                    if key != "required_recall"
                }
                if name != "changes":
                    if flag:
                        scores["mean_required_recall"] = mean(v["required_recall"] for v in values)
                        n = scores["attachments"]
                        scores["gold_session_share"] = (
                            scores["attachments_in_gold_sessions"] / n if n else None
                        )
                        scores["required_share"] = scores["required_found"] / n if n else None
                    else:
                        scores = {
                            k: v
                            for k, v in scores.items()
                            if k
                            in (
                                "chunks",
                                "media_windows",
                                "direct_media_windows",
                                "attachments",
                                "any_attachment",
                            )
                        }
                part[mode][name] = scores
        report[label] = part
    return report


def evaluate(root: Path):
    fixed = {"ENCODER": "local", "ANN": "exact", "AUDIO_MODE": "off"}
    if any(os.getenv("OMNIMIND_" + k, v) != v for k, v in fixed.items()) or any(
        os.getenv("OMNIMIND_" + k, "").strip()
        for k in ("VLM_URL", "ASR_MODEL", "RERANK_MODEL", "OCR")
    ):
        raise ValueError("Use default local-v2, exact search and no enrichment")
    verified = mosaic_media.verify(root, scope="pilot")
    results = []
    for item, _ in mosaic.questions(root / "dataset", "native"):
        with TemporaryDirectory(prefix="mosaic-links-") as tmp:
            results.append(run_question(KnowledgeBase(Path(tmp)), root / "dataset", item))
    report = summarize(results)
    if (
        len(results) != verified["questions"]
        or report["counts"]["attachments"] != verified["media"]
    ):
        raise ValueError("Unexpected pilot inventory")
    return {
        "benchmark": "MOSAIC pilot native attachment reachability (unofficial)",
        "data_revision": verified["revision"],
        "content_sha256": verified["content_sha256"],
        "questions": len(results),
        "seed_limit": K,
        "extra_limit": K,
        "related_limit_per_seed": K,
        "encoder": "local-v2",
        "newlines": "CRLF",
        "reader_evaluated": False,
        **report,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    print(json.dumps(evaluate(parser.parse_args().root), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
