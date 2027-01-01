"""Requests for a coded remedy must verify the exact record before answering."""

import json
import os
from contextlib import closing

import pytest
from test_server import _client
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.ticket_answer import asks_remedy, unchecked_remedy
from omnimind.types import Principal

OWNER = Principal("local", frozenset({"*"}), True)
READER = Principal("local", frozenset({"manuals"}))
QUESTION = "Model-X v2 报 E17，怎么处理？"
ONE = "故障码：E17\n处理办法：更换滤芯"
TWO = "故障码：E18\n处理办法：复位"
MISSING = "故障码：E17\n现象：黄灯\n\n" + TWO


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    home = tmp_path / "kb"
    monkeypatch.setenv("OMNIMIND_HOME", str(home))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(home)) as library:
        yield library


def publish(kb, body, name="guide.txt", *, collection="manuals", tags=None):
    source = kb.root.parent / name
    source.write_text(body, encoding="utf-8")
    revision = kb.ingest(
        OWNER, source, collection, tags=["Model-X", "v2"] if tags is None else tags
    )
    return kb.segments(OWNER, revision["id"])[0]


def refused(result):
    assert result["grounded"] is False and result["answer"]
    assert not any(word in result["answer"] for word in ("复位", "更换滤芯", "[1]"))
    assert result["citations"] == result["supports"] == []


def supported(result, *hits):
    assert result["grounded"] is True
    citations = result["citations"]
    assert {hit["id"] for hit in citations} == {hit["id"] for hit in hits}
    assert len(citations) == len(hits)
    markers = " ".join(f"[{n + 1}]" for n in range(len(hits)))
    assert result["answer"] == "处理办法：更换滤芯 " + markers
    assert len(result["supports"]) == 2 * len(hits)
    for n, hit in enumerate(citations, 1):
        body = hit["text"]
        code, line = [s for s in result["supports"] if s["citation"] == n]
        assert code["quote"] == body[code["start"] : code["end"]] == "E17"
        assert line["quote"] == body[line["start"] : line["end"]] == "处理办法：更换滤芯"
        assert line["start"] == body.index("处理办法", code["end"])


@pytest.mark.parametrize(
    "query",
    [
        "E17 的处理办法是什么？",
        "Model-X 的 E17 怎么处理？",
        "Model-X v9 E17 应该怎么办？",
        "Model-X v2 报 E17 和 E18，如何解决？",
        "Model-X v2 报 E17，旧手册中的处理办法是什么？",
        "Model-X v2 的 E17 如何处理，原因是什么？",
        "E17 可以复位吗？",
        "E17 能否恢复出厂设置？",
        "E17 的排除方法是什么？",
        "E7 复位？",
        "F-1 怎么处理？",
        "Model-X v2 报 E17，按之前版本怎么处理？",
        "Model-X v2 报 E17，按原手册怎么处理？",
        "E17 可以跳过吗？",
        "Model-X v2 报 E17，上一版如何处理？",
        "How do I fix E17 on Model-X v2 according to the previous version?",
        "Model-X v2 出现提示，怎么处理？",
        "Model-X v2 故障码 E17 怎么解决？" + "好" * 1024,
    ],
)
def test_ambiguous_questions_do_not_return_nearby_remedies(kb, query):
    publish(kb, ONE + "\n\n" + TWO)
    assert asks_remedy(query)
    refused(kb.answer(READER, query))


@pytest.mark.parametrize(
    "query",
    [
        "E17 代表什么？",
        "E17 的处理器型号是什么？",
        "E17 工单的处理人是谁？",
        "E17 的维修费用是多少？",
        "E17 还可以保修吗？",
        "A4 文件怎么处理？",
        "如何处理 Python 异常？",
        "物流异常如何解决？",
        "How do I fix MP3 files?",
        "What is the cause of error E17?",
        "How do I fix a grammar error?",
        "处理办法这个词怎么翻译？",
        "TR-7 差旅超额怎么处理？",
    ],
)
def test_keep_general_reader_for_unrelated_queries(query):
    assert not asks_remedy(query)


@pytest.mark.parametrize("mode", ["default", "span", "context", "fact", "quote"])
def test_no_model_or_passage_fallback_when_verification_fails(kb, monkeypatch, mode):
    publish(kb, MISSING)
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", mode)
    if mode != "span":
        monkeypatch.setenv("OMNIMIND_ANSWER_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(kb, "search", lambda *a, **kw: pytest.fail("unsafe text fallback"))
    monkeypatch.setattr("httpx.Client.send", lambda *a, **kw: pytest.fail("external answer"))
    refused(kb.answer(READER, QUESTION))
    refused(kb.answer(READER, "Model-X v2 故障码 E17 的处理办法是复位吗？"))
    hit = publish(kb, "注 🧰\n" + ONE + "\n\n" + TWO)
    supported(kb.answer(READER, "How do I fix E17 on Model-X v2?"), hit)
    supported(kb.answer(READER, "Ｍｏｄｅｌ－Ｘ ｖ２ 报 Ｅ１７，怎么处理？"), hit)


def test_generic_reader_must_not_quote_an_unchecked_remedy(kb):
    text = "故障码：E17\n故障码：E18\n处理办法：等待"
    hit = publish(kb, text)
    question = "E17 等待？"
    refused(kb.answer(READER, question))
    start = hit["text"].index("等待")
    span = dict(citation=1, start=start, end=start + 2, quote="等待")
    reply = dict(grounded=True, citations=[hit], supports=[span])
    assert unchecked_remedy(question, reply)
    assert unchecked_remedy(question, {**reply, "supports": []})
    span.update(start=0, end=7, quote=hit["text"][:7])
    assert not unchecked_remedy(question, reply)


def test_code_and_quote_are_from_the_same_record(kb):
    text = "🧰\n故障码：E170\n处理办法：更换滤芯\n\n" + ONE + "\n\n" + TWO
    hit = publish(kb, text)
    result = kb.answer(READER, QUESTION)
    supported(result, hit)
    assert result["supports"][1]["start"] == hit["text"].rindex("处理办法：更换滤芯")


@pytest.mark.parametrize("label", ["告警", "异常", "警告", "Warning", "Alert", "Exception"])
def test_short_label_starts_a_new_record(kb, label):
    publish(kb, f"故障码：E17\n{label}：E18\n处理办法：复位")
    refused(kb.answer(READER, QUESTION))
    result = kb.answer(READER, "Model-X v2 报 E18，故障排除方法是什么？")
    assert result["grounded"] and result["answer"] == "处理办法：复位 [1]"
    assert result["supports"][0]["quote"] == "E18"


def test_mixed_versions_no_remedy_and_unlabelled_document(kb):
    publish(kb, ONE, "no-tags.txt", tags=[])
    publish(
        kb,
        "型号：Model-X\n固件版本：v2\n故障码：E17\n现象：黄灯\n\n"
        "型号：Model-X\n固件版本：v3\n" + ONE,
        tags=["Model-X", "v2", "v3"],
    )
    refused(kb.answer(READER, QUESTION))


def test_limit_applies_after_conflicts_and_visibility(kb):
    original = publish(kb, ONE)
    other = publish(kb, ONE, "other.txt")
    private = publish(kb, "故障码：E17\n处理办法：复位", collection="private")
    supported(kb.answer(READER, QUESTION), original, other)
    assert len(kb.answer(READER, QUESTION, limit=1)["citations"]) == 1
    refused(kb.answer(OWNER, QUESTION, limit=1))
    supported(kb.answer(OWNER, QUESTION, collection="manuals"), original, other)
    with pytest.raises(PermissionError):
        kb.answer(READER, QUESTION, collection="private")
    with pytest.raises(KeyError):
        kb.answer(READER, QUESTION, context_ids=[private["id"]])
    refused(kb.answer(Principal("another", READER.collections), QUESTION))
    new = publish(kb, "故障码：E17\n处理办法：复位", "other.txt")
    conflict = kb.answer(READER, QUESTION, limit=1)
    refused(conflict)
    assert "不一致" in conflict["answer"]
    refused(kb.answer(READER, QUESTION, context_ids=[original["id"], new["id"]], limit=1))
    supported(kb.answer(READER, QUESTION, context_ids=[original["id"]]), original)
    with pytest.raises(KeyError):
        kb.answer(READER, QUESTION, context_ids=[other["id"]])


def test_too_many_sources_never_answer_on_a_partial_set(kb):
    for i in range(7):
        publish(kb, ONE, f"guide{i}.txt")
    refused(kb.answer(READER, QUESTION, limit=1))


@pytest.mark.asyncio
async def test_api_and_cli_with_selected_revision(kb):
    hit = publish(kb, ONE + "\n\n" + TWO)
    key = hit["id"]
    publish(kb, MISSING, "incomplete.txt")
    async with _client(kb) as client:
        body = dict(query=QUESTION, collection="manuals")
        unscoped = await client.post("/api/answer", json=body)
        refused(unscoped.raise_for_status().json())
        scoped = await client.post("/api/answer", json={**body, "context_ids": [key]})
        supported(scoped.raise_for_status().json(), hit)
    result = CliRunner().invoke(app, ["ask", QUESTION, "--context", key])
    assert result.exit_code == 0, result.exception
    supported(json.loads(result.stdout), hit)
