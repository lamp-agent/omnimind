"""Offline native MOSAIC link comparison for the frozen 895-question split."""

from __future__ import annotations

import argparse
import json
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from omnimind.core import KnowledgeBase

from . import mosaic, mosaic_media
from . import mosaic_links as pilot


def prepare_labels(item: dict) -> tuple[dict, bool]:
    """Resolve only absent attachment tiers. Preserve all visible messages and source paths."""
    required = {
        entry["fact_key"] for entry in item["evidence_plan"] if entry.get("required_for_answer")
    }
    complete = True
    sessions = []
    for session in item["haystack_sessions"]:
        messages = []
        for message in session["messages"]:
            media = message.get("multimodal_content")
            if media and "_tier" not in media:
                complete = False
                marked = bool(message.get("has_answer"))
                if marked != (media["fact_key"] in required):
                    raise ValueError("Inconsistent evidence plan for an unmarked attachment")
                fields = {**media, "_tier": "required" if marked else "unassigned"}
                message = {**message, "multimodal_content": fields}
            messages.append(message)
        sessions.append({**session, "messages": messages})
    return {**item, "haystack_sessions": sessions}, complete


def _persona(path: Path):
    results = []
    for item in mosaic._items(path).values():
        prepared, complete = prepare_labels(item)
        # The pilot index uses only visible content, role, timestamp and actual attachments.
        # Labels are scored after both retrieval paths have completed on the same index.
        with TemporaryDirectory(prefix="mosaic-links-") as tmp:
            record = pilot.run_question(KnowledgeBase(Path(tmp)), path.parent.parent, prepared)
        results.append((complete, record))
    return results


def _summarize(rows):
    report = pilot.summarize(rows)
    required = sum(report["counts"].get("required_" + kind, 0) for kind in pilot.KINDS)
    for mode in pilot.MODES:
        output = report["answerable"][mode]
        for stage in ("search", "unbound", "bound"):
            result = output[stage]
            result["attachment_recall"] = result["required_found"] / required
        for key in ("any_required", "all_required", "all_gold_sessions", "required_found"):
            changes = [
                int(values[mode]["bound"][key]) - int(values[mode]["unbound"][key])
                for answerable, _, values in rows
                if answerable
            ]
            output["changes"][key + "_improved_questions"] = sum(x > 0 for x in changes)
            output["changes"][key + "_regressed_questions"] = sum(x < 0 for x in changes)
    return report


def report(records):
    """Return only aggregate metrics. Counts for the two disjoint subsets reconcile to the total."""
    groups = {
        "all_895": ([r for _, r in records], 760, 135, 10451, 1539),
        "explicit_tiers_only": ([r for complete, r in records if complete], 748, 133, 10262, 1513),
        "missing_tier_subset": ([r for complete, r in records if not complete], 12, 2, 189, 26),
    }
    result = {
        "benchmark": "MOSAIC native attachment reachability (unofficial)",
        "data_revision": mosaic.REVISION,
        "content_sha256": mosaic_media.SCOPES["all"].content,
        "split_inventory_sha256": mosaic.UNSEEN_INVENTORY,
        "questions": len(records),
        "seed_limit": pilot.K,
        "extra_limit": pilot.K,
        "related_limit_per_seed": pilot.K,
        "encoder": "local-v2",
        "newlines": "CRLF",
        "reader_evaluated": False,
    }
    for group, (rows, yes, no, media, required) in groups.items():
        if len(rows) != yes + no or sum(bool(answerable) for answerable, _, _ in rows) != yes:
            raise ValueError("Unexpected question inventory or missing tiers")
        summary = _summarize(rows)
        counts = summary["counts"]
        if (
            counts["attachments"] != media
            or counts["reopened_windows"] != counts["windows"]
            or sum(counts.get("required_" + k, 0) for k in pilot.KINDS) != required
        ):
            raise ValueError("Unexpected attachment counts or missing source locations")
        result[group] = summary
    return result


def evaluate(root: Path, workers=1):
    if not 1 <= workers <= 4:
        raise ValueError("Expected 1 to 4 workers")
    fixed = {"ENCODER": "local", "ANN": "exact", "AUDIO_MODE": "off"}
    if any(os.getenv("OMNIMIND_" + k, v) != v for k, v in fixed.items()) or any(
        os.getenv("OMNIMIND_" + k, "").strip()
        for k in ("VLM_URL", "ASR_MODEL", "RERANK_MODEL", "OCR")
    ):
        raise ValueError("Use default local-v2, exact search and no enrichment")
    mosaic_media.verify(root, scope="all")
    paths = mosaic._unseen(
        sorted((root / "dataset/stage2_human_filtered").glob("stage2_with_media_*.json"))
    )
    if workers == 1:
        batches = list(map(_persona, paths))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            batches = list(pool.map(_persona, paths))
    return report([record for batch in batches for record in batch])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 5), default=1)
    args = parser.parse_args()
    print(json.dumps(evaluate(**vars(args)), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
