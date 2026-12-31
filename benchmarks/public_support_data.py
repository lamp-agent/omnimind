"""Immutable BEIR TeX inputs and query-independent hashing for duplicate retrieval."""

from __future__ import annotations

import csv
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path

PROTOCOL = "omnimind-beir-tex-v1"
DATA = Path("work/public-support")
REPO = "https://huggingface.co/datasets/BeIR/cqadupstack"
TEXT_REV = "e84b7220ce5a4e6c49aeb568983b0ec5a7584c2c"
REL_REV = "13595a9f221256a9a21e91c8b0fed3563382b6a7"
CORPUS = "corpus-00000-of-00001.parquet"
QUERIES = "queries-00000-of-00001.parquet"
QRELS = "test.tsv"
FILES = {
    CORPUS: "8a74ec254c98f6f10fbf593612c9eadc94bce735628c6b45a309a8376ba8a012",
    QUERIES: "56cd33284d76af58153f5ad3a21f21bbf8d0a49bc579cb521bea51174cc585bb",
    QRELS: "ec6952e95a549782a8d3b304ef0effaf12f24c567a7cbc0ae9f6d6328a43ff04",
}
N_DOCS, N_QUERIES, N_PAIRS = 68184, 2906, 5154
SAMPLE_DOCS, SAMPLE_QUERIES = 2048, 128


@dataclass(frozen=True)
class Panel:
    documents: dict[str, str]
    questions: dict[str, str]
    relevant: dict[str, set[str]]

    def manifest(self):
        rows = [[q, sorted(self.relevant[q])] for q in self.questions]
        return {
            "documents": len(self.documents),
            "queries": len(self.questions),
            "relevant_pairs": sum(map(len, self.relevant.values())),
            "document_order_sha256": _digest(list(self.documents)),
            "question_order_and_labels_sha256": _digest(rows),
        }


def _digest(data):
    return hashlib.sha256(json.dumps(data, separators=(",", ":")).encode("ascii")).hexdigest()


def _order(ids, kind):
    return sorted(ids, key=lambda key: hashlib.sha256(f"{PROTOCOL}/{kind}/{key}".encode()).digest())


def _choose(doc_ids, questions, relevant, *, corpus, queries):
    if corpus not in {"sample", "full"} or queries not in {"sample", "all"}:
        raise ValueError("Unknown panel")
    if corpus == "sample" and queries != "sample":
        raise ValueError("All queries require the full collection")
    if len(doc_ids) != N_DOCS or len(questions) != N_QUERIES or doc_ids & set(questions):
        raise ValueError("Unexpected corpus or query IDs")
    if (
        set(relevant) != set(questions)
        or any(not ids or not ids <= doc_ids for ids in relevant.values())
        or sum(map(len, relevant.values())) != N_PAIRS
    ):
        raise ValueError("Incomplete relevance judgments")
    query_order = _order(questions, "query")
    if queries == "sample":
        query_order = query_order[:SAMPLE_QUERIES]
    order = _order(doc_ids, "document")
    if corpus == "sample":
        chosen = set().union(*(relevant[q] for q in query_order))
        if len(chosen) > SAMPLE_DOCS:
            raise ValueError("Sample cannot include every positive")
        for key in order:
            if len(chosen) == SAMPLE_DOCS:
                break
            chosen.add(key)
        order = [d for d in order if d in chosen]
    return order, query_order


def _parquet(path, columns):
    # Optional dependency. Arrow never opens a remote URI or a directory of other files.
    import pyarrow.parquet as pq

    with pq.ParquetFile(path) as f:
        for batch in f.iter_batches(batch_size=512, columns=columns, use_threads=False):
            yield from batch.to_pylist()


def load(data: Path, corpus="sample", queries="sample"):
    for name, digest in FILES.items():
        with (data / name).open("rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != digest:
                raise ValueError("BEIR input checksum mismatch")
    relevant = {}
    with (data / QRELS).open(encoding="utf8", newline="") as f:
        rows = csv.reader(f, delimiter="\t")
        if next(rows) != ["query-id", "corpus-id", "score"]:
            raise ValueError("Unexpected judgment format")
        for q, d, score in rows:
            if score != "1" or d in relevant.setdefault(q, set()):
                raise ValueError("Expected unique, binary positive judgments")
            relevant[q].add(d)
    doc_ids = {r["_id"] for r in _parquet(data / CORPUS, ["_id"])}
    questions = {r["_id"]: r["text"] for r in _parquet(data / QUERIES, ["_id", "text"])}
    order, qids = _choose(doc_ids, questions, relevant, corpus=corpus, queries=queries)
    chosen = set(order)
    docs = {
        r["_id"]: r["title"] + "\n\n" + r["text"]
        for r in _parquet(data / CORPUS, ["_id", "title", "text"])
        if r["_id"] in chosen
    }
    return Panel(
        {k: docs[k] for k in order},
        {q: questions[q] for q in qids},
        {q: relevant[q] for q in qids},
    )
