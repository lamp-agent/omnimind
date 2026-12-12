"""Readers for local, user-supplied datasets. No network IO or third-party annotations bundled."""

from __future__ import annotations

import csv
import hashlib
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path

from .metrics import Document, Query, Target


def _key(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()[:24]


def beir(data: Path, scratch: Path, split: str = "test") -> tuple[list[Document], list[Query]]:
    """Full corpus, positive judgements from one official split, qrels-graded ranking."""
    if not re.fullmatch("[a-zA-Z0-9_-]+", split):
        raise ValueError("Invalid BEIR split")
    docs = []
    seen: set[str] = set()
    with (data / "corpus.jsonl").open(encoding="utf-8") as fp:
        for line in fp:
            item = json.loads(line)
            key = _key(str(item["_id"]))
            if key in seen:
                raise ValueError("Duplicate corpus id")
            seen.add(key)
            path = scratch / f"{key}.txt"
            # Include the supplied title once, as plain text. No metadata nor external identifiers.
            body = "\n".join([item.get("title") or "", item["text"]]).strip()
            path.write_text(body, encoding="utf-8", newline="\n")
            docs.append(Document(key, path))

    targets: dict[str, dict[str, int]] = defaultdict(dict)
    with (data / "qrels" / f"{split}.tsv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp, delimiter="\t"):
            grade = int(row["score"])
            if grade <= 0:
                continue
            key = _key(row["corpus-id"])
            if key not in seen:
                raise ValueError("A judged document is missing")
            targets[row["query-id"]][key] = grade
    queries = []
    with (data / "queries.jsonl").open(encoding="utf-8") as fp:
        for line in fp:
            item = json.loads(line)
            qid = str(item["_id"])
            if qid in targets:
                gold = tuple(Target(key, grade=g) for key, g in targets.pop(qid).items())
                queries.append(Query(_key(qid), "beir", gold, text=item["text"]))
    if targets or not queries:
        raise ValueError("Missing BEIR test queries or judgements")
    return docs, queries


def esc50(data: Path, scratch: Path, fold: int = 1) -> tuple[list[Document], list[Query]]:
    """Audio-to-audio retrieval, using disjoint ESC-50 folds for queries and candidates."""
    if fold not in range(1, 6):
        raise ValueError("ESC-50 fold must be 1–5")
    docs = []
    labels: dict[str, list[Target]] = defaultdict(list)
    query_data = []
    # Never pass the label-bearing filename through to the system.
    with (data / "meta" / "esc50.csv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            filename = row["filename"]
            if not re.fullmatch(r"[\w-]+\.wav", filename):
                raise ValueError("Invalid ESC-50 WAV filename")
            key = _key(filename)
            src = data / "audio" / filename
            if not src.is_file():
                raise FileNotFoundError(filename)
            src = Path(shutil.copyfile(src, scratch / f"{key}.wav"))
            if int(row["fold"]) == fold:
                query_data.append((key, src, row["target"]))
            else:
                docs.append(Document(key, src, f"{key}.wav"))
                labels[row["target"]].append(Target(key))
    queries = [
        Query(qid, "esc50", tuple(labels[label]), media=src) for qid, src, label in query_data
    ]
    if not docs or not queries or any(not q.targets for q in queries):
        raise ValueError("Incomplete ESC-50 folds")
    return docs, queries


def esc50_taxonomy(data: Path, docs: list[Document]) -> list[Query]:
    """One text probe per official class, with no hand-edited synonyms or class-specific hints."""
    labels: dict[str, list[Target]] = defaultdict(list)
    seen = {doc.key for doc in docs}
    with (data / "meta" / "esc50.csv").open(encoding="utf-8-sig", newline="") as fp:
        for row in csv.DictReader(fp):
            key = _key(row["filename"])
            if key in seen:
                labels[row["category"]].append(Target(key))
                seen.remove(key)
    if seen or not labels:
        raise ValueError("Candidate missing from ESC-50 metadata")
    return [
        Query(
            _key(label),
            "text_to_audio",
            tuple(targets),
            text="the sound of " + label.replace("_", " "),
        )
        for label, targets in sorted(labels.items())
    ]
