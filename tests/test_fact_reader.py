"""Short fact contracts. No endpoint, model files or benchmark questions required."""

import json

import pytest

from omnimind import fact_reader
from omnimind.answer import _abstain, answer, reader_mode
from omnimind.types import Principal

WHO = Principal("a", frozenset({"shared", "other"}))
QUESTION = "Which room hosts the seminar?"
URL = "http://127.0.0.1:19080/v1/chat/completions"


def hit(uid, text, **extra):
    return {
        "id": uid,
        "document_id": "doc",
        "version": 2,
        "collection": "shared",
        "text": text,
        **extra,
    }


class Store:
    def __init__(self, *hits, leads=(), neighbors=()):
        self.hits = hits
        self.leads = leads
        self.neighbors = neighbors

    def search(self, who, query, *, collection, limit):
        assert who is WHO and collection == "shared" and limit == 16
        return list(self.hits[:limit])

    def segments(self, who, doc, *, limit):
        assert who is WHO and doc == "doc" and 1 <= limit <= 3
        return list(self.leads[:limit])

    def related(self, who, uid, *, limit):
        assert who is WHO and limit == 6
        return list(self.neighbors[:limit])


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "fact")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", URL)
    monkeypatch.delenv("OMNIMIND_ANSWER_HOPS", raising=False)
    requests = []
    responses = []

    def request(url, query, passages, *, instruction, response_format, max_tokens):
        assert url == URL
        schema = response_format["json_schema"]
        assert response_format["type"] == "json_schema" and schema["strict"] is True
        assert schema["schema"]["additionalProperties"] is False
        requests.append((query, [part.quote for part in passages], schema["name"], max_tokens))
        return responses.pop(0)

    monkeypatch.setattr(fact_reader, "_request", request)
    return requests, responses


def proposal(value="T80", index=1):
    return json.dumps({"status": "explicit", "answer": value, "index": index})


def ask(store, limit=6):
    return answer(store, WHO, QUESTION, collection="shared", limit=limit)


def test_anchor_is_in_selected_piece_and_review_is_local(calls):
    requests, responses = calls
    responses.extend([proposal(index=2), '{"direct":true}'])
    text = "The old room was T80. " + "🔹" * 520 + "\nThe seminar now meets in T80."
    source = hit("a", text)
    out = ask(Store(source, hit("b", "The other lecture uses T80.")))
    start = text.rindex("T80")
    assert out == {
        "grounded": True,
        "citations": [source],
        "answer": "T80 [1]",
        "supports": [{"citation": 1, "quote": "T80", "start": start, "end": start + 3}],
    }
    first, second = requests
    assert first[0] == QUESTION and first[2:] == ("answer_fact", 96)
    assert first[1][1] == "The seminar now meets in T80."
    assert json.loads(second[0]) == {"question": QUESTION, "proposed answer": "T80"}
    assert second[1:] == ([text[start - 480 :]], "support_check", 32)


@pytest.mark.parametrize(
    "text,value",
    [
        ("T80 and T80", "T80"),
        ("aaaa", "aaa"),
        ("2028", "20"),
        ("２０２８", "２０"),
        ("١٢٣٤", "٣٤"),
        ("T80２", "T80"),
        ("T801", "T80"),
        ("-13", "13"),
        ("−13", "13"),
        ("－１３℃", "１３"),
        ("＋１３", "１３"),
        ("１０．４５", "１０"),
        ("１０．４５", "４５"),
        ("١٠٫٤٥", "١٠"),
        ("١٬٠٠٠", "٠٠٠"),
        ("10.45", "10"),
        ("10.45", "45"),
        ("1,000", "000"),
        ("ABC_T80", "T80"),
        ("T80 [2]", "T80 [2]"),
        ("<b>T80</b>", "<b>T80</b>"),
        ("https://wrong", "https://wrong"),
        ("A\u202eB", "A\u202eB"),
        ("A\nB", "A\nB"),
        ("Which room", "Which room"),
        ("T80", "t80"),
        ("🙅", "🙅"),
    ],
)
def test_ambiguous_invented_or_partial_value_never_reaches_judge(calls, text, value):
    requests, responses = calls
    responses.extend([proposal(value), '{"direct":true}'])
    assert ask(Store(hit("a", text))) == _abstain(QUESTION)
    assert len(requests) == 1


@pytest.mark.parametrize(
    "text,value,start",
    [
        ("📌研讨会在２０２８室。", "２０２８", 5),
        ("📌温度为－１０．４５℃。", "－１０．４５", 4),
        ("房间１２，３４已订。", "１２", 2),
        ("١٬٠٠٠٫٥", "١٬٠٠٠٫٥", 0),
    ],
)
def test_whole_number_keeps_original_offsets(calls, text, value, start):
    calls[1].extend([proposal(value), '{"direct":true}'])
    out = ask(Store(hit("a", text)))
    assert out["answer"] == f"{value} [1]"
    assert out["supports"] == [
        {"citation": 1, "quote": value, "start": start, "end": start + len(value)}
    ]


@pytest.mark.parametrize(
    "raw",
    [
        "not JSON",
        '{"status":"missing","answer":"T80","index":1}',
        '{"status":"explicit","answer":"T80","index":1,"extra":"yes"}',
        '{"status":"explicit","answer":"T80","index":true}',
        proposal(index=0),
        proposal(index=3),
        proposal(index=2),
        proposal("A" * 241),
    ],
)
def test_reject_invalid_choice_and_wrong_excerpt_even_if_other_hit_matches(calls, raw):
    calls[1].append(raw)
    assert ask(Store(hit("a", "T80"), hit("b", "T42"))) == _abstain(QUESTION)
    assert len(calls[0]) == 1


@pytest.mark.parametrize(
    "raw",
    [
        '{"direct":false}',
        '{"direct":1}',
        '{"direct":"true"}',
        '{"direct":true,"index":1}',
        "bad response",
    ],
)
def test_second_check_must_be_strict_true(calls, raw):
    calls[1].extend([proposal(), raw])
    assert ask(Store(hit("a", "T80"))) == _abstain(QUESTION)
    assert len(calls[0]) == 2


def test_only_same_revision_leads_and_requested_collection_neighbors(calls, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    kb = Store(
        hit("a", "Seminar"),
        hit("b", "forbidden", collection="other"),
        leads=[
            hit("rev", "old", version=1),
            hit("doc", "other", document_id="bad"),
            hit("intro", "Welcome"),
        ],
        neighbors=[
            hit("hidden", "no", collection="other"),
            hit("a", "Seminar"),
            hit("link", "Room T80"),
        ],
    )
    calls[1].extend([proposal(index=3), '{"direct":true}'])
    assert ask(kb)["citations"][0]["id"] == "link"
    assert calls[0][0][1] == ["Welcome", "Seminar", "Room T80"]


def test_long_leads_leave_room_for_hit_and_budget_is_utf8(calls):
    kb = Store(hit("seed", "主讲厅 T80"), leads=[hit(str(i), "人" * 1150) for i in range(3)])
    calls[1].extend([proposal(), '{"direct":true}'])
    assert ask(kb)["grounded"]
    excerpts = calls[0][0][1]
    assert excerpts[0] == "主讲厅 T80" and sum(len(s.encode()) for s in excerpts) <= 6600


def test_single_chunk_limit_preserves_seed_and_no_hits_no_request(calls):
    assert ask(Store()) == _abstain(QUESTION)
    assert not calls[0]
    calls[1].extend([proposal(), '{"direct":true}'])
    kb = Store(hit("seed", "T80"), leads=[hit("lead", "Introduction")])
    assert ask(kb, limit=1)["grounded"]
    assert calls[0][0][1] == ["T80"]


def test_missing_endpoint_fails_before_retrieval(calls, monkeypatch):
    monkeypatch.delenv("OMNIMIND_ANSWER_URL")
    with pytest.raises(RuntimeError, match="OMNIMIND_ANSWER_URL"):
        reader_mode()
    assert not calls[0]
