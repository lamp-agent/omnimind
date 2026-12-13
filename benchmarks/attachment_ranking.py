"""Offline comparison of MOSAIC attachment ranking policies. Prints only aggregates."""

from __future__ import annotations

import argparse
import json
import os
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np

from omnimind.core import KnowledgeBase
from omnimind.storage import FIELDS, JOIN, hit_view, scope

from . import mosaic, mosaic_links_full, mosaic_media
from . import mosaic_links as links
from .mosaic import WHO

K = 5
DRAWS = 10_000
SEED = 20261213
# Diagnostic orderings. These are the only interpolated ORDER BY expressions.
ORDERS = {
    "nearest": "r.distance,r.anchor_pos,r.anchor_start,r.anchor_end",
    "reverse": "r.anchor_pos DESC,r.anchor_start DESC,r.anchor_end DESC",
    "content": "d.digest",
}
MODES = ("evidence", "evidence_distinct", "document", "document_distinct", "source", *ORDERS)
MEASURES = ("required_found", "all_required", "all_gold_sessions", "all_covered")


def _page(kb, seed, order):
    """Vary order only, retaining the same authorized document and five-file page size."""
    filt, params = scope(WHO, seed["collection"])
    priority = "abs(t.pos-?), " if order == "nearest" else ""
    offset = [seed["pos"]] if priority else []
    with kb.connection() as db:
        rows = db.execute(
            f"""
            WITH eligible AS (
                SELECT t.id AS anchor_id,t.pos AS anchor_pos,t.page AS anchor_page,
                       b.start AS anchor_start,b.end AS anchor_end,
                       abs(t.pos-?) AS distance,t.seq AS anchor_seq,c.seq,
                       row_number() OVER (
                           PARTITION BY c.doc ORDER BY {priority}
                           t.pos,b.start,b.end,c.pos,t.seq,c.seq
                       ) AS n
                FROM chunks t JOIN media_bindings b ON t.seq=b.text_seq
                JOIN chunks c ON c.seq=b.media_seq JOIN documents d ON c.doc=d.id
                WHERE t.doc=? AND {filt}
            )
            SELECT {FIELDS},r.anchor_id,r.anchor_start,r.anchor_end,r.anchor_pos,r.anchor_page,
                   a.text AS anchor_body
            FROM {JOIN} JOIN eligible r ON r.seq=c.seq JOIN chunks a ON a.seq=r.anchor_seq
            WHERE r.n=1
            ORDER BY {ORDERS[order]},d.digest,c.doc LIMIT ?
            """,
            [seed["pos"], *offset, seed["document_id"], *params, K],
        )
        results = []
        for row in rows:
            start, end = row["anchor_start"], row["anchor_end"]
            binding = {
                "text_id": row["anchor_id"],
                "media_id": row["id"],
                "start": start,
                "end": end,
            }
            results.append(
                hit_view(
                    row,
                    links=["attachment"],
                    binding=binding,
                    anchor_text=row["anchor_body"][start:end],
                    anchor_pos=row["anchor_pos"],
                    anchor_page=row["anchor_page"],
                )
            )
    return results


def _merge(seeds, pages, *, distinct=False, backfill=True):
    """Round-robin in seed order, optionally prioritizing unseen documents."""
    if len(pages) != len(seeds) or any(len(p) > K for p in pages):
        raise ValueError("Unexpected page budget")
    ids = {s["id"] for s in seeds}
    docs = {s["document_id"] for s in seeds}
    extra = []
    for new_only in [True, False] if distinct and backfill else [distinct]:
        for layer in zip_longest(*pages):
            for hit in layer:
                if hit is None or hit["id"] in ids:
                    continue
                if new_only and hit["document_id"] in docs:
                    continue
                extra.append(hit)
                ids.add(hit["id"])
                docs.add(hit["document_id"])
                if len(extra) == K:
                    return extra
    return extra


def predict(kb, query):
    """No session IDs, message positions, attachment paths or gold labels as inputs."""
    result = kb.search_with_attachments(WHO, query, limit=K, attachment_limit=K)
    seeds = result["hits"]
    predictions = {"source": (seeds, result["attachments"])}
    for mode in links.MODES:
        hits = kb.search(WHO, query, limit=K, group_by=mode)
        if mode == "document" and [h["id"] for h in hits] != [h["id"] for h in seeds]:
            raise ValueError("Document seed mismatch")
        if any(h["modality"] in links.KINDS for h in hits):
            raise ValueError("Expected text-only seeds on this frozen split")
        pages = [kb.related(WHO, hit["id"], limit=K) for hit in hits]
        predictions[mode] = (hits, _merge(hits, pages))
        predictions[mode + "_distinct"] = (hits, _merge(hits, pages, distinct=True))
    for mode in ORDERS:
        pages = [_page(kb, seed, mode) for seed in seeds]
        predictions[mode] = (seeds, _merge(seeds, pages, distinct=True, backfill=False))
    for hits, extra in predictions.values():
        if len(hits) > K or len(extra) > K:
            raise ValueError("Evidence budget exceeded")
        if len({h["id"] for h in hits + extra}) != len(hits) + len(extra):
            raise ValueError("Duplicate evidence")
    return predictions


def _verify(kb, predictions):
    """Reopen unique returned anchor/medium pairs across all four document-wide orders."""
    checked = set()
    for mode in ("source", *ORDERS):
        seeds, extra = predictions[mode]
        docs = {h["document_id"] for h in seeds}
        if len(docs | {h["document_id"] for h in extra}) != len(seeds) + len(extra):
            raise ValueError("Duplicate document")
        for hit in extra:
            score = hit["scores"]
            link = score["binding"]
            pair = link["text_id"], link["media_id"]
            if link["media_id"] != hit["id"]:
                raise ValueError("Inconsistent media binding")
            if pair in checked:
                continue
            text = kb.evidence(WHO, pair[0])
            medium = kb.evidence(WHO, pair[1])
            if (
                text["document_id"] not in docs
                or text["collection"] != medium["collection"]
                or medium["document_id"] != hit["document_id"]
                or text["text"][link["start"] : link["end"]] != score["anchor_text"]
                or not score["anchor_text"].strip()
                or text["pos"] != score["anchor_pos"]
                or text["page"] != score["anchor_page"]
                or not kb.content(WHO, medium["document_id"]).is_file()
            ):
                raise ValueError("Anchor or original attachment could not be verified")
            checked.add(pair)
    return len(checked)


def _question(kb, dataset, item):
    refs, anchors, stats = links._index(kb, dataset, item["haystack_sessions"])
    links._bind(kb, anchors)
    predictions = predict(kb, item["question"])
    stats["checked_anchor_pairs"] = _verify(kb, predictions)
    # Resolve and read labels only after all rankings have been finalized.
    prepared, explicit = mosaic_links_full.prepare_labels(item)
    gold, required = links._labels(prepared)
    stats.update("required_" + kind for kind in required.values())
    scores = {}
    for mode, (hits, extra) in predictions.items():
        value = links._measure(hits + extra, refs, gold, required)
        value["all_covered"] = value["all_required"] and value["all_gold_sessions"]
        scores[mode] = value
    return explicit, bool(gold), stats, scores


def _persona(path):
    rows = []
    for item in mosaic._items(path).values():
        with TemporaryDirectory(prefix="attachment-rank-") as tmp:
            kb = KnowledgeBase(Path(tmp))
            try:
                rows.append(_question(kb, path.parent.parent, item))
            finally:
                kb.close()
    return rows


def _required(counts):
    return sum(counts.get("required_" + kind, 0) for kind in links.KINDS)


def _summary(rows):
    counts = Counter()
    for _, _, stats, _ in rows:
        counts.update(stats)
    result = {"counts": dict(sorted(counts.items()))}
    for key, positive in [("answerable", True), ("unanswerable", False)]:
        group = [scores for _, answerable, _, scores in rows if positive == answerable]
        values = {"questions": len(group)}
        for mode in MODES:
            ranked = [row[mode] for row in group]
            totals = {
                k: sum(row[k] for row in ranked)
                for k in ranked[0]
                if k != "required_recall"
                and (positive or k in ("chunks", "media_windows", "attachments", "any_attachment"))
            }
            if positive:
                visible = totals["attachments"]
                totals["attachment_recall"] = totals["required_found"] / _required(counts)
                totals["required_share"] = totals["required_found"] / visible if visible else None
            values[mode] = totals
        result[key] = values
    return result


def _paired(batches, *, draws=DRAWS):
    """Resample entire personas in pairs. Compute ratios of pooled counts on each draw."""
    n = len(batches)
    sample = np.random.default_rng(SEED).integers(0, n, size=(draws, n))
    frequency = np.bincount(
        (sample + np.arange(draws)[:, None] * n).ravel(), minlength=n * draws
    ).reshape(draws, n)
    positives = [[row for row in rows if row[1]] for rows in batches]
    sizes = np.array([[sum(_required(r[2]) for r in rows)] + [len(rows)] * 3 for rows in positives])
    denom = frequency @ sizes
    if np.any(denom == 0):
        raise ValueError("Bootstrap draw with no answerable questions")
    comparisons = {}
    for mode in MODES:
        if mode == "source":
            continue
        deltas = [
            np.array(
                [
                    [int(scores["source"][key]) - int(scores[mode][key]) for key in MEASURES]
                    for _, _, _, scores in rows
                ],
                dtype=np.int64,
            ).reshape(-1, len(MEASURES))
            for rows in positives
        ]
        paired = np.concatenate(deltas)
        diff = np.array([d.sum(axis=0) for d in deltas])
        point = 100 * diff.sum(axis=0) / sizes.sum(axis=0)
        interval = np.percentile(100 * (frequency @ diff) / denom, [2.5, 97.5], axis=0)
        comparisons[mode] = {
            key: {
                "improved_questions": int((paired[:, i] > 0).sum()),
                "regressed_questions": int((paired[:, i] < 0).sum()),
                "delta_pp": round(float(point[i]), 4),
                "ci95_pp": [round(float(v), 4) for v in interval[:, i]],
            }
            for i, key in enumerate(MEASURES)
        }
    return comparisons


def report(batches):
    rows = [r for batch in batches for r in batch]
    if len(batches) != 68 or any(not batch for batch in batches):
        raise ValueError("Unexpected persona inventory")
    result = {
        "benchmark": "MOSAIC native attachment ranking (unofficial)",
        "data_revision": mosaic.REVISION,
        "content_sha256": mosaic_media.SCOPES["all"].content,
        "split_inventory_sha256": mosaic.UNSEEN_INVENTORY,
        "questions": len(rows),
        "personas": len(batches),
        "seed_limit": K,
        "extra_limit": K,
        "page_limit_per_seed": K,
        "media_in_seeds": 0,
        "encoder": "local-v2",
        "newlines": "CRLF",
        "reader_evaluated": False,
    }
    for key, explicit, yes, no, files, required in (
        ("all_895", None, 760, 135, 10451, 1539),
        ("explicit_tiers_only", True, 748, 133, 10262, 1513),
        ("missing_tier_subset", False, 12, 2, 189, 26),
    ):
        selected = [r for r in rows if explicit is None or r[0] == explicit]
        if len(selected) != yes + no or sum(r[1] for r in selected) != yes:
            raise ValueError("Unexpected question inventory")
        summary = _summary(selected)
        counts = summary["counts"]
        if counts["attachments"] != files or _required(counts) != required:
            raise ValueError("Unexpected attachment inventory")
        result[key] = summary
    result["bootstrap"] = {
        "unit": "persona",
        "draws": DRAWS,
        "seed": SEED,
        "source_minus_control": _paired(batches),
    }
    return result


def _reverse_index(kb, dataset, sessions):
    """Preserve visible transcript order. Import the media files in reverse sequence."""
    refs, bindings, pending = {}, {}, []
    path = kb.root / "session.txt"

    def ingest(file, sid, index=None):
        doc = kb.ingest(WHO, file, "memory", title="Conversation", source=f"item-{len(refs)}")
        refs[doc["id"]] = sid, index
        return [
            hit
            for offset in range(0, doc["segments"], 100)
            for hit in kb.segments(WHO, doc["id"], offset=offset, limit=100)
        ]

    for session in sessions:
        sid = session["session_id"]
        body, spans = links.transcript(session)
        path.write_bytes(body.encode("utf-8"))
        chunks = ingest(path, sid)
        for i, span in spans.items():
            media = session["messages"][i]["multimodal_content"]
            pending.append((sid, i, media, links.intersections(body, span, chunks)))
    for sid, i, media, intervals in reversed(pending):
        for window in ingest(mosaic.media_file(dataset, media), sid, i):
            for text_id, bounds in intervals.items():
                bindings[text_id, window["id"]] = bounds
    return refs, bindings


def _pilot_order(dataset, item, reverse):
    with TemporaryDirectory(prefix="attachment-order-") as tmp:
        kb = KnowledgeBase(Path(tmp))
        try:
            index = _reverse_index if reverse else links._index
            refs, anchors, *_ = index(kb, dataset, item["haystack_sessions"])
            links._bind(kb, anchors)
            predictions = predict(kb, item["question"])
            _verify(kb, predictions)
        finally:
            kb.close()
    return {
        mode: [
            (
                refs[h["document_id"]],
                h["pos"],
                h["scores"].get("anchor_pos"),
                h["scores"].get("binding", {}).get("start"),
            )
            for h in seeds + extra
        ]
        for mode, (seeds, extra) in predictions.items()
    }


def check_pilot(root):
    mosaic_media.verify(root, scope="pilot")
    totals, unchanged, found = Counter(), Counter(), Counter()
    dataset = root / "dataset"
    for item, _ in mosaic.questions(dataset, "native"):
        normal = _pilot_order(dataset, item, False)
        reverse = _pilot_order(dataset, item, True)
        gold, required = links._labels(item)
        totals.update(questions=1, answerable=bool(gold), required=len(required))
        for mode in MODES:
            unchanged[mode] += normal[mode] == reverse[mode]
            found[mode] += len(required.keys() & {ref for ref, *_ in normal[mode]})
    return {**totals, "required_found": dict(found), "unchanged": dict(unchanged)}


def evaluate(root: Path, workers=1, pilot_order_check=False):
    if not 1 <= workers <= 4:
        raise ValueError("Expected 1 to 4 workers")
    fixed = {"ENCODER": "local", "ANN": "exact", "AUDIO_MODE": "off"}
    if any(os.getenv("OMNIMIND_" + k, v) != v for k, v in fixed.items()) or any(
        os.getenv("OMNIMIND_" + k, "").strip()
        for k in ("VLM_URL", "ASR_MODEL", "RERANK_MODEL", "OCR")
    ):
        raise ValueError("Use default local-v2, exact search and no enrichment")
    if pilot_order_check:
        return check_pilot(root)
    mosaic_media.verify(root, scope="all")
    paths = mosaic._unseen(
        sorted((root / "dataset/stage2_human_filtered").glob("stage2_with_media_*.json"))
    )
    if workers == 1:
        return report(list(map(_persona, paths)))
    with ProcessPoolExecutor(max_workers=workers) as pool:
        return report(list(pool.map(_persona, paths)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    parser.add_argument("--pilot-order-check", action="store_true")
    args = parser.parse_args()
    print(json.dumps(evaluate(**vars(args)), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
