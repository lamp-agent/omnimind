"""Exercise ranking, ACL-preserving graph expansion and strict chat citations."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from omnimind.answer import answer
from omnimind.types import Principal

USER = Principal("demo", frozenset({"notes", "photos"}))


class Store:
    """A bounded index double; graph neighbors can span authorized collections."""

    encoder = SimpleNamespace(name="local-v1")

    def __init__(self, *hits, links=None):
        self.hits = list(hits)
        self.links = links or {}

    def search(self, who, query, *, collection, limit):
        assert who is USER
        return [h for h in self.hits if not collection or collection == h["collection"]][:limit]

    def related(self, who, evidence_id, limit):
        assert who is USER
        return self.links.get(evidence_id, [])[:limit]


def hit(key, text, title="", collection="notes", **extra):
    return dict(id=key, title=title, text=text, collection=collection, **extra)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("URL", "MODEL", "API_KEY", "HOPS"):
        monkeypatch.delenv(f"OMNIMIND_ANSWER_{name}", raising=False)


def test_extract_exact_sentence_with_locator():
    chunk = hit("h", "演示稿。雪松计划的截止日期是周四。天气晴朗。", page=2)
    result = answer(Store(chunk), USER, "请问雪松计划的截止日期是什么？")
    assert result == {
        "answer": "雪松计划的截止日期是周四。 [1]",
        "citations": [chunk],
        "grounded": True,
    }


def test_filter_conflicting_year_and_handle_headings():
    older = hit("a", "Aurora annual revenue in 2020 was $60.")
    new = hit("b", "Aurora annual revenue 2021\n$110.")
    result = answer(Store(older, new), USER, "What was Aurora annual revenue in 2021?")
    assert result["grounded"]
    assert result["citations"] == [new]
    assert "$110" in result["answer"] and "$60" not in result["answer"]


@pytest.mark.parametrize(
    ("query", "segments"),
    [
        ("Which team?", []),
        ("2024 fall meeting date", [hit("x", "2023 fall meeting date was September 2.")]),
        ("Aurora project budget?", [hit("a", "The Aurora Project is in Tokyo.")]),
        ("海洋工程的造价是多少？", [hit("a", "海洋工程即将开始。")]),
        ("Open day?", [hit("a", "", "Open day", modality="image")]),
        ("Open day?", [hit("a", "Other notes", "Open day")]),
        ("What is the meeting code?", [hit("x", "What is the meeting code?")]),
        ("Where is it?", [hit("a", "Where is it? No idea.")]),
    ],
)
def test_refusal_for_insufficient_or_irrelevant_evidence(query, segments):
    result = answer(Store(*segments), USER, query)
    assert not result["grounded"]
    assert not result["citations"]


def test_merge_two_sources_with_same_subject_and_avoid_extra_repeats():
    date = hit("x", "Orchid opens on Tuesday.", page=4)
    room = hit("y", "Orchid venue is Room 7.", start=37.2, end=48.7)
    reply = answer(Store(date, date, room), USER, "When does Orchid open and what is its venue?")
    assert reply["grounded"]
    assert "[1]" in reply["answer"] and "[2]" in reply["answer"]
    assert {p["id"] for p in reply["citations"]} == {"x", "y"}
    assert not answer(Store(date, room), USER, "Orchid opening and venue", limit=1)["grounded"]


def test_second_hop_only_when_enabled_and_scope_preserved(monkeypatch):
    start = hit("x", "The winner of the Lantern award is Atlas.")
    linked = hit("y", "Atlas has director Mira.")
    other = hit("z", "The Lantern award director is not public.", collection="photos")
    kb = Store(start, links={"x": [other, linked]})
    question = "Who is the director of the Lantern award winner?"
    assert not answer(kb, USER, question, collection="notes")["grounded"]
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    reply = answer(kb, USER, question, collection="notes")
    assert reply["grounded"]
    assert "Mira" in reply["answer"]
    assert reply["citations"] == [start, linked]


def test_invalid_settings(monkeypatch):
    with pytest.raises(ValueError):
        answer(Store(), USER, "  ")
    with pytest.raises(ValueError):
        answer(Store(), USER, "hi", limit=0)
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "3")
    with pytest.raises(ValueError):
        answer(Store(), USER, "hello")


@pytest.fixture
def server(monkeypatch):
    recorder = SimpleNamespace(calls=[], status=200, content="{}")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            recorder.calls.append((self.path, self.headers.get("Authorization"), data))
            self.send_response(recorder.status)
            self.end_headers()
            self.wfile.write(
                json.dumps({"choices": [{"message": {"content": recorder.content}}]}).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Handler) as httpd:
        t = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        t.start()
        monkeypatch.setenv(
            "OMNIMIND_ANSWER_URL", f"http://127.0.0.1:{httpd.server_port}/v1/chat/completions"
        )
        monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "fixture")
        monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "local-fixture")
        try:
            yield recorder
        finally:
            httpd.shutdown()
            t.join(timeout=3)


def test_real_http_roundtrip_minimizes_data_and_builds_indices(server):
    date = hit("a", "Orchid opens on Tuesday.", source="private://a", page=8)
    room = hit("b", "Orchid venue is Room 7.", source="private://b", start=2)
    extra = hit("c", "Unrelated private data.")
    server.content = json.dumps(
        {
            "claims": [
                {
                    "text": "Orchid opens in Room 7 on Tuesday.",
                    "evidence": [
                        {"index": 2, "quote": "Orchid venue is Room 7."},
                        {"index": 1, "quote": "Orchid opens on Tuesday."},
                    ],
                },
                {
                    "text": "Orchid opens on Tuesday.",
                    "evidence": [{"index": 1, "quote": "Orchid opens on Tuesday."}],
                },
            ]
        }
    )
    reply = answer(Store(date, room, extra), USER, "Orchid opens and venue")
    assert reply["grounded"]
    assert (
        reply["answer"] == "Orchid opens in Room 7 on Tuesday. [1][2]\nOrchid opens on Tuesday. [2]"
    )
    assert reply["citations"] == [room, date]
    [(path, auth, data)] = server.calls
    assert path == "/v1/chat/completions" and auth == "Bearer local-fixture"
    assert data["model"] == "fixture" and data["response_format"] == {"type": "json_object"}
    assert "private" not in str(data)
    assert len(json.loads(data["messages"][1]["content"])["excerpts"]) == 2


@pytest.mark.parametrize(
    ("index", "quote", "text"),
    [
        (2, "Orchid", "Orchid"),
        (0, "Orchid", "Orchid"),
        ("1", "Orchid", "Orchid"),
        (1, "to be confirmed", "Orchid to be confirmed"),
        (1, "Orchid", "Orchid on day 9."),
        (1, "Orchid", "Orchid [21]"),
        (1, "Orchid", "Orchid https://example.com"),
        (1, "Orchid", "Click the button"),
    ],
)
def test_reject_invalid_evidence(server, index, quote, text):
    server.content = json.dumps(
        {"claims": [{"text": text, "evidence": [{"index": index, "quote": quote}]}]}
    )
    result = answer(Store(hit("h", "Orchid blooms.")), USER, "Orchid")
    assert not result["grounded"] and not result["citations"]


def test_refusal_and_transport_errors_are_distinct(server):
    kb = Store(hit("x", "Orchid blooms in spring."))
    server.content = '{"claims":[]}'
    result = answer(kb, USER, "Orchid")
    assert not result["grounded"] and not result["citations"]
    server.status = 503
    with pytest.raises(RuntimeError, match="Answer provider failed"):
        answer(kb, USER, "Orchid")


def test_no_chat_request_for_insufficient_candidates(server):
    assert not answer(Store(hit("x", "Nothing relevant.")), USER, "Orchid")["grounded"]
    assert server.calls == []


def test_real_scoped_graph_edges_and_evidence(tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    for suffix in ("OCR", "ASR_MODEL", "VLM_MODEL", "VLM_URL"):
        monkeypatch.delenv("OMNIMIND_" + suffix, raising=False)
    kb = KnowledgeBase(tmp_path / "kb")
    writer = Principal(USER.tenant, frozenset({"*"}), True)
    question = "Who is the director of the Lantern award winner?"
    for filename, collection, text in (
        ("event.txt", "notes", "The winner of the Lantern award is [[Atlas]]."),
        ("person.txt", "notes", "[[Atlas]] has director Mira."),
        ("draft.txt", "drafts", "The director of the Lantern award winner is [[Ada]]."),
    ):
        path = tmp_path / filename
        path.write_text(text, encoding="utf-8")
        kb.ingest(writer, path, collection)
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    result = kb.answer(USER, question)
    assert result["grounded"] and "Mira" in result["answer"] and "Ada" not in result["answer"]
    assert len(result["citations"]) == 2
    for cited in result["citations"]:
        assert kb.evidence(USER, cited["id"])["text"] == cited["text"]
        assert cited["collection"] == "notes"
    assert not kb.answer(Principal("empty", frozenset({"*"})), question)["grounded"]


def test_chinese_missing_attribute_on_long_entity():
    candidate = hit("a", "红石音乐学院春季交流会定于周五召开。")
    result = answer(Store(candidate), USER, "红石音乐学院春季交流会的预算是多少？")
    assert not result["grounded"]


def test_unrelated_phrases_cannot_be_pooled():
    candidates = Store(
        hit("a", "The Jupiter club is near our school."),
        hit("b", "The river concert ends at noon."),
    )
    assert not answer(candidates, USER, "Jupiter club river concert?")["grounded"]


def test_synthesis_cannot_discard_question_date(server):
    server.content = json.dumps(
        {
            "claims": [
                {
                    "text": "Orchid revenue is $20.",
                    "evidence": [{"index": 1, "quote": "Orchid revenue is $20."}],
                }
            ]
        }
    )
    result = answer(
        Store(hit("x", "In 2022, Orchid revenue is $20.")), USER, "Orchid revenue in 2026"
    )
    assert not result["grounded"]


def test_script_conversion_keeps_source_spelling():
    source = hit("events", "展覽會的開幕日期是週六。")
    reply = answer(Store(source), USER, "展览会的开幕日期是什么？")
    assert reply["answer"] == source["text"] + " [1]"
    assert reply["citations"] == [source]


@pytest.mark.parametrize("claim", ["Orchid opens on Sunday.", "Orchid never opens on Tuesday."])
def test_semantic_substitutions_are_conservatively_rejected(server, claim):
    server.content = json.dumps(
        {
            "claims": [
                {"text": claim, "evidence": [{"index": 1, "quote": "Orchid opens on Tuesday."}]}
            ]
        }
    )
    result = answer(Store(hit("p", "Orchid opens on Tuesday.")), USER, "When does Orchid open?")
    assert not result["grounded"]


@pytest.mark.parametrize(
    ("question", "statement"),
    [
        (
            "Where was the Atlas keyboard put together?",
            "The Atlas keyboard was put together in Oslo.",
        ),
        (
            "What did the Alpine network go through?",
            "The Alpine network went through two upgrades.",
        ),
        (
            "Where did the Zephyr motor get its name from?",
            "The Zephyr motor got its name from Greek mythology.",
        ),
        ("When was the Elm ledger handed in?", "The Elm ledger was handed in on Tuesday."),
    ],
)
def test_english_action_and_nominal_forms(question, statement):
    result = answer(Store(hit("item", statement)), USER, question)
    assert result["grounded"] and statement in result["answer"]


@pytest.mark.parametrize("attribute", ["value", "owner", "cost"])
def test_code_and_entity_hits_do_not_establish_the_requested_attribute(attribute):
    item = hit("item", "Fixture KP-836 has a green label. The equipment replacement is scheduled.")
    result = answer(Store(item), USER, f"Give the replacement {attribute} for fixture KP-836.")
    assert not result["grounded"]


def test_cross_document_wrong_subject_cannot_fill_a_missing_fact():
    correct = hit("one", "The Northview music festival location is Park Street.")
    wrong = hit("two", "The Seaview music festival attendance was 900.")
    question = "What are the Northview music festival location and attendance?"
    assert not answer(Store(correct, wrong), USER, question)["grounded"]
    other = hit("three", "The Northview music festival attendance was 875.")
    result = answer(Store(correct, wrong, other), USER, question)
    assert result["grounded"]
    assert {h["id"] for h in result["citations"]} == {"one", "three"}


def test_short_paragraph_facts_can_span_nonconsecutive_sentences():
    p = hit(
        "workshop",
        "Coral venue is the red hall. Seating is free. Lunch is optional. Coral tutor is Jun.",
    )
    result = answer(Store(p), USER, "What are the venue and tutor of Coral?")
    assert result["grounded"] and "Jun" in result["answer"] and "red hall" in result["answer"]
    assert result["citations"] == [p]


def test_temporal_change_preserves_old_and_new_from_different_records():
    question = "In my later note, what did I switch my garden pump from and to?"
    old = hit("a", "Before the switch my garden pump was an Iris.", document_id="day1")
    new = hit(
        "b",
        "I swapped the garden pump! The new one is a Marlow.\nOther: irrelevant",
        document_id="day2",
    )
    kb = Store(new, old)
    result = answer(kb, USER, question)
    assert result["citations"] == [old, new]
    assert "Iris" in result["answer"] and "Marlow" in result["answer"]
    assert "irrelevant" not in result["answer"]
    assert not answer(kb, USER, question, limit=1)["grounded"]


def test_current_state_can_reopen_a_fully_matched_historical_record():
    old = hit("a", "The old studio gate is now blue.", document_id="first")
    new = hit("b", "I changed the studio gate to white.\nTomorrow is Friday.", document_id="last")
    result = answer(Store(old, new), USER, "What is the studio gate now?")
    assert result["citations"] == [old, new]
    assert "Friday" not in result["answer"]


@pytest.mark.parametrize(
    "line",
    [
        "I swapped the garden pumpjack for a Marlow.",
        "I never swapped the garden pump.",
        "I might have swapped the garden pump for a Marlow.",
        "Why was the garden pump swapped?",
    ],
)
def test_speculative_or_unrelated_update_does_not_complete_comparison(line):
    old = hit("a", "Before the switch my garden pump was an Iris.", document_id="first")
    other = hit("b", line, document_id="second")
    question = "In the later note, what did I switch my garden pump from and to?"
    assert not answer(Store(old, other), USER, question)["grounded"]
