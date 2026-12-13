"""Synthetic, offline checks of the MultiDoc2Dial validation reader."""

from __future__ import annotations

import hashlib
import json
import zipfile

import pytest

from benchmarks import dialogue_data as data
from benchmarks.dialogue_data import Span, Turn

BODY = "\n🗺️ first\nagain\nagain\n"
SECOND = BODY.rindex("again")
ONE = Span("a", 0, BODY.index("again"))
LAST = Span("a", SECOND, SECOND + 5)


def _doc(name):
    intervals = [(ONE.start, ONE.end), (LAST.start, LAST.end)]
    return {
        "doc_id": name,
        "doc_text": BODY,
        "domain": "test",
        "spans": {
            str(i): {
                "id_sp": str(i),
                "start_sp": start,
                "end_sp": end,
                "text_sp": BODY[start:end],
            }
            for i, (start, end) in enumerate(intervals, 1)
        },
    }


def _user(q="Which one?"):
    # The user's own reference is an annotation. It must never be used as history.
    return {
        "role": "user",
        "utterance": q,
        "da": "query_solution",
        "references": [{"doc_id": "c", "id_sp": "1"}],
    }


def _agent(*refs, act="respond_solution"):
    return {
        "role": "agent",
        "utterance": "Agent response excluded from the current question",
        "da": act,
        "references": [{"doc_id": name, "id_sp": str(i)} for name, i in refs],
    }


def _inputs(*turns):
    rows = [dict(row, turn_id=i) for i, row in enumerate(turns, 1)]
    docs = {"test": {key: _doc(key) for key in "abc"}}
    dialogues = {"test": [{"dial_id": "d", "turns": rows}]}
    return docs, dialogues


def _parse(docs, dialogues):
    return data._parse(
        json.dumps({"doc_data": docs}).encode(),
        json.dumps({"dial_data": dialogues}).encode(),
    )


def test_context_and_gold_are_separate_and_offsets_match_the_actual_occurrence():
    docs, dialogues = _inputs(
        _user(),
        _agent(("a", 2)),
        _user("Keep\tthis\nquestion"),
        _agent(("a", 2), ("a", 1), act="query_condition"),
        _user(),
        _agent(("b", 1)),
    )
    result = _parse(docs, dialogues)
    first, second, third = result.turns
    assert result.documents == dict.fromkeys("abc", BODY)
    assert first == Turn("d", 1, "Which one?", (), (LAST,), "first")
    assert first.gold[0].start != BODY.index("again")
    assert result.documents["a"][LAST.start : LAST.end] == "again"
    assert second == Turn("d", 3, "Keep\tthis\nquestion", (LAST,), (LAST, ONE), "same_document")
    assert second.same_span and not second.new_document
    assert third.previous == second.gold and third.gold[0].doc_id == "b"
    assert third.new_document and not third.same_span
    assert third.transition == "switched_document"
    assert result.counts["multiple_gold_spans"] == result.counts["agent_questions"] == 1
    assert result.counts["with_previous"] == 2
    assert result.counts["gold_spans"] == 4
    assert result.counts["scorable"] == result.counts["user_turns"] == 3
    assert all(type(v) is int for v in result.counts.values())


def test_every_user_is_retained_without_skipping_intervening_turns():
    docs, dialogues = _inputs(
        _user(),
        _agent(("a", 1)),
        _user(),
        _agent(("a", 2)),
        _user(),
        _user(),
        _agent(("a", 1), act="respond_no_solution"),
        _user(),
        _agent(("b", 1)),
        _user(),
        _agent(),
        _user(),
    )
    result = _parse(docs, dialogues)
    items = result.turns
    assert [item.turn_id for item in items] == [1, 3, 5, 6, 8, 10, 12]
    assert [item.transition for item in items] == [
        "first",
        "same_document",
        "no_reply",
        "no_solution",
        "no_previous",
        "no_gold",
        "no_reply",
    ]
    assert not items[1].same_span and not items[1].new_document
    assert items[2].previous == (LAST,) and not items[2].gold
    assert not items[3].previous and not items[3].gold
    assert not items[4].previous and not items[4].new_document
    assert not items[6].previous
    counts = result.counts
    assert counts["excluded"] == 4 and counts["scorable"] == 3
    assert counts["next_user"] == counts["end_of_dialogue"] == 1
    assert counts["previous_no_solution"] == 1
    assert counts["same_document_new_spans"] == counts["with_previous"] == 1
    assert sum(counts[k] for k in data.TRANSITIONS) == len(items)


def test_dialogue_boundaries_agent_sequences_and_mixed_sources():
    docs, dialogues = _inputs(
        _user(),
        _agent(("a", 1)),
        _agent(("a", 2), ("b", 1)),
        _user(),
        _agent(("a", 2), ("c", 1)),
    )
    dialogues["test"].append({"dial_id": "second", "turns": dialogues["test"][0]["turns"][:2]})
    result = _parse(docs, dialogues)
    first, middle, restarted = result.turns
    assert middle.transition == "mixed" and middle.new_document and middle.same_span
    assert middle.previous[0] == LAST and first.gold != middle.previous
    assert restarted.dialogue_id == "second" and restarted.turn_id == 1
    assert not restarted.previous and restarted.transition == "first"


def test_document_switch_can_return_to_an_earlier_agent_source():
    result = _parse(
        *_inputs(_user(), _agent(("a", 1)), _user(), _agent(("c", 1)), _user(), _agent(("a", 2)))
    )
    assert result.counts["switched_document"] == 2
    # References attached to user utterances do not contribute to this history.
    assert result.counts["switch_to_seen"] == result.counts["switch_to_unseen"] == 1
    assert result.turns[-1].new_document and not result.turns[-1].same_span


@pytest.mark.parametrize(
    ("bad_key", "value"),
    [("end_sp", 1000), ("start_sp", -1), ("start_sp", True), ("id_sp", "2"), ("text_sp", "bad")],
)
def test_validate_even_unreferenced_spans(bad_key, value):
    docs, dialogues = _inputs(_user(), _agent(("a", 2)))
    docs["test"]["b"]["spans"]["1"][bad_key] = value
    with pytest.raises(ValueError, match="span"):
        _parse(docs, dialogues)


def test_invalid_identity_order_or_source_fails_closed():
    docs, dialogues = _inputs(_user(), _agent(("missing", 1)))
    with pytest.raises(ValueError, match="reference"):
        _parse(docs, dialogues)
    docs, dialogues = _inputs(_user(), _agent(("a", 1)))
    dialogues["test"][0]["turns"][1]["turn_id"] = 1
    with pytest.raises(ValueError, match="order"):
        _parse(docs, dialogues)
    docs, dialogues = _inputs(_user(), _agent(("a", 1)))
    dialogues["test"] *= 2
    with pytest.raises(ValueError, match="dialogue"):
        _parse(docs, dialogues)
    docs["test"]["a"]["domain"] = "other"
    with pytest.raises(ValueError, match="document"):
        _parse(docs, dialogues)


def test_reject_modified_archives_and_members(tmp_path, monkeypatch):
    archive = tmp_path / "multidoc2dial.zip"
    with zipfile.ZipFile(archive, "w") as writer:
        writer.writestr("docs", b"{}")
    with pytest.raises(ValueError, match="archive"):
        data.load(tmp_path)
    monkeypatch.setattr(data, "ARCHIVE_BYTES", archive.stat().st_size)
    with pytest.raises(ValueError, match="archive"):
        data.load(tmp_path)
    monkeypatch.setattr(data, "ARCHIVE_SHA256", hashlib.sha256(archive.read_bytes()).hexdigest())
    monkeypatch.setattr(data, "MEMBERS", {"docs": (2, "wrong digest")})
    with pytest.raises(ValueError, match="member SHA-256"):
        data.load(tmp_path)
