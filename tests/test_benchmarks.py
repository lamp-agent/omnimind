"""Guard leaderboard accounting and verify fixtures against actual media decoders."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from benchmarks.adapters import beir, esc50, esc50_taxonomy
from benchmarks.metrics import (
    Query,
    Target,
    answer_scores,
    iou,
    paired_delta,
    rank_scores,
)
from benchmarks.run import _dedup_docs, run
from benchmarks.synthetic import synthetic
from omnimind.media import extract


def test_retrieval_grades_do_not_double_count():
    targets = (Target("A"), Target("B", page=2))
    hits = [{"doc": "B", "page": 1}, {"doc": "A"}, {"doc": "A"}, {"doc": "B", "page": 2}]
    row = rank_scores(hits, targets, 3, 0.5)
    assert row["recall@k"] == row["mrr@k"] == 0.5
    assert row["hit@1"] == row["all@k"] == 0
    assert row["ndcg@k"] == pytest.approx(0.38685280723)
    assert rank_scores(hits, targets, 4, 0.5)["all@k"] == 1
    assert rank_scores([], targets, 4, 0.5)["recall@k"] == 0
    assert _dedup_docs(hits, 3) == hits[:2]


def test_temporal_judgement_requires_correct_document_and_interval():
    target = Target("v1", span=(10, 14))
    assert iou((10, 14), (8, 16)) == 0.5
    hits = [
        {"doc": "v2", "start": 10, "end": 14},
        {"doc": "v1", "start": 0, "end": 100},
        {"doc": "v1"},
        {"doc": "v1", "start": 8, "end": 16},
    ]
    row = rank_scores(hits, (target,), 4, 0.5)
    assert row["mrr@k"] == 0.25 and row["tiou@1"] == 0
    assert row["best_tiou@k"] == 0.5
    assert row["timed_document@1"] == row["within_3s@1"] == 0
    assert "start_error_s" not in row
    exact = rank_scores(hits[3:], (target,), 1, 0.5)
    assert exact["within_3s@1"] == 1 and exact["start_error_s"] == 2
    assert rank_scores(hits, (target,), 4, 0.51)["recall@k"] == 0


def test_multisource_qa_requires_facts_and_exclusive_provenance():
    q = Query("a", "multi", (Target("A"), Target("B")), facts=("青松", "AB13"))
    good = [{"doc": "A"}, {"doc": "B"}]
    for answer, refs, expected in (
        ("青松 AB13", good, 1.0),
        ("青松", good, 0.0),
        ("青松 AB13", good[:1], 0.0),
        ("青松 AB13", [*good, {"doc": "C"}], 0.0),
    ):
        assert answer_scores(q, answer, True, refs, 0.5)["supported_fact_match"] == expected
    unknown = Query("u", "missing", (), facts=())
    assert answer_scores(unknown, "unknown", False, [], 0.5)["abstention"] == 1
    assert answer_scores(unknown, "unknown", False, good, 0.5)["abstention"] == 0
    assert paired_delta([1, 1], [0, 0], 100, 7) == {"delta": 1, "low": 1, "high": 1}


def test_beir_adapter_and_end_to_end_bm25(tmp_path: Path):
    data = tmp_path / "mini"
    (data / "qrels").mkdir(parents=True)
    corpus = [
        {"_id": 1, "title": "Solar", "text": "project", "metadata": {"hint": "water"}},
        {"_id": "2", "title": "Wind", "text": "power"},
    ]
    queries = [{"_id": "3", "text": "solar"}, {"_id": 4, "text": "train item"}]
    for name, rows in [("corpus", corpus), ("queries", queries)]:
        (data / f"{name}.jsonl").write_text("\n".join(map(json.dumps, rows)), encoding="utf-8")
    (data / "qrels/test.tsv").write_text(
        "query-id\tcorpus-id\tscore\n3\t1\t2\n3\t2\t0\n", encoding="utf-8"
    )
    docs, queries = beir(data, tmp_path)
    assert len(docs) == 2 and len(queries) == 1
    assert "water" not in docs[0].path.read_text()
    assert queries[0].targets == (Target(docs[0].key, grade=2),)
    result = run(
        tmp_path / "kb",
        docs,
        queries,
        suite="beir",
        modes=["bm25"],
        k=1,
        threshold=0.5,
        seed=42,
        bootstrap=100,
        qa=False,
        trace=False,
    )
    assert result["retrieval"]["bm25"]["overall"]["ndcg@k"] == 1.0
    assert "trace" not in result


def test_esc50_fold_separation(tmp_path: Path):
    data = tmp_path / "esc"
    (data / "meta").mkdir(parents=True)
    (data / "audio").mkdir()
    (data / "meta/esc50.csv").write_text(
        "filename,fold,target,category\n1-4-A-2.wav,1,2,car_horn\n2-6-A-2.wav,2,2,car_horn\n3-7-A-0.wav,3,0,dog\n"
    )
    for name in ["1-4-A-2.wav", "2-6-A-2.wav", "3-7-A-0.wav"]:
        (data / "audio" / name).touch()
    docs, queries = esc50(data, tmp_path, 1)
    assert len(queries) == 1 and len(docs) == 2
    assert queries[0].targets == (Target(docs[0].key),)
    assert queries[0].media not in {doc.path for doc in docs}
    assert all("-" not in d.path.name for d in docs)
    prompts = esc50_taxonomy(data, docs)
    assert [q.text for q in prompts] == ["the sound of car horn", "the sound of dog"]
    assert prompts[0].targets == queries[0].targets
    assert not any(q.media for q in prompts)


def test_synthetic_probes_are_disjoint_and_evidence_is_reachable(tmp_path: Path):
    docs, queries = synthetic(tmp_path)
    names = {doc.path for doc in docs}
    assert names.isdisjoint({query.media for query in queries if query.media})
    actual = []
    for doc in docs:
        for seg in extract(doc.path):
            if seg.modality == "video":
                assert seg.image and seg.audio is not None
            actual.append({"doc": doc.key, "page": seg.page, "start": seg.start, "end": seg.end})
    for q in queries:
        if q.targets:
            assert rank_scores(actual, q.targets, len(actual), 0.5)["recall@k"] == 1, q.key


def test_paired_reports_require_identical_cases():
    from benchmarks.compare import compare

    row = dict.fromkeys(["hit@1", "recall@k", "mrr@k", "ndcg@k"], 1.0)
    left = {
        "fingerprint": "corpus",
        "k": 5,
        "candidates": 5,
        "rank_unit": "evidence",
        "min_tiou": 0.5,
        "suite": "synthetic",
        "trace": {"retrieval": {"hybrid": [{"id": "1", "scores": row}]}},
    }
    right = {**left, "trace": {"retrieval": {"hybrid": [{"id": "2", "scores": row}]}}}
    assert compare(left, left, samples=10)["candidate_minus_reference"]["recall@k"]["delta"] == 0.0
    with pytest.raises(ValueError, match="Scored query"):
        compare(left, right)
    with pytest.raises(ValueError, match="fingerprint"):
        compare(left, {**left, "fingerprint": "different"})


def test_tiou_never_rewards_a_static_picture():
    target = (Target("poster"), Target("clip", span=(10, 20)))
    scores = rank_scores([{"doc": "poster"}], target, 5, 0.5)
    assert scores["hit@1"] == 1.0
    assert scores["tiou@1"] == scores["best_tiou@k"] == 0.0


def test_replay_real_engine_caches_only_its_own_dataset(tmp_path: Path, monkeypatch):
    import os

    from benchmarks.metrics import Document

    for name in os.environ.copy():
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    path = tmp_path / "opaque.txt"
    path.write_text(
        "Shoreline caretaker Daria is responsible for the south coast.", encoding="utf-8"
    )
    case = Query("q", "text", (Target("only"),), "shoreline caretaker")
    opts = dict(
        suite="test",
        modes=["lexical", "dense", "hybrid"],
        k=1,
        threshold=0.5,
        seed=10,
        bootstrap=20,
        qa=False,
        trace=True,
    )
    target = tmp_path / "new-index"
    first = run(target, [Document("only", path)], [case], **opts)
    second = run(target, [Document("only", path)], [case], **opts)
    assert first["fingerprint"] == second["fingerprint"]
    assert first["index"]["previously_indexed"] == 0
    assert second["index"]["previously_indexed"] == 1
    assert first["retrieval"]["hybrid"]["overall"]["recall@k"] == 1
    assert "Shoreline" not in json.dumps(second)
    with pytest.raises(ValueError, match="Index mismatch"):
        run(tmp_path, [Document("only", path)], [case], **opts)
    path.write_text("A new file was substituted.", encoding="utf-8")
    with pytest.raises(ValueError, match="Index mismatch"):
        run(target, [Document("only", path)], [case], **opts)


def test_quality_gate_rejects_cherry_picking_and_unmeasured_data():
    from benchmarks.check import check

    report = dict(
        queries=5,
        details={"all_queries": 5},
        retrieval={"hybrid": {"n": 4, "overall": {"recall@k": 0.875, "p95_ms": 12}}},
        qa={"overall": {"abstention": 1}},
    )
    assert not check(report, "hybrid", ["qa.abstention=1", "recall@k=0.875"], ["p95_ms=20"])
    assert len(check(report, "hybrid", ["recall@k=.9"], ["p95_ms=11"])) == 2
    with pytest.raises(ValueError, match="unmeasured"):
        check(report, "hybrid", ["delta.recall@k=-0.01"], [])
    with pytest.raises(ValueError, match="Non-finite"):
        check(report, "hybrid", ["recall@k=nan"], [])
    with pytest.raises(ValueError, match="complete"):
        check({**report, "queries": 4}, "hybrid", ["recall@k=0.5"], [])
