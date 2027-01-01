"""Ordinary chat, anonymous pairing and exact evidence against the fixed panel."""

import json
import os
import sys
from copy import deepcopy

import pytest

from benchmarks import chat_tickets as chat
from benchmarks.tickets_data import Document, Evidence, Gold, load_panel


@pytest.fixture
def case():
    body = "📘\n故障码: E17\n处理办法: 重选\n故障码: E18\n处理办法: 重选"
    doc = Document(source="guide", tags=["A", "v1"], access="visible", versions=["旧版", body])
    ref = Evidence(
        source=doc.source,
        version=2,
        code_start=body.index("E18"),
        quote_start=body.rindex("处理办法"),
        quote_end=len(body),
    )
    gold = Gold(code="E18", tags=doc.tags, status="consistent", answer="重选", evidence=[ref])
    hit = {
        "id": "segment",
        "document_id": "document",
        "version": 2,
        "source": doc.source,
        "is_current": True,
        "collection": "manuals",
        "modality": "text",
        "text": body[2:],
        "meta": {"char_start": 2, "char_end": len(body)},
    }
    hits = {hit["id"]: hit}
    docs = {hit["document_id"]: doc}
    opened = []

    def resolve(uid):
        opened.append(uid)
        return hits[uid]

    def judge(response):
        return chat._judge(response, gold, docs, set(hits), resolve, {"重选", "旧版"})

    def span(quote, *, first=False, citation=1):
        start = hit["text"].index(quote) if first else hit["text"].rindex(quote)
        return {"citation": citation, "quote": quote, "start": start, "end": start + len(quote)}

    result = {
        "grounded": True,
        "answer": "处理办法: 重选 [1]",
        "citations": [deepcopy(hit)],
        "supports": [span("处理办法: 重选")],
    }
    return result, span, judge, opened, gold, docs, hits


def test_exact_code_and_field_even_when_neighbor_has_the_same_value(case):
    result, span, judge, *_ = case
    assert judge(result) == "supported"
    result["supports"].insert(0, span("E18"))
    assert judge(result) == "supported"
    result["answer"] = "重选 [1]"
    result["supports"] = [span("重选"), span("E18")]
    assert judge(result) == "supported"
    for unsupported in (
        [],
        [span("E18")],
        [span("重选", first=True)],
        [span("重选"), span("E17")],
        [span("重选"), span("故障码: E18")],
        [span("重选"), span("E18"), span("E18")],
        [span("重")],
        [span("重选") | {"start": False}],
        [span("重选") | {"quote": "错误"}],
        [span("重选", citation=True)],
    ):
        result["supports"] = unsupported
        assert judge(result) == "unsupported"


def test_even_identical_codes_and_values_must_belong_to_one_entry(case):
    result, span, judge, _, gold, docs, hits = case
    body = docs["document"].versions[-1].replace("E17", "E18")
    docs["document"].versions[-1] = body
    hits["segment"]["text"] = result["citations"][0]["text"] = body[2:]
    gold.evidence.append(
        Evidence(
            source="guide",
            version=2,
            code_start=body.index("E18"),
            quote_start=body.index("处理办法"),
            quote_end=body.rindex("\n故障码"),
        )
    )
    result["supports"] = [span("E18", first=True), span("重选")]
    assert judge(result) == "unsupported"
    result["supports"][1] = span("重选", first=True)
    assert judge(result) == "supported"


def test_each_citation_needs_its_own_correct_reopened_evidence(case):
    result, span, judge, opened, gold, docs, hits = case
    docs["second"] = docs["document"].model_copy(update={"source": "other"})
    gold.evidence.append(gold.evidence[0].model_copy(update={"source": "other"}))
    hits["more"] = hits["segment"] | {"id": "more", "document_id": "second", "source": "other"}
    assert judge(result) == "supported"  # One complete source is enough.
    result["citations"].append(deepcopy(hits["more"]))
    result["answer"] += "[2]"
    assert judge(result) == "unsupported"
    result["supports"].append(span("重选", citation=2))
    assert judge(result) == "supported"
    for change in (
        {"id": "unknown"},
        {"id": "segment"},
        {"is_current": False},
        {"version": 1},
        {"meta": {"char_start": 0}},
        {"text": "重选"},
    ):
        result["citations"][1] = hits["more"] | change
        assert judge(result) == "unsupported"
        assert opened[-2:] == ["segment", result["citations"][1]["id"]]
    result["citations"][1] = hits["more"]
    hits["more"]["is_current"] = False
    assert judge(result) == "unsupported"


@pytest.mark.parametrize(
    "wrong",
    ["重选", "重选 [2]", "重选 [1][1]", "重选后重启 [1]", "故障码: E18\n处理办法: 重选 [1]"],
)
def test_answer_must_be_only_the_target_with_matching_markers(case, wrong):
    result, _, judge, *_ = case
    assert judge(result | {"answer": wrong}) in {"wrong_answer", "unsupported"}


def test_refusals_cannot_include_a_remedy_or_a_reference(case):
    result, _, judge, opened, gold, *_ = case
    gold.answer = None
    gold.status = "conflict"
    assert judge(result) == "wrong_answer"
    refusal = dict(grounded=False, citations=[], supports=[], answer="手册不一致，请先核对")
    assert judge(refusal) == "refused"
    assert judge(refusal | {"answer": "缺少型号或固件版本，请补齐后再试"}) == "refused"
    for change in (
        {"answer": "建议重选"},
        {"answer": "处理办法：其他内容"},
        {"answer": "缺资料 [1]"},
        {"answer": ""},
        {"grounded": 0},
        {"supports": result["supports"]},
        {"citations": result["citations"]},
    ):
        assert judge(refusal | change) == "invalid"
    assert opened == ["segment", "segment"]


def test_real_dev_chat_receives_only_the_question_and_collection(monkeypatch):
    groups = load_panel(None, "dev")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "unused")
    monkeypatch.setenv("OMNIMIND_ENCODER", "unused")
    called = []
    answer = chat.KnowledgeBase.answer

    def record(kb, who, question, **options):
        assert who == chat._READER and options == {"collection": "manuals"}
        assert "OMNIMIND_ANSWER_URL" not in os.environ
        called.append(question)
        return answer(kb, who, question, **options)

    monkeypatch.setattr(chat.KnowledgeBase, "answer", record)
    report = chat.evaluate(split="dev")
    assert os.environ["OMNIMIND_ENCODER"] == "unused"
    assert called == sorted(t.question for g in groups for t in g.tickets)
    assert len(report["outcomes"]) == len(called) == 19
    summary = report["summary"]
    assert (summary["positives"], summary["nulls"], summary["conflicts"]) == (7, 12, 2)
    raw = json.dumps(report, ensure_ascii=False)
    for group in groups:
        assert group.group not in raw
        for doc in group.documents:
            assert doc.source not in raw and all(body not in raw for body in doc.versions)
        for ticket in group.tickets:
            assert ticket.question not in raw
            if ticket.gold.answer:
                assert ticket.gold.answer not in raw


def test_pairing_counts_regressions_and_checks_inputs(tmp_path, monkeypatch):
    tickets = chat._tickets(load_panel(None, "holdout"))
    old = ["refused"] * len(tickets)
    new = old.copy()
    positives = [i for i, t in enumerate(tickets) if t.gold.answer]
    nulls = [i for i, t in enumerate(tickets) if not t.gold.answer]
    old[positives[0]] = new[positives[1]] = new[positives[2]] = "supported"
    new[nulls[0]] = "wrong_answer"
    before = chat._report("holdout", "0.55.0", old)
    after = chat._report("holdout", "0.56.0", new)
    paired = chat.compare(before, after)
    assert paired["paired"]["all"] == dict(gained=2, lost=2, both_passed=11, both_failed=4)
    assert paired["paired"]["positives"]["gained"] == 2
    assert paired["paired"]["nulls"]["lost"] == 1
    assert "outcomes" not in json.dumps(paired)
    for change in (
        {"fixture_sha256": "other"},
        {"split": "dev"},
        {"reader": "quote"},
        {"outcomes": old},
        {"outcomes": old[:-1]},
        {"summary": after["summary"] | {"passed": 99}},
    ):
        with pytest.raises(ValueError):
            chat.compare(before, after | change)
    first, second, out = (tmp_path / f"{i}.json" for i in range(3))
    first.write_text(json.dumps(before))
    second.write_text(json.dumps(after))
    monkeypatch.setattr(
        sys, "argv", ["chat", "--compare", str(first), str(second), "--output", str(out)]
    )
    chat.main()
    assert json.loads(out.read_bytes()) == paired
    with pytest.raises(SystemExit):
        chat.main()
    assert json.loads(out.read_bytes()) == paired
