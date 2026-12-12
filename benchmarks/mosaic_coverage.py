"""Aggregate-only coverage diagnostics for the frozen MOSAIC reader comparison."""

from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import threading
from collections import Counter
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from functools import partial
from pathlib import Path
from statistics import mean, median

from omnimind import lexical
from omnimind._media.text import chunks
from omnimind.audio_index import SoundIndex
from omnimind.core import KnowledgeBase
from omnimind.retrieval import Retriever
from omnimind.storage import SCHEMA

from . import mosaic

MODES = ("text", "caption", "omni")


class MemoryIndex(KnowledgeBase):
    """One local, text-only, single-hop index per question. No persistent documents."""

    def __init__(self):
        if (
            os.getenv("OMNIMIND_ENCODER", "local").strip().lower() != "local"
            or os.getenv("OMNIMIND_ANSWER_URL", "").strip()
            or os.getenv("OMNIMIND_RERANK_MODEL", "").strip()
            or os.getenv("OMNIMIND_ANN", "exact") != "exact"
            or os.getenv("OMNIMIND_ANSWER_HOPS", "1").strip() != "1"
        ):
            raise ValueError(
                "Use offline, exact, single-hop search without reranking and with the local encoder"
            )
        self.encoder = mosaic.Encoder()
        self.sound = SoundIndex(mode="off")
        self._model = threading.RLock()
        self._retriever = Retriever(self)
        self.db = sqlite3.connect(":memory:")
        self.db.row_factory = sqlite3.Row
        self.db.executescript(SCHEMA)
        self.db.execute("INSERT INTO settings VALUES('epoch','0')")

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.db.close()

    @contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        yield self.db

    def add(self, i: int, body: str) -> None:
        """Index one session, using Windows text-file newlines to match the published run."""
        doc = str(i)
        text = body.replace("\n", "\r\n")
        parts = list(chunks(text))
        if not parts:
            raise ValueError("Expected a nonempty conversation")
        vectors = self.encode(parts)
        head = " ".join(lexical.tokens("Conversation"))
        with self.db as db:
            db.execute(
                """INSERT INTO documents
                   (id,tenant,collection,source,title,version,created_at,digest,suffix,tags,
                    modality,size,segments,extractor) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    doc,
                    mosaic.WHO.tenant,
                    "memory",
                    "item-" + doc,
                    "Conversation",
                    1,
                    "2026-01-01T00:00:00+00:00",
                    doc,
                    ".txt",
                    "[]",
                    "text",
                    len(text.encode()),
                    len(parts),
                    "off",
                ),
            )
            for pos, (part, vec) in enumerate(zip(parts, vectors, strict=True)):
                seq = db.execute(
                    "INSERT INTO chunks(id,doc,pos,modality,text,meta) VALUES (?,?,?,?,?,?)",
                    (f"{doc}.{pos}", doc, pos, "text", part.text, json.dumps(part.meta)),
                ).lastrowid
                db.execute(
                    "INSERT INTO vectors VALUES(?,?)",
                    (seq, vec.astype("<f4", copy=False).tobytes()),
                )
                db.execute(
                    "INSERT INTO words(rowid,heading,body) VALUES(?,?,?)",
                    (seq, head, " ".join(lexical.tokens(part.text))),
                )
            db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='epoch'")


def _day(value: str):
    return datetime.strptime(value[:10], "%Y/%m/%d").date()


def inspect_question(item: dict, overlay: dict | None, *, documents=False) -> dict:
    """Compute diagnostics without retaining the question, answer, session IDs or excerpts."""
    if os.getenv("OMNIMIND_ANSWER_READER", "default").strip() != "default":
        raise ValueError("Use the default extractive reader")
    bodies = {sid: text for sid, text, _ in mosaic.history(item, overlay)}
    sessions = list(bodies)
    query = item["question"]
    with MemoryIndex() as kb:
        for i, body in enumerate(bodies.values()):
            kb.add(i, body)
        hits = kb.search(mosaic.WHO, query, limit=5)
        pool = kb.search(mosaic.WHO, query, limit=12)
        expanded = kb.search(mosaic.WHO, query, limit=60)
        grouped = kb.search(mosaic.WHO, query, limit=5, group_by="document") if documents else None
        result = kb.answer(mosaic.WHO, query, limit=5)

    def sid(hit):
        return sessions[int(hit["document_id"])]

    def locate(found):
        return [{"session_id": sid(h)} for h in found]

    abstain = not result["grounded"]
    if abstain == bool(result["citations"]):
        raise ValueError("Inconsistent grounding and citations")
    scores = mosaic.score(
        item,
        {
            "answer": result["answer"],
            "abstained": abstain,
            "retrieved": locate(hits),
            "citations": locate(result["citations"]),
        },
    )
    gold = set(item["answer_session_ids"])
    later = {
        s["session_id"]
        for s in item["haystack_sessions"]
        if _day(s["timestamp"]) > _day(item["question_date"])
    }
    flagged = {
        s["session_id"]
        for s in item["haystack_sessions"]
        if any(msg.get("has_answer") for msg in s["messages"])
    }
    parents = {sid(h) for h in hits}
    row = {
        "answerable": bool(gold),
        "abstained": abstain,
        "distinct_parents": len(parents),
        "top_score": hits[0]["score"] if hits else 0.0,
        "hit_count": len(hits),
        "later_session": bool(later),
        "later_gold": bool(later & gold),
        "flag_mismatch": flagged != gold,
        "timestamp_present": bool(item.get("question_timestamp")),
    }
    if not gold:
        return row

    # The extended search has its own (larger) candidate pool. Keep it out of the reader.
    first_hits = {}
    rank5 = None
    for rank, hit in enumerate(expanded, 1):
        first_hits.setdefault(sid(hit), hit)
        if len(first_hits) == 5:
            rank5 = rank
            break
    distinct = set(first_hits)
    aliases = [mosaic._normalize(v) for v in (item["answer"], *item["answer_aliases"])]
    if not any(aliases):
        raise ValueError("Empty answer and aliases")
    pattern = re.compile(r"(?<!\w)(?:" + "|".join(re.escape(a) for a in aliases if a) + r")(?!\w)")

    def matched(text):
        return bool(pattern.search(mosaic._normalize(text)))

    def in_chunks(found):
        return any(matched(h["text"]) for h in found)

    available = {key for key, body in bodies.items() if matched(body)}
    response = re.sub(r" \[\d+\]$", "", result["answer"], flags=re.MULTILINE)
    row.update(
        {
            "multi_session": len(gold) > 1,
            "corpus": bool(available),
            "gold": bool(available & gold),
            "query_alias": matched(query),
            "top5_chunks": in_chunks(hits),
            "top5_parents": bool(available & parents),
            "distinct5": bool(available & distinct),
            "distinct5_chunks": in_chunks(first_hits.values()),
            "rank5": rank5,
            "all_gold_top5": scores["all_sessions_at_k"],
            "all_gold_distinct5": gold <= distinct,
            "top12_chunks": in_chunks(pool),
            "cited_chunks": in_chunks(result["citations"]),
            "response": not abstain and matched(response),
            "alias_with_gold_citation": scores["alias_with_gold_citation"],
        }
    )
    if grouped is not None:
        keys = [sid(h) for h in grouped]
        if len(keys) != len(set(keys)):
            raise ValueError("Expected a single hit per document")
        row.update(
            grouped_chunks=in_chunks(grouped),
            grouped_parents=bool(available.intersection(keys)),
            grouped_all_gold=gold.issubset(keys),
            grouped_full=len(keys) == 5,
            same_parent_set=set(keys) == distinct,
            same_chunks=[h["id"] for h in grouped] == [h["id"] for h in first_hits.values()],
        )
    return row


def _first_loss(row: dict) -> str:
    if not row["corpus"]:
        return "absent_in_history"
    if not row["top12_chunks"]:
        return "absent_in_reader_pool"
    if row["abstained"]:
        return "abstained_with_alias_in_pool"
    if not row["cited_chunks"]:
        return "absent_in_selected_chunks"
    if not row["response"]:
        return "absent_in_extracted_text"
    if not row["alias_with_gold_citation"]:
        return "incomplete_gold_citations"
    return "alias_with_gold_citation"


def _group(rows: list[dict]) -> dict:
    if not rows:
        return {"count": 0}
    return {
        "count": len(rows),
        "mean_distinct_sessions_at_5": mean(x["distinct_parents"] for x in rows),
        "repeated_session_at_5": sum(x["distinct_parents"] < x["hit_count"] for x in rows),
        "mean_top_score": mean(x["top_score"] for x in rows),
    }


def _counts(rows, fields):
    return {name: sum(r[name] for r in rows) for name in fields}


def summarize(rows: list[dict]) -> dict:
    yes = [r for r in rows if r["answerable"]]
    no = [r for r in rows if not r["answerable"]]
    false = [r for r in yes if r["abstained"]]
    correct = [r for r in no if r["abstained"]]
    aliases = (
        "corpus",
        "gold",
        "top5_chunks",
        "top5_parents",
        "distinct5",
        "distinct5_chunks",
        "top12_chunks",
        "cited_chunks",
        "response",
        "alias_with_gold_citation",
    )
    auc = None
    if false and correct:
        auc = mean(
            1.0
            if x["top_score"] > y["top_score"]
            else 0.5
            if x["top_score"] == y["top_score"]
            else 0.0
            for x in false
            for y in correct
        )
    ranked = [r["rank5"] for r in yes if r["rank5"] is not None]
    summary = {
        "questions": len(rows),
        "unanswerable": _group(no),
        "answerable": {
            **_group(yes),
            **_counts(
                yes,
                (
                    "multi_session",
                    "later_gold",
                    "query_alias",
                    "all_gold_top5",
                    "all_gold_distinct5",
                ),
            ),
            "alias_counts": _counts(yes, aliases),
            "first_loss": dict(sorted(Counter(_first_loss(r) for r in yes).items())),
            "five_sessions_found": len(ranked),
            "median_rank_of_fifth_session": median(ranked) if ranked else None,
        },
        "correct_abstentions": _group(correct),
        "false_abstentions": {**_group(false), "alias_counts": _counts(false, aliases)},
        "top_score_auc_among_abstentions": auc,
        "input_audit": _counts(rows, ("later_session", "flag_mismatch", "timestamp_present")),
    }
    if yes and "grouped_chunks" in yes[0]:
        summary["document_grouping"] = _counts(
            yes,
            (
                "grouped_chunks",
                "grouped_parents",
                "grouped_all_gold",
                "grouped_full",
                "same_parent_set",
                "same_chunks",
            ),
        )
    return summary


def _inspect_persona(path: Path, *, documents=False) -> dict:
    raw = mosaic._items(path)
    records = {}
    for mode in MODES:
        overlay = {}
        if mode != "text":
            name = path.name.replace("stage2_with_media_", "stage_2_text_based_", 1)
            overlay = mosaic._items(path.parent.parent / f"textualized_{mode}" / name)
        records[mode] = [
            inspect_question(q, overlay[key] if mode != "text" else None, documents=documents)
            for key, q in raw.items()
        ]
    return records


def evaluate(root: Path, workers: int = 1, *, documents=False) -> dict:
    paths = sorted((root / "dataset" / "stage2_human_filtered").glob("stage2_with_media_*.json"))
    paths = mosaic._unseen(paths)
    if workers < 1:
        raise ValueError("Expected a positive worker count")
    inspect = partial(_inspect_persona, documents=documents)
    if workers == 1:
        batches = list(map(inspect, paths))
    else:
        with ProcessPoolExecutor(workers) as executor:
            batches = list(executor.map(inspect, paths))
    return report(batches)


def report(batches: list[dict]) -> dict:
    return {
        "benchmark": "MOSAIC literal evidence coverage (unofficial)",
        "data_revision": mosaic.REVISION,
        "split_inventory_sha256": mosaic.UNSEEN_INVENTORY,
        "personas": len(batches),
        "encoder": "local-v2",
        "reader": "default",
        "newlines": "CRLF",
        "native_media_evaluated": False,
        "official_judge": False,
        "runs": {mode: summarize([r for batch in batches for r in batch[mode]]) for mode in MODES},
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--root", type=Path, required=True, help="Local directory containing dataset/"
    )
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument(
        "--documents",
        action="store_true",
        help="Compare group_by=document with scanning for five distinct sessions",
    )
    print(json.dumps(evaluate(**vars(parser.parse_args())), indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
