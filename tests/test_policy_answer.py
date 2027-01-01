"""Exercise the ordinary chat entry points using independently annotated travel rules."""

import json
import os
from contextlib import closing

import httpx
import pytest
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.policy_answer import asks_policy
from omnimind.server import create_app
from omnimind.types import Principal

_OWNER = Principal("local", frozenset({"*"}), True)
_READER = Principal("local", frozenset({"travel"}))
_OLD = """制度编号：TR-7
适用部门：研发部
生效日期：2025-01-01
失效日期：2026-10-08
住宿上限：360 元"""
_NEW = """制度编号：TR-7
适用部门：研发部
生效日期：2026-10-08
有效期至：长期有效
住宿上限：420 元"""
_OTHER = _NEW.replace("研发部", "审计部")
_RULES = "\n\n".join((_OLD, _OTHER, _NEW))
_QUESTION = "TR-7 研发部 2026-10-08 住宿上限是多少？"
_INCOMPLETE = """制度编号：TR-7
适用部门：甲组
生效日期：2025-01-01
住宿上限：300 元

制度编号：TR-7
适用部门：乙组
生效日期：2026-01-01
住宿上限：420 元"""


@pytest.fixture
def library(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    home = tmp_path / "catalog"
    monkeypatch.setenv("OMNIMIND_HOME", str(home))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    with closing(KnowledgeBase(home)) as kb:

        def add(text=_RULES, name="travel.txt", collection="travel"):
            path = tmp_path / name
            path.write_bytes(text.encode("utf8"))
            doc = kb.ingest(_OWNER, path, collection)
            [hit] = kb.segments(_OWNER, doc["id"])
            return hit["id"]

        yield kb, add


def verified(kb, result, expected_id, record):
    """All five spans must be from this occurrence, even for a repeated department or price."""
    assert result["grounded"] is True
    assert result["answer"] == record.splitlines()[-1] + " [1]"
    [citation] = result["citations"]
    assert citation["id"] == expected_id
    hit = kb.evidence(_READER, expected_id)
    assert hit["is_current"] and hit["collection"] == "travel"
    for key in ("document_id", "collection", "version", "text"):
        assert citation[key] == hit[key]
    text = hit["text"]
    offset = text.index(record)
    spans = sorted(result["supports"], key=lambda s: s["start"])
    assert len(spans) == 5
    for span, line in zip(spans, record.splitlines(keepends=True), strict=True):
        quote = line.rstrip("\r\n")
        assert span["citation"] == 1
        assert (span["start"], span["end"]) == (offset, offset + len(quote))
        assert span["quote"] == text[span["start"] : span["end"]] == quote
        offset += len(line)


def refused(result):
    assert result["grounded"] is False
    assert result["citations"] == result["supports"] == []
    assert not any(amount in result["answer"] for amount in ("300", "360", "420", "450"))


def test_department_and_date_select_one_entry_even_with_a_suggested_price(library):
    kb, add = library
    eid = add(_RULES.replace("\n", "\r\n"))
    for question, record in (
        ("请按制度 TR-7 核对研发部在 2026-10-08 的住宿上限", _NEW),
        (_QUESTION, _NEW),
        ("TR-7 研发部 2026-10-07 住宿上限是多少？", _OLD),
        ("TR-7 研发部 2026-10-08 住宿上限是360元吗？", _NEW),
        ("TR-7 审计部 2026-10-08 住宿上限是多少？", _OTHER),
    ):
        result = kb.answer(_READER, question, collection="travel")
        verified(kb, result, eid, record.replace("\n", "\r\n"))


def test_english_policy_includes_the_last_effective_day(library):
    kb, add = library
    record = """Policy ID: TR-7
Department: Engineering
Effective from: 2026-01-01
Effective through: 2026-10-08
Lodging cap: CNY 420"""
    eid = add(record)
    query = "Policy TR-7, Engineering, 2026-10-08, Lodging cap"
    verified(kb, kb.answer(_READER, query), eid, record)
    refused(kb.answer(_READER, query.replace("10-08", "10-09")))


def test_no_assumed_date_or_qualification(library):
    kb, add = library
    add()
    for query in (
        "TR-7 研发部住宿上限是多少？",
        "TR-7 研发部 2026-02-29 住宿上限是多少？",
        "TR-7 研发部和审计部 2026-10-08 住宿上限是多少？",
        "TR-7 研发部 2026-10-07 和 2026-10-08 住宿上限是多少？",
        "TR-7 研发部 2026-10-08 住宿上限是多少？超标可以例外报销吗？",
        "TR-7 研发部 2026-10-08 实习生有资格报销住宿费吗？",
    ):
        refused(kb.answer(_READER, query))


def test_adjacent_groups_cannot_supply_missing_dates_or_end_conditions(library):
    kb, add = library
    add(_INCOMPLETE)
    for query in (
        "TR-7 甲组住宿上限是多少？",
        "TR-7 甲组住宿上限是420元吗？",
        "TR-7 甲组 2026-10-08 住宿上限是多少？",
    ):
        refused(kb.answer(_READER, query))


@pytest.mark.parametrize("other", [_NEW, _NEW.replace("420", "450")])
def test_same_passage_overlap_cannot_be_hidden_by_limit_one(library, other):
    kb, add = library
    add(_NEW + "\n\n" + other)
    refused(kb.answer(_READER, _QUESTION, limit=1))


def test_only_selected_current_sources_participate(library):
    kb, add = library
    selected = add()
    hidden = add(_NEW.replace("420", "450"), "draft.txt", "internal")
    verified(kb, kb.answer(_READER, _QUESTION), selected, _NEW)
    competing = add(_NEW.replace("420", "450"), "notice.txt")
    outside = add(_OTHER, "audit.txt")
    refused(kb.answer(_READER, _QUESTION, limit=1))
    refused(kb.answer(_READER, _QUESTION, context_ids=[selected, competing], limit=1))
    refused(kb.answer(_READER, _QUESTION, context_ids=[outside]))
    verified(kb, kb.answer(_READER, _QUESTION, context_ids=[selected]), selected, _NEW)
    with pytest.raises(KeyError):
        kb.answer(_READER, _QUESTION, context_ids=[selected, hidden])
    add(_OLD)
    with pytest.raises(KeyError):
        kb.answer(_READER, _QUESTION, context_ids=[selected])


@pytest.mark.parametrize(
    "question",
    [
        "差旅补贴的申请流程是什么？",
        "报销住宿费需要什么发票？",
        "What is the rate for the 2025 Q4 renewal?",
        "S3 upload limit?",
        "E17 的处理方法是什么？",
    ],
)
def test_procedure_and_general_requests_are_not_policy_lookups(question):
    assert not asks_policy(question)


@pytest.mark.parametrize("reader", ["default", "context", "quote", "fact"])
def test_neither_rule_nor_missing_date_is_sent_to_a_reader(library, monkeypatch, reader):
    kb, add = library
    add()
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", reader)
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "http://127.0.0.1:1")
    monkeypatch.setattr("httpx.Client.send", lambda *a, **kw: pytest.fail("external reader"))
    monkeypatch.setattr(kb, "search", lambda *a, **kw: pytest.fail("passage search"))
    refused(kb.answer(_READER, "公司最新的报销标准是什么？"))
    assert kb.answer(_READER, _QUESTION)["grounded"]


def test_ordinary_reimbursement_workflow_stays_searchable(library):
    kb, add = library
    eid = add("差旅费用报销流程是先填写申请，再交给财务部审核。")
    result = kb.answer(_READER, "差旅费用报销流程是什么？")
    assert result["grounded"] and "财务部" in result["answer"]
    assert result["citations"][0]["id"] == eid


@pytest.mark.asyncio
async def test_http_and_cli_use_ordinary_chat_and_preserve_selected_evidence(library):
    kb, add = library
    eid = add()
    add(_NEW.replace("420", "450"), "notice.txt")
    transport = httpx.ASGITransport(app=create_app(kb))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        request = {"query": _QUESTION, "collection": "travel"}
        response = await client.post("/api/answer", json=request)
        refused(response.raise_for_status().json())
        response = await client.post("/api/answer", json={**request, "context_ids": [eid]})
        verified(kb, response.raise_for_status().json(), eid, _NEW)
    runner = CliRunner()
    args = ["ask", _QUESTION, "-c", "travel"]
    reply = runner.invoke(app, args)
    assert reply.exit_code == 0, reply.exception
    refused(json.loads(reply.stdout))
    reply = runner.invoke(app, [*args, "--context", eid])
    assert reply.exit_code == 0, reply.exception
    verified(kb, json.loads(reply.stdout), eid, _NEW)
