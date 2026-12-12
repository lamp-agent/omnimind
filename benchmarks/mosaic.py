"""Offline MOSAIC session-retrieval and extractive QA diagnostics. No official judge."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import unicodedata
from collections.abc import Iterator
from pathlib import Path
from statistics import mean
from tempfile import TemporaryDirectory

import numpy as np

from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.enrich import Enricher
from omnimind.media import modality_for
from omnimind.types import Principal

REVISION = "c4567178d7430d87484db1ab207f5c8aaa26199a"
# Our digest uses sorted IDs joined with LF, without a trailing LF.
CANONICAL_IDS = "df2b590185fc145276db0f83d4b82b28e531b4756355fc66fefab93d94e29a98"
PILOT_PERSONAS = {"0083bb89", "02a3a6f5"}
# SHA-256 over sorted filename, question ID and answerability triples from the pinned manifest.
UNSEEN_INVENTORY = "77dae50118b865eb9db837aaa9c18b86cbdb50700b2979d0b03fe70148b48842"
_CONTROLS = re.compile(r"[\x00-\x08\x0b\x0e-\x1f]")
REPRESENTATIONS = ("text", "caption", "omni", "native")
WHO = Principal("benchmark", frozenset({"memory"}), write=True)


def _items(path: Path) -> dict[str, dict]:
    items = json.loads(path.read_text(encoding="utf-8"))["items"]
    by_id = {q["question_id"]: q for q in items}
    if not items or len(items) != len(by_id) or not all(by_id):
        raise ValueError(f"Empty or duplicate question IDs in {path.name}")
    return by_id


def _unseen(paths: list[Path]) -> list[Path]:
    selected = [p for p in paths if p.stem.removeprefix("stage2_with_media_") not in PILOT_PERSONAS]
    inventory = sorted(
        f"{path.name}\t{qid}\t{q['answerability']}"
        for path in selected
        for qid, q in _items(path).items()
    )
    digest = hashlib.sha256("\n".join(inventory).encode()).hexdigest()
    if digest != UNSEEN_INVENTORY:
        raise ValueError("Expected all 895 frozen questions with the original personas and labels")
    return selected


def questions(
    dataset: Path, representation: str, *, unseen=False
) -> Iterator[tuple[dict, dict | None]]:
    """Always start with the filtered inventory. Textualized files can have extra items."""
    if representation not in REPRESENTATIONS:
        raise ValueError("Invalid representation")
    paths = sorted((dataset / "stage2_human_filtered").glob("stage2_with_media_*.json"))
    if not paths:
        raise FileNotFoundError("Expected dataset/stage2_human_filtered/stage2_with_media_*.json")
    if unseen:
        paths = _unseen(paths)
    seen = set()
    for path in paths:
        raw = _items(path)
        overlay = None
        if representation in {"caption", "omni"}:
            name = path.name.replace("stage2_with_media_", "stage_2_text_based_", 1)
            overlay = _items(dataset / f"textualized_{representation}" / name)
        for qid, item in raw.items():
            if qid in seen:
                raise ValueError(f"Duplicate question {qid}")
            seen.add(qid)
            yield item, overlay[qid] if overlay is not None else None


def media_file(dataset: Path, attachment: dict) -> Path:
    """Map the release's recorded paths to local files without trusting their origins."""
    relative = attachment["media_path"].partition("clean_output/media/")[2]
    parts = relative.split("/")
    if any(p in {"", ".", ".."} or "\\" in p or ":" in p for p in parts):
        raise ValueError("Invalid MOSAIC media path")
    base = (dataset / "media").resolve()
    path = base.joinpath(*parts).resolve()
    kind = attachment["modality"]
    if not path.is_relative_to(base) or kind not in {"image", "audio", "video"}:
        raise ValueError("Invalid MOSAIC media path or modality")
    if not path.is_file():
        raise FileNotFoundError(path)
    if modality_for(path) != kind:
        raise ValueError("Media extension does not match modality")
    return path


def _sessions(item: dict) -> dict[str, dict]:
    sessions = item["haystack_sessions"]
    indexed = {s["session_id"]: s for s in sessions}
    if not sessions or len(indexed) != len(sessions) or not all(indexed):
        raise ValueError("Empty or duplicate session IDs")
    return indexed


def history(item: dict, overlay: dict | None) -> Iterator[tuple[str, str, list]]:
    """Whitelist conversation fields. Ignore plans, fact keys, prompts and answer flags."""
    sessions = _sessions(item)
    extras = _sessions(overlay) if overlay is not None else {}
    if overlay is not None and (
        sessions.keys() != extras.keys() or item["question_id"] != overlay["question_id"]
    ):
        raise ValueError("Mismatched question or session IDs")
    for sid, session in sessions.items():
        lines = [session["timestamp"]]
        attachments = []
        messages = session["messages"]
        other = extras[sid]["messages"] if extras else messages
        for j, (m, match) in enumerate(zip(messages, other, strict=True)):
            media = m.get("multimodal_content") or {}
            match_media = match.get("multimodal_content") or {}
            if (
                m["role"] != match["role"]
                or m["content"] != match["content"]
                or media.get("media_path") != match_media.get("media_path")
            ):
                raise ValueError("Mismatched textualized message")
            # Seven questions contain C0 controls rejected by the text file reader.
            content = _CONTROLS.sub(" ", m["content"])
            lines.append(f"{m['role']}: {content}")
            if media:
                attachments.append((j, media))
                if extras:
                    caption = match_media.get("textualized")
                    if not isinstance(caption, str) or not caption.strip():
                        raise ValueError("Missing textualized attachment")
                    lines.append(caption)
        yield sid, "\n".join(lines), attachments


def _predict(kb, dataset, item, overlay, native, k):
    references = {}
    transcript = kb.root / "session.txt"

    def ingest(path, sid, message=None):
        # Original filenames can encode the question, requirement and label.
        doc = kb.ingest(WHO, path, "memory", title="Conversation", source=f"item-{len(references)}")
        references[doc["id"]] = {"session_id": sid, "message_index": message}

    for sid, body, attachments in history(item, overlay):
        transcript.write_text(body, encoding="utf-8")
        ingest(transcript, sid)
        if native:
            for j, media in attachments:
                ingest(media_file(dataset, media), sid, j)

    def locate(hit):
        return {
            **references[hit["document_id"]],
            **{key: hit[key] for key in ("pos", "modality", "start", "end")},
        }

    query = item["question"]
    hits = kb.search(WHO, query, limit=k)
    reply = kb.answer(WHO, query, limit=k)
    if bool(reply["grounded"]) != bool(reply["citations"]):
        raise ValueError("Inconsistent answer and citations")
    return {
        "question_id": item["question_id"],
        "answer": reply["answer"],
        "abstained": not reply["grounded"],
        "retrieved": [locate(h) for h in hits],
        "citations": [locate(h) for h in reply["citations"]],
    }


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def score(item, prediction):
    gold = set(item["answer_session_ids"])
    label = item["answerability"]
    if label not in {"answerable", "unanswerable"} or bool(gold) != (label == "answerable"):
        raise ValueError("Invalid answerability or missing answer-session labels")
    if not gold.issubset(_sessions(item)):
        raise ValueError("Unknown gold session")
    if not gold:
        return {"correct_abstention": prediction["abstained"]}
    retrieved = {r["session_id"] for r in prediction["retrieved"]}
    cited = {r["session_id"] for r in prediction["citations"]}
    # Strip *generated* numeric footnotes so they cannot answer numeric questions.
    response = _normalize(re.sub(r" \[\d+\]$", "", prediction["answer"], flags=re.MULTILINE))
    values = [_normalize(a) for a in [item["answer"], *item["answer_aliases"]]]
    matched = any(a and re.search(r"(?<!\w)" + re.escape(a) + r"(?!\w)", response) for a in values)
    return {
        "session_recall_at_k": len(gold & retrieved) / len(gold),
        "all_sessions_at_k": gold <= retrieved,
        "citation_session_recall": len(gold & cited) / len(gold),
        "citation_session_precision": len(gold & cited) / len(cited) if cited else None,
        "citation_session_f1": 2 * len(gold & cited) / (len(gold) + len(cited)),
        "cited_chunks": len(prediction["citations"]),
        "cited_sessions": len(cited),
        "response_chars": len(prediction["answer"]) if not prediction["abstained"] else 0,
        "alias_with_gold_citation": bool(matched and gold <= cited),
        "false_abstention": prediction["abstained"],
    }


def summarize(items: list[dict]) -> dict:
    """Average per question. Precision is conditional on a nonempty set of citations."""
    report = {"count": len(items)}
    if items:
        for key in items[0]:
            values = [float(x[key]) for x in items if x[key] is not None]
            report[key] = mean(values) if values else None
            if key == "citation_session_precision":
                report["precision_support"] = len(values)
    return report


def paired_intervals(reference: dict, candidate: dict) -> dict:
    """Resample whole personas, then recompute question-weighted metrics within each draw."""
    people = sorted(reference)
    if not people or reference.keys() != candidate.keys():
        raise ValueError("Expected identical nonempty persona sets")
    for person in people:
        before, after = reference[person], candidate[person]
        if before.keys() != after.keys() or any(before[q][0] != after[q][0] for q in before):
            raise ValueError("Unpaired questions or labels")
    seed, n = 0x81421CE, 10_000
    draws = np.random.default_rng(seed).integers(len(people), size=(n, len(people)))

    def estimates(pool, label, key):
        values = [
            [row[key] for group, row in pool[p].values() if group == label and row[key] is not None]
            for p in people
        ]
        counts = np.array([len(v) for v in values])
        totals = np.array([sum(v) for v in values], dtype=float)
        denominators = counts[draws].sum(axis=1)
        if not denominators.all():
            return None
        return totals.sum() / counts.sum(), totals[draws].sum(axis=1) / denominators

    deltas = {}
    metrics = {(label, key) for p in people for label, row in reference[p].values() for key in row}
    for label, key in sorted(metrics):
        base = estimates(reference, label, key)
        test = estimates(candidate, label, key)
        if base is None or test is None:
            deltas[key] = None
            continue
        left, baseline = base
        right, trial = test
        low, high = np.quantile(trial - baseline, [0.025, 0.975])
        deltas[key] = {"delta": right - left, "low95": low, "high95": high}
    return {
        "bootstrap": {"unit": "persona", "seed": seed, "draws": n, "personas": len(people)},
        "candidate_minus_reference": deltas,
    }


def compare_traces(root: Path, reference: Path, candidate: Path) -> dict:
    """Read two private JSONL traces for the frozen split. Return aggregate changes only."""
    paths = list((root / "dataset/stage2_human_filtered").glob("stage2_with_media_*.json"))
    inventory = _unseen(paths)

    def load(trace):
        predictions = {}
        with trace.open(encoding="utf-8") as handle:
            for line in handle:
                result = json.loads(line)
                qid = result["question_id"]
                if qid in predictions:
                    raise ValueError("Duplicate prediction")
                predictions[qid] = result
        grouped = {}
        for path in inventory:
            grouped[path.name] = {}
            for qid, item in _items(path).items():
                if qid not in predictions:
                    raise ValueError("Missing prediction")
                metrics = score(item, predictions.pop(qid))
                grouped[path.name][qid] = (item["answerability"], metrics)
        if predictions:
            raise ValueError("Predictions outside the frozen split")
        return grouped

    return paired_intervals(load(reference), load(candidate))


def evaluate(
    root: Path, *, representation="text", k=5, trace: Path | None = None, unseen=False
) -> dict:
    """Use local encoders and the built-in extractive answerer. Never invoke remote models."""
    if not 1 <= k <= 100:
        raise ValueError("Expected k in 1..100")
    if os.getenv("OMNIMIND_ENCODER", "local").strip().lower() not in {
        "local",
        "gemma",
        "gemma+signal",
    } or any(os.getenv("OMNIMIND_" + key, "").strip() for key in ("ANSWER_URL", "VLM_URL")):
        raise ValueError("Use an offline encoder and unset OMNIMIND_ANSWER_URL / OMNIMIND_VLM_URL")
    encoder, enricher = Encoder(), Enricher()
    rows = {"answerable": [], "unanswerable": []}
    predictions = []
    dataset = root / "dataset"
    for item, overlay in questions(dataset, representation, unseen=unseen):
        with TemporaryDirectory(prefix="mosaic-") as tmp:
            kb = KnowledgeBase(Path(tmp), encoder=encoder, enricher=enricher)
            result = _predict(kb, dataset, item, overlay, representation == "native", k)
        scores = score(item, result)
        rows[item["answerability"]].append(scores)
        predictions.append(result)
    ids = sorted(p["question_id"] for p in predictions)
    digest = hashlib.sha256("\n".join(ids).encode()).hexdigest()
    if trace:
        with trace.open("x", encoding="utf-8") as handle:
            for result in predictions:
                print(json.dumps(result, ensure_ascii=False), file=handle)
    return {
        "benchmark": "MOSAIC offline diagnostics (unofficial)",
        "split": "unseen-895" if unseen else "all-local",
        "representation": representation,
        "encoder": encoder.name,
        "enricher": enricher.name,
        "answer_hops": os.getenv("OMNIMIND_ANSWER_HOPS", "1"),
        "answer_reader": os.getenv("OMNIMIND_ANSWER_READER", "default"),
        "reranker_enabled": bool(os.getenv("OMNIMIND_RERANK_MODEL")),
        "k": k,
        "questions": len(ids),
        "sorted_ids_sha256": digest,
        "canonical_id_set": digest == CANONICAL_IDS,
        **{label: summarize(items) for label, items in rows.items()},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Local directory containing dataset/"
    )
    parser.add_argument("--representation", choices=REPRESENTATIONS, default="text")
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument(
        "--unseen",
        action="store_true",
        help="Verify the 895 non-pilot questions and exclude both pilot personas",
    )
    parser.add_argument(
        "--trace", type=Path, help="New private JSONL file with answers and evidence locators"
    )
    args = parser.parse_args()
    print(json.dumps(evaluate(**vars(args)), indent=2))


if __name__ == "__main__":
    main()
