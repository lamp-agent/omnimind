"""Synthetic checks for threshold fitting and full-query video abstention."""

import json
from dataclasses import replace
from decimal import Decimal

import pytest

from benchmarks import moment as m
from benchmarks import moment_calibration as cal


def observation(peak, source, positive=True, *, present=True):
    gold = (m.Span(source, 0, 3),) if positive else ()
    query = m.Query("private example", "aerospace", "public", 1 if positive else 3, gold)
    trial = m._score(query, [m.Span(source, 0, 3)])
    return cal.Observation(source, present, peak, trial)


def test_fit_positive_only_keeps_equal_scores_and_all_denominators():
    rows = [
        observation(0.3, "A"),
        observation(0.6, "B"),
        observation(0.6, "C"),
        observation(0.4, "B", False),
        observation(0.7, "missing", False, present=False),
    ]
    report = cal.summarize(rows, [Decimal(".5")], [0.6])
    fitted = report["calibration"][0]
    assert fitted["min_query_score"] == 0.6
    assert fitted["metrics"] == report["fixed"][0]["metrics"]
    assert fitted["metrics"]["dense"] == {
        "positive_returned": 2,
        "hit1": 2,
        "hit5": 2,
        "false_positives": 1,
        "false_positives_source_present": 0,
    }
    assert report["positive"] == 3 and report["negative"] == 2
    assert report["negative_source_present"] == 1
    assert cal.fit(rows, Decimal(".05")) == 0
    assert cal.fit(rows[:-2], Decimal(".5")) == 0.6
    assert cal.summarize([rows[1], observation(0.6, "A", False)], [], [0.4])["auroc"] == 0.5
    with pytest.raises(ValueError, match="answerable"):
        cal.fit(rows[-2:], Decimal(".1"))


def test_leave_one_source_out_groups_positives_and_related_negatives():
    rows = [
        observation(0.1, "A"),
        observation(0.2, "A"),
        observation(0.9, "B"),
        observation(0.3, "A", False),
    ]
    result = cal.summarize(rows, [Decimal(".5")], [])["calibration"][0]
    assert result["metrics"]["dense"]["false_positives"] == 1
    # Both low scores from source A must be removed before calibrating its near miss.
    held = result["leave_one_source_out"]["dense"]
    assert held["false_positives"] == 0 and held["hit5"] == 1


def test_full_query_score_controls_ordered_paths_and_preserves_privacy():
    query = m.Query(
        "first event then another", "aerospace", "public", 4, (m.Span("private asset", 0, 4),)
    )
    negative = m.Query("private negative", "aerospace", "public", 3, ())

    class KB:
        def search(self, who, text, **kwargs):
            assert text in (query.text, negative.text)
            assert who == m.PRINCIPAL and kwargs == {
                "collection": "moments",
                "modalities": ["audio", "video"],
                "mode": "dense",
                "limit": 5,
            }
            return [dict(document_id="private document", start=0, end=1, score=0.7)]

        def moments(self, who, text, **kwargs):
            assert text in (query.text, negative.text)
            assert who == m.PRINCIPAL and kwargs == {"collection": "moments", "limit": 5}
            return [dict(document_id="private document", start=0, end=4, score=0.99)]

    ids = {"private document": "private asset"}
    metadata = [(negative.text, "omitted source")]
    rows = cal.collect(KB(), ids, [query, negative], metadata, True)
    report = cal.summarize(rows, [], [0.7, 0.75])
    equal, higher = report["fixed"]
    assert equal["metrics"]["ordered"]["hit1"] == 1
    assert equal["metrics"]["dense"]["hit1"] == 0
    assert higher["metrics"]["ordered"]["hit1"] == 0
    assert higher["metrics"]["ordered"]["false_positives"] == 0
    encoded = json.dumps(report)
    for secret in (
        query.text,
        negative.text,
        "private document",
        "private asset",
        "omitted source",
    ):
        assert secret not in encoded
    with pytest.raises(ValueError, match="Unmatched"):
        cal.collect(KB(), ids, [negative], [], False)
    with pytest.raises(ValueError, match="Unexpected"):
        cal.collect(KB(), ids, [query], metadata, False)


def test_failed_prediction_is_not_a_successful_rejection():
    row = observation(0.4, "x", False)
    empty = replace(row, peak=0, dense=m._score(row.dense.query, []))
    report = cal.summarize([empty], [], [0.75])
    assert report["baseline"]["dense"]["false_positives"] == 0
    failed = replace(row, dense=m._score(row.dense.query, None))
    with pytest.raises(ValueError, match="Incomplete"):
        cal.summarize([failed], [], [0.75])
    with pytest.raises(ValueError, match="Invalid dense"):
        cal.summarize([replace(row, peak=float("nan"))], [], [0.75])


@pytest.mark.parametrize(
    "opts",
    [
        [],
        ["--split", "rolling", "--fit", ".05"],
        ["--fit", "nan"],
        ["--fit", "bad"],
        ["--fit", "0"],
        ["--fit", "1"],
        ["--fixed", "-1"],
        ["--fixed", "inf"],
    ],
)
def test_cli_rejects_invalid_or_leaky_settings_before_opening_index(opts):
    with pytest.raises(SystemExit):
        cal.main(["--index", "missing", *opts])


def test_cli_uses_only_selected_questions_and_complete_existing_gallery(tmp_path, monkeypatch):
    monkeypatch.setattr(cal.os, "environ", cal.os.environ.copy())
    index = tmp_path / "cache"
    index.mkdir()
    (index / ".moment-index").touch()
    output = tmp_path / "out.json"
    args = ["--index", str(index), "--output", str(output), "--split", "rolling", "--fixed", ".75"]
    public = observation(0.8, "video").dense.query
    held = replace(public, text="validation", split="rolling")
    videos = [{"asset_id": "video", "file": {"sha256": "digest"}}]
    monkeypatch.setattr(m, "prepare", lambda _: (videos, [public, held]))
    monkeypatch.setattr(cal, "_negative_sources", lambda *_: [])

    class Catalog:
        encoder = type("Stub", (), {"name": "fixture"})()

        def documents(self, *args):
            return [dict(id="id", source="digest", sha256="digest", title="item", segments=1)]

        def search(self, who, text, **kwargs):
            assert text == "validation"
            return [dict(document_id="id", start=0, end=3, score=0.8)]

        def close(self):
            pass

    monkeypatch.setattr(m, "_open_index", lambda _: Catalog())
    cal.main(args)
    result = json.loads(output.read_bytes())
    assert result["results"]["positive"] == 1
    assert result["results"]["calibration"] == []
    assert result["results"]["fixed"][0]["metrics"]["dense"]["hit1"] == 1
    assert "validation" not in output.read_text() and "digest" not in output.read_text()
    with pytest.raises(SystemExit):
        cal.main(args)
    monkeypatch.setattr(Catalog, "documents", lambda *_: [])
    with pytest.raises(ValueError, match="gallery"):
        cal.main(["--index", str(index), "--fixed", ".75"])
