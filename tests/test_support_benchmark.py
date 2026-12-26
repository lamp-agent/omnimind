"""The fixture, scoring and end-to-end path must remain reproducible without a provider."""

import json
import os
import sys
from collections import Counter

import pytest

from benchmarks import support


def test_manifest_locked_before_catalog(monkeypatch):
    data = support._manifest()
    assert support._digest(data) == support.DIGEST
    assert len(data["old"]) == 8 and len(data["cards"]) == 43
    assert len({(t["code"], t["tags"]) for t in data["tickets"]}) == 60
    assert max(len(t["sources"]) for t in data["tickets"]) == 5
    assert Counter(t["review"]["status"] for t in data["tickets"] if t["review"]) == {
        "matched": 4,
        "consistent": 5,
        "conflict": 8,
        "insufficient": 8,
        "mismatch": 8,
    }
    monkeypatch.setattr(support, "SEED", 17)
    with pytest.raises(ValueError, match="checksum"):
        support.evaluate()


def test_coverage_does_not_require_precision_or_empty_negatives():
    score = support._score(["distractor", "a", "b"], {"a", "b"})
    assert score["covered_all"] == score["irrelevant"] == 1
    assert score["top1_hits"] == score["exact_set"] == 0
    missed = support._score(["a"], {"a", "b"})
    assert missed["top1_hits"] == 1 and missed["covered_all"] == 0
    empty = support._score([], set())
    assert empty["negatives"] == empty["negative_empty"] == 1
    assert empty["positives"] == empty["exact_set"] == empty["covered_all"] == 0
    assert support._score(["a"], set())["negative_empty"] == 0
    assert support._latency([n * 1_000_000 for n in range(20, 0, -1)]) == {
        "calls": 20,
        "p50_ms": 10.5,
        "p95_ms": 19,
    }


def test_review_requires_evidence_offsets_and_field_value():
    quote = "处理办法: 复位"
    location = dict(
        document_id="doc",
        collection="manuals",
        version=2,
        title="手册",
        modality="text",
        page=None,
        start=None,
        end=None,
    )
    hits = {"a": dict(text=quote, **location)}
    values = {"a": "复位", "b": None}
    row = dict(
        evidence_id="a", value="复位", quote=quote, quote_start=0, quote_end=len(quote), **location
    )
    result = dict(citations=[row], missing_ids=["b"])
    assert support._correct(result, values, hits)
    assert not support._correct(dict(result, missing_ids=[]), values, hits)
    for edit in (dict(version=1), dict(quote_start=1), dict(value="错误"), dict(quote="复位")):
        assert not support._correct(dict(result, citations=[{**row, **edit}]), values, hits)
    for ids in (["a", "a"], ["a", "retired"]):
        with pytest.raises(RuntimeError, match="Out-of-scope"):
            support._ids([{"id": item} for item in ids], {"a"}, hits, "e17")


def test_local_cli_isolated_report(tmp_path, monkeypatch):
    output = tmp_path / "reports" / "support.json"
    monkeypatch.setattr(sys, "argv", ["support", "--output", str(output)])
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable-encoder")
    support.main()
    assert os.environ["OMNIMIND_ENCODER"] == "unavailable-encoder"
    raw = output.read_text(encoding="utf8")
    assert "旧操作" not in raw and "隐藏动作" not in raw and "选择选项" not in raw
    report = json.loads(raw)
    assert report["synthetic"] and report["encoder"].startswith("local")
    assert report["manifest_sha256"] == support.DIGEST
    assert report["revision_and_scope"] == {
        "current_public": 41,
        "retired_readable": 8,
        "retired_review_rejections": 8,
        "foreign_review_rejections": 2,
    }
    tagged = report["code_with_tags"]
    for task, positives, negatives in ((report["code_only"], 9, 3), (tagged, 33, 15)):
        assert task["queries"] == positives + negatives
        methods = task["retrieval"]
        assert {"lexical", "hybrid", "lookup"} <= methods.keys()
        for result in methods.values():
            assert (result["positives"], result["negatives"]) == (positives, negatives)
            latency = result["latency"]
            assert latency["calls"] == support.PASSES * task["queries"]
            assert latency["p95_ms"] >= latency["p50_ms"] >= 0
        exact = methods["lookup"]
        assert exact["top1_hits"] == exact["exact_set"] == exact["covered_all"] == positives
        assert exact["negative_empty"] == negatives and exact["irrelevant"] == 0
    assert tagged["retrieval"]["lookup_without_tags"]["exact_set"] == 1
    assert tagged["lookup_and_review_correct"] == 48
    statuses = tagged["field_review_on_reference_sets"]
    assert sum(r["tickets"] for r in statuses.values()) == 33
    assert all(r["tickets"] == r["status_correct"] == r["fully_correct"] for r in statuses.values())
