"""Exact extract contracts. No model downloads, remote inference or private samples."""

import math
from types import SimpleNamespace

import httpx
import pytest
from pydantic import ValidationError

from omnimind import span_reader
from omnimind.answer import answer
from omnimind.core import KnowledgeBase
from omnimind.server import Answer, create_app
from omnimind.span_model import SpanResult
from omnimind.types import Principal

WHO = Principal("local", frozenset({"open", "two"}), True)


def _hit(name, text, collection="open"):
    return {"id": name, "title": name, "text": text, "collection": collection}


class Store:
    def __init__(self, *hits):
        self.hits = list(hits)

    def search(self, who, query, *, collection, limit):
        assert who is WHO and limit == 16
        return [h for h in self.hits if not collection or h["collection"] == collection][:limit]

    def related(self, who, evidence_id, limit):
        assert who is WHO and limit == 6
        return [_hit("closed", "Forbidden context", "two"), _hit("linked", "Room 813")]


@pytest.fixture(autouse=True)
def profile(monkeypatch):
    for key in (
        "ACCESS_FILE",
        "ANSWER_HOPS",
        "SPAN_MIN_MARGIN",
        "ANSWER_URL",
        "SPAN_PATH",
        "TENANT",
    ):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "span")
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")


def _replace(monkeypatch, predict):
    monkeypatch.setattr(span_reader, "_model", lambda: SimpleNamespace(predict=predict))


def _match(piece, value, score):
    at = piece.rindex(value)
    return SpanResult(value, at, at + len(value), score, 1.0)


def test_exact_offsets_not_first_occurrence_or_utf16(monkeypatch):
    text = "🏙️预告周日，原定周一，实际安排周日。"
    _replace(monkeypatch, lambda _q, cs: [_match(cs[0], "周日", 10.0)])
    result = answer(Store(_hit("a", text)), WHO, "活动安排在哪天？")
    assert result["answer"] == "周日 [1]"
    assert result["supports"] == [
        {"citation": 1, "start": text.rindex("周日"), "end": len(text) - 1, "quote": "周日"}
    ]


def test_trim_long_transcript_keeps_original_offsets(monkeypatch):
    text = "A long transcript.\n" * 210 + "Pluto summer workshop begins Tuesday."
    _replace(monkeypatch, lambda q, cs: [_match(cs[0], "Tuesday", 10.0)])
    result = answer(Store(_hit("a", text)), WHO, "When does the Pluto summer workshop begin?")
    assert result["supports"][0]["start"] == text.index("Tuesday")


def test_confidence_and_graph_expansion_do_not_escape_collection(monkeypatch):
    def infer(q, cs):
        assert "Forbidden context" not in cs
        assert len(cs) <= 8 and len(set(cs)) == len(cs)
        return [_match(c, "813", 12.0) if "813" in c else None for c in cs]

    _replace(monkeypatch, infer)
    kb = Store(*(_hit(str(i), f"Office {i}") for i in range(10)), _hit("y", "", "two"))
    assert answer(kb, WHO, "Which room?", collection="open")["supports"] == []
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    reply = answer(kb, WHO, "Which room?", collection="open")
    assert reply["citations"][0]["id"] == "linked"
    assert reply["supports"][0]["quote"] == "813"
    monkeypatch.setenv("OMNIMIND_SPAN_MIN_MARGIN", "12")
    assert answer(kb, WHO, "Which room?", collection="open")["grounded"] is False


@pytest.mark.parametrize("value", ["-1", "nan", "inf", "abc"])
def test_configuration_errors_are_distinct(monkeypatch, value):
    monkeypatch.setenv("OMNIMIND_SPAN_MIN_MARGIN", value)
    with pytest.raises(ValueError):
        answer(Store(), WHO, "Where is the museum?")


def test_offline_inference_only_and_no_fabricated_span(monkeypatch):
    kb = Store(_hit("x", "Try Friday"))
    with pytest.raises(RuntimeError, match="SPAN_PATH"):
        answer(kb, WHO, "Which day?")
    with pytest.raises(ValueError, match="1024"):
        answer(kb, WHO, "X" * 1025)
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "https://example.invalid/chat")
    with pytest.raises(RuntimeError, match="ANSWER_URL"):
        answer(kb, WHO, "Which day?")
    monkeypatch.delenv("OMNIMIND_ANSWER_URL")
    for result in [SpanResult("Sunday", 4, 10, 11, 0), SpanResult("Friday", 4, 10, math.inf, 0)]:
        _replace(monkeypatch, lambda q, cs, s=result: [s])
        with pytest.raises(RuntimeError, match="offsets"):
            answer(kb, WHO, "Which day?")


@pytest.mark.parametrize(("value", "margin"), [("Try", 42), ("[12]", 42), ("Friday", 7.99)])
def test_no_echo_citation_marker_or_weak_evidence(monkeypatch, value, margin):
    _replace(monkeypatch, lambda q, cs: [_match(cs[0], value, 1 + margin)])
    reply = answer(Store(_hit("a", "Try Friday [12]")), WHO, "When should we try?")
    assert not reply["grounded"] and not reply["supports"] and not reply["citations"]


@pytest.mark.asyncio
async def test_http_projection_reopens_exact_source_and_validates_end(monkeypatch, tmp_path):
    source = tmp_path / "notice.txt"
    source.write_text("📌 The summer workshop opens on Friday.", encoding="utf-8")
    kb = KnowledgeBase(tmp_path / "library")
    kb.ingest(WHO, source, "open")
    _replace(monkeypatch, lambda q, cs: [_match(cs[0], "Friday", 10.0)])
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 3124))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        assert (await api.get("status")).json()["answer_reader"] == "span"
        response = await api.post("answer", json={"query": "When does the summer workshop open?"})
        body = response.raise_for_status().json()
        support = body["supports"][0]
        cid = body["citations"][support["citation"] - 1]["id"]
        evidence = (await api.get(f"evidence/{cid}")).raise_for_status().json()
        assert support["start"] == evidence["text"].index("Friday")
        assert evidence["text"][support["start"] : support["end"]] == support["quote"] == "Friday"
        for bad in (dict(citation=2), dict(end=len(evidence["text"]) + 100), dict(quote="Sunday")):
            with pytest.raises(ValidationError):
                Answer.model_validate(dict(body, supports=[dict(support, **bad)]))
