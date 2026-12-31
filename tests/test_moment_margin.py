"""Reproduce the decision rules without using real footage or model weights."""

from __future__ import annotations

import os
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks import moment as m
from benchmarks import moment_calibration as calibration
from benchmarks import moment_margin as margin


def test_uses_first_competing_source_in_top_100_only():
    top = {"score": 0.9, "document_id": "a"}
    other = {"score": 0.5, "document_id": "b"}
    assert margin._adjust([]) == 0
    assert margin._adjust([top]) == 0.9
    assert margin._adjust([top] * 99 + [other]) == 1.1
    assert margin._adjust([top] * 100 + [other]) == 0.9
    assert margin._adjust([top, other, {**other, "score": 0.1}]) == 1.1


def _example(source, score, *, negative=False, empty=False):
    span = m.Span(source, 1, 2)
    query = m.Query(
        "private text", "domain", "public", 3 if negative else 1, () if negative else (span,)
    )
    trial = m._score(query, [] if empty else [span])
    return calibration.Observation(source, True, score, trial, trial)


def test_fit_does_not_learn_from_negatives_and_margin_can_exceed_one():
    a = _example("a", 0.75)
    b = _example("b", 0.85)
    absent = _example("a", 0.76, negative=True)
    rows = [a] * 10 + [b] * 10 + [absent] * 12
    adjusted = [replace(r, peak=r.peak + 0.3) for r in rows]
    scores = margin._fit_public({"peak": rows, "margin": adjusted})
    assert scores["peak"]["cutoff"] == 0.75
    assert scores["margin"]["cutoff"] == 1.05
    for method in scores.values():
        assert method["metrics"]["ordered"]["hit5"] == 20
        assert method["metrics"]["dense"]["false_positives"] == 12
        # With source a removed, its positive and negative decisions must use b only.
        assert method["leave_source_out"]["ordered"]["hit1"] == 10
        assert method["leave_source_out"]["dense"]["false_positives"] == 0


def test_intervals_include_positive_losses_and_only_new_negative_rejections():
    pos = _example("a", 0.75)
    neg = _example("a", 0.75, negative=True)
    empty = _example("a", 0.75, negative=True, empty=True)
    rows = {"peak": [pos, neg, empty], "margin": [pos, neg, empty]}
    scores = {"peak": {"cutoff": 0.75}, "margin": {"cutoff": 0.8}}
    changes = margin._change_intervals(rows, scores)
    assert changes["dense"]["recall@1"] == [-1, -1]
    assert changes["ordered"]["recall@5"] == [-1, -1]
    assert changes["reject_all"] == [0.5, 0.5]
    assert changes["reject_present"] == [0.5, 0.5]


def test_metadata_must_match_exact_negative_order(monkeypatch, tmp_path):
    query = m.Query("near miss", "domain", "public", 3, ())
    hit = {"document_id": "a", "score": 0.8, "start": 0, "end": 2}
    other = {**hit, "document_id": "b", "score": 0.6}

    def run(negatives):
        monkeypatch.setattr(calibration, "_negative_sources", lambda *args: negatives)
        return margin._collect(
            tmp_path, [query], "public", {"a": "X", "b": "Y"}, lambda q: ([hit, other], None)
        )

    pairs = [(query.text, "Y")]
    rows = run(pairs)
    assert rows["peak"][0].source_present and rows["peak"][0].source == "Y"
    assert rows["margin"][0] == replace(rows["peak"][0], peak=0.9)
    assert not run([(query.text, "Z")])["peak"][0].source_present
    for wrong in ([], [("wrong text", "Y")], [*pairs, *pairs]):
        with pytest.raises(ValueError):
            run(wrong)


def test_archive_requires_checksum_and_matching_clause_text(tmp_path):
    (tmp_path / "public.npz").write_bytes(b"unrelated")
    with pytest.raises(ValueError, match="checksum"):
        margin._load(tmp_path, "public")
    clauses = np.arange(3)
    selected = margin._clauses("red and then the view cuts to blue", clauses)
    assert list(selected) == [0, 2]
    with pytest.raises(ValueError, match="clauses"):
        margin._clauses("one event", clauses)


def test_live_run_requires_original_gallery_and_restores_configuration(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="matching benchmark index"):
        margin.run(tmp_path, tmp_path, None)
    (tmp_path / ".moment-index").touch()
    gallery = [{"file": {"sha256": str(i)}, "asset_id": f"source{i}"} for i in range(16)]
    docs = [
        {"id": i, "title": "item", "source": str(i), "sha256": str(i), "segments": 56 + (i < 3)}
        for i in range(16)
    ]
    index = SimpleNamespace(
        encoder=SimpleNamespace(name=margin._ENCODER),
        documents=lambda who, collection: docs,
        close=lambda: None,
    )
    monkeypatch.setenv("OMNIMIND_ASR_MODEL", "operator-setting")
    monkeypatch.setattr(m, "prepare", lambda path: (gallery, []))
    monkeypatch.setattr(m, "_open_index", lambda path: index)
    monkeypatch.setattr(margin, "_run", lambda collect, encoder, archived: encoder)
    assert margin.run(tmp_path, tmp_path, None) == margin._ENCODER
    docs[0]["title"] = "modified"
    with pytest.raises(ValueError, match="complete"):
        margin.run(tmp_path, tmp_path, None)
    assert os.environ["OMNIMIND_ASR_MODEL"] == "operator-setting"


def test_calibration_sources_do_not_overlap_rolling_and_report_omits_text():
    def observations(prefix, n, negatives):
        values = [_example(f"{prefix}-{i % 3}", 0.8) for i in range(n)]
        values += [_example(f"{prefix}-0", 0.4, negative=True)] * negatives
        return {"peak": values, "margin": values}

    public = observations("a", 105, 22)
    with pytest.raises(ValueError, match="Overlapping"):
        margin._run(lambda split: public, "encoder", False)
    report = margin._run(
        {"public": public, "rolling": observations("b", 28, 2)}.get, "encoder", False
    )
    assert report["public"]["peak"]["metrics"]["dense"]["hit1"] == 105
    assert report["rolling"]["margin"]["dense"]["false_positives"] == 0
    assert "private text" not in str(report)
    assert "a-0" not in str(report)
