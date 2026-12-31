"""Offline ViDoRe page retrieval tests, without PyArrow, ONNX or benchmark downloads."""

import hashlib
import json
import os

import pytest

from benchmarks import vidore_data, vidore_score
from benchmarks import vidore_lexical as pages


class Rows(list):
    def to_pylist(self):
        return list(self)

    def __getitem__(self, key):
        if isinstance(key, str):
            return Rows(row[key] for row in self)
        return super().__getitem__(key)


@pytest.fixture
def fixture_data(monkeypatch):
    long_page = "\ufeffOrchid 2025\x00\n" * 135
    database = {
        "corpus": [
            {"corpus_id": pid, "markdown": text, "doc_id": "metadataonly", "image": b"private"}
            for pid, text in ((7, long_page), (31, long_page), (6, None), (8, " \t"), (13, "Rose"))
        ],
        "queries": [
            {"query_id": qid, "language": lang, "query": text, "answer": "metadataonly"}
            for qid, lang, text in (
                (1, "english", "orchid"),
                (2, "english", "metadataonly"),
                (3, "french", "rose"),
            )
        ],
    }
    calls = []

    def read(data_dir, part, columns):
        calls.append((part, tuple(columns)))
        return Rows({k: row[k] for k in columns} for row in database[part])

    monkeypatch.setattr(vidore_data, "read_columns", read)
    monkeypatch.setattr(vidore_score, "read_columns", read)
    return database, calls


def test_catalog_rank_then_score_without_metadata(tmp_path, fixture_data, monkeypatch):
    db, calls = fixture_data
    monkeypatch.setenv("OMNIMIND_ENCODER", "invalid")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "invalid")
    data = tmp_path / "hr"
    run = tmp_path / "trial"
    manifest = pages.rank(data, run)
    assert calls == [
        ("corpus", ("corpus_id", "markdown")),
        ("queries", ("query_id", "query", "language")),
    ]
    assert os.environ["OMNIMIND_RERANK_MODEL"] == "invalid"
    assert manifest["pages"] == 5 and manifest["queries"] == 2
    assert manifest["chunks"] > 5 and manifest["blank_pages"] == 2
    assert manifest["unique_texts"] == 4
    assert len(list(run.iterdir())) == len(pages.METHODS) + 1
    for method in pages.METHODS:
        payload = (run / f"{method}-ranks.json").read_bytes()
        assert hashlib.sha256(payload).hexdigest() == manifest["rankings_sha256"][method]
        rows = json.loads(payload)
        assert set(rows) == {"1", "2"}
        assert set(rows["1"][:2]) == {"7", "31"}
        for row in rows.values():
            assert len(set(row)) == len(row)
            assert set(row) <= {"7", "31", "13"}
        if method in {"whole", "lexical"}:
            assert not rows["2"]
    # The judgments first become available after every ranking has been written.
    db["qrels"] = [
        {"query_id": 1, "corpus_id": 7, "score": 2},
        {"query_id": 1, "corpus_id": 31, "score": 2},
        {"query_id": 2, "corpus_id": 6, "score": 1},
    ]
    result = pages.score(data, run)
    assert result["positive_pairs"] == 3 and result["blank_positive_pairs"] == 1
    for system in result["systems"].values():
        assert system["ndcg_cut_10"] == 0.5
        assert system["recall_10"] == 0.5
    assert result["systems"]["rrf"]["paired_ndcg10_vs_whole"]["ties"] == 2
    with pytest.raises(FileExistsError):
        pages.rank(data, run)
    with pytest.raises(ValueError, match="inventory"):
        pages.score(tmp_path / "finance_en", run)
    (run / "lexical-ranks.json").write_bytes(b"{}")
    with pytest.raises(ValueError, match="digest"):
        pages.score(data, run)


@pytest.mark.parametrize("invalid", [[6], ["6"], ["unknown"], ["7", "7"], [7]])
def test_invalid_rankings_fail_before_judgments(tmp_path, fixture_data, invalid):
    _, calls = fixture_data
    data = tmp_path / "hr"
    run = tmp_path / "edited"
    manifest = pages.rank(data, run)
    path = run / "whole-ranks.json"
    rows = json.loads(path.read_bytes())
    rows["1"] = invalid
    payload = json.dumps(rows).encode()
    path.write_bytes(payload)
    manifest["rankings_sha256"]["whole"] = hashlib.sha256(payload).hexdigest()
    (run / "manifest.json").write_text(json.dumps(manifest), encoding="utf8")
    with pytest.raises(ValueError, match="Invalid or incomplete rankings"):
        pages.score(data, run)
    assert all(part != "qrels" for part, _ in calls)


def test_reranker_is_pinned_and_optional(tmp_path, fixture_data, monkeypatch):
    from omnimind import rerank

    model = tmp_path / "model.onnx"
    model.write_bytes(b"fixture")
    run = tmp_path / "with-ce"
    with pytest.raises(ValueError, match="SHA-256"):
        pages.rank(tmp_path / "hr", run, tmp_path)
    monkeypatch.setattr(pages, "RERANKER", {"model.onnx": hashlib.sha256(b"fixture").hexdigest()})
    monkeypatch.setattr(rerank, "rerank", lambda _query, hits, **_: list(reversed(hits)))
    manifest = pages.rank(tmp_path / "hr", run, tmp_path)
    assert manifest["reranker_sha256"] == pages.RERANKER
    base = json.loads((run / "hybrid-ranks.json").read_bytes())
    rescored = json.loads((run / "ce-ranks.json").read_bytes())
    for qid, hits in base.items():
        assert rescored[qid] == hits[::-1]


@pytest.mark.parametrize("part", ["corpus", "queries"])
def test_duplicate_ids_are_rejected(tmp_path, fixture_data, part):
    db, _ = fixture_data
    db[part].append(db[part][0])
    with pytest.raises(ValueError, match="unique"):
        pages.rank(tmp_path / "hr", tmp_path / "out")


def test_full_pages_and_reciprocal_rank_ties():
    index = pages.PageBM25({"b": "rose", "a": "rose", "c": "rose shrub", "d": "tulip"})
    assert index.rank("Rose ROSE") == ["b", "a", "c"]
    assert index.rank("lily") == []
    order = {"c": 0, "b": 1, "a": 2, "d": 3}
    assert pages.rrf(["a", "b", "c"], ["b", "a", "d"], order) == ["b", "a", "c", "d"]
    assert pages.rrf([], ["a", "c"], order) == ["a", "c"]
