"""Keep history ranking turn-local, user-only and within the five-hit budget."""

import json

import pytest

from benchmarks import dialogue_data as data
from benchmarks import dialogue_history as history


def test_slots_skip_duplicates_and_backfill_from_current_first():
    hits = [{"id": i} for i in range(10)]
    current = hits[:5]
    prior = [*hits[:2], *hits[5:8]]
    assert history._reserve((current, 2), (prior, 3)) == current[:2] + prior[2:]
    assert history._reserve((current, 2), (current[:2], 3)) == current
    assert history._reserve(([], 2), (prior, 3)) == prior
    assert history._reserve((current[:1], 2), (prior, 3)) == prior
    assert history._reserve(([], 2), ([], 3)) == []


def test_dialogues_do_not_leak_and_no_future_question_is_visible():
    class Search:
        def __init__(self):
            self.calls = []

        def search_history(self, reader, q, prior_questions, limit):
            if q == "five":
                assert prior_questions == ["two", "three", "four"]
            assert q not in prior_questions
            assert limit == 5
            return []

        def search(self, reader, q, limit):
            assert limit == 5
            self.calls.append(q)
            return []

    fixture = Search()
    inputs = [
        ("a", 1, "one"),
        ("a", 3, "two"),
        ("b", 1, "elsewhere"),
        ("a", 4, "three"),
        ("a", 5, "four"),
        ("a", 7, "five"),
    ]
    rows = history._rank(fixture, inputs, {}, {})
    assert fixture.calls == [
        "one",
        "two",
        "two\none",
        "elsewhere",
        "three",
        "three\ntwo",
        "three\ntwo\none",
        "four",
        "four\nthree",
        "four\nthree\ntwo\none",
        "five",
        "five\nfour",
        "five\nfour\nthree\ntwo",
    ]
    assert len(rows) == 6
    with pytest.raises(ValueError, match="turn order"):
        history._rank(fixture, inputs + [("a", 1, "again")], {}, {})


def test_tool_query_length_includes_line_separators():
    assert len(history._queries("z", ["a" * 2046])[2]) == 2048
    for previous in [["a" * 2047], [" "]]:
        with pytest.raises(ValueError, match="limits"):
            history._queries("z", previous)


def test_history_empty_wrong_and_current_source(tmp_path, monkeypatch):
    a = "Orchid opens on Monday. Admission is free."
    b = "Board the shuttle near the entrance."
    ref = data.Span("alpha", 0, 6)
    other = data.Span("beta", 10, 17)
    dataset = data.Dataset(
        {"alpha": a, "beta": b},
        (
            data.Turn("visit", 1, "Orchid", (), (ref,), "first"),
            data.Turn("visit", 3, "Orchid entrance", (ref,), (ref,), "same_document"),
            data.Turn("visit", 5, "shuttle", (ref,), (other,), "switched_document"),
            data.Turn("visit", 7, "Meals", (other,), (), "no_solution"),
        ),
        {"with_previous": 2},
    )
    monkeypatch.setattr(data, "load", lambda _: dataset)
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "unavailable")
    result = history.evaluate(tmp_path)
    for method in history.METHODS:
        assert result["aggregate"]["all"][method]["questions"] == 2
    primary = history.PROTOCOL["primary"]
    assert result["aggregate"]["switched_document"][primary]["complete_at_5"] == 1
    assert result["aggregate"]["shared_span"][primary]["complete_at_5"] == 1
    assert result["paired"]["all_vs_predicted_blend"]["dialogues"] == 1
    assert all(word not in json.dumps(result) for word in ("Orchid", "alpha", "shuttle", "visit"))
    with pytest.raises(ValueError, match="Incomplete ranking"):
        history._score({}, dataset)
