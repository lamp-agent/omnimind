"""Scope, location and previous-turn controls for contextual retrieval."""

import json

import pytest

from benchmarks import dialogue_data as data
from benchmarks import dialogue_retrieval as dr


def test_half_open_support_and_disjoint_intervals():
    spans = [data.Span("A", 0, 10), data.Span("A", 10, 20)]
    assert dr._measure(spans, [data.Span("A", 0, 10)])["complete_at_5"]
    assert not dr._measure(spans, [data.Span("A", 9, 11)])["complete_at_5"]
    assert not dr._measure(spans, [data.Span("B", 1, 2)])["any_at_5"]
    mixed = dr._measure(spans, [data.Span("A", 1, 3), data.Span("A", 12, 14)])
    assert mixed["unique_spans_found"] == 2 and mixed["complete_at_5"]
    with pytest.raises(ValueError):
        dr._measure(spans, [])


def test_blend_reserves_only_two_slots_and_discards_duplicates():
    wide = [{"id": i} for i in range(5)]
    local = [{"id": i} for i in [8, 9, 10, 11]]
    assert [h["id"] for h in dr._blend(wide, local)] == [0, 8, 9, 1, 2]
    assert dr._blend(wide, wide) == wide
    assert dr._blend(wide, []) == wide
    assert dr._blend([], local) == local
    assert [h["id"] for h in dr._blend(wide, [wide[0], local[0]])] == [0, 8, 1, 2, 3]


def test_repeated_observations_stay_in_one_dialogue():
    paired = dr._paired({"a": [3, 3], "b": [-1, 1]})
    assert paired["dialogues"] == 2 and paired["difference"] == 0.5
    assert paired["percentile_95"] == [-1, 1]


def test_public_counts_without_source_content(tmp_path, monkeypatch):
    a = "Orchid opens Monday. Admission costs ten silver coins."
    b = "The shuttle leaves on Thursday at 10."
    previous = data.Span("alpha", 0, 19)
    price = data.Span("alpha", a.index("Admission"), len(a))
    next_stop = data.Span("bravo", 0, len(b))
    corpus = data.Dataset(
        {"alpha": a, "bravo": b},
        (
            data.Turn("d.1", 1, "Where is Orchid?", (), (previous,), "first"),
            data.Turn("d.1", 3, "Admission costs?", (previous,), (price,), "same_document"),
            data.Turn(
                "d.1",
                5,
                "When does the shuttle leave?",
                (price,),
                (next_stop,),
                "switched_document",
            ),
            data.Turn("d.1", 7, "The shuttle?", (next_stop,), (next_stop,), "same_document"),
            data.Turn("d.1", 9, "When?", (next_stop,), (), "no_solution"),
        ),
        {"with_previous": 3},
    )
    monkeypatch.setattr(data, "load", lambda root: corpus)
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "live"))
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "not-used")
    result = dr.evaluate(tmp_path)
    assert result["aggregate"]["new_spans"]["given_only"]["complete_at_5"] == 1
    assert result["aggregate"]["switched_document"]["given_only"]["any_at_5"] == 0
    assert result["aggregate"]["shared_span"]["given_only"]["any_at_5"] == 1
    assert result["aggregate"]["all"]["given_blend"]["complete_at_5"] == 3
    assert result["diagnostics"]["questions"] == 3
    assert not (tmp_path / "live").exists()
    public = json.dumps(result)
    assert all(x not in public for x in ("alpha", "bravo", "d.1", "Orchid", "shuttle"))
    assert result == dr.evaluate(tmp_path)
