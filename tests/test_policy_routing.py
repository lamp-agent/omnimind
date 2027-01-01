"""General explanations and checks against a dated rule use different evidence."""

from contextlib import closing
from unittest.mock import Mock

import pytest

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

_EDITOR = Principal("east", frozenset({"desk"}), True)
_READER = Principal("east", frozenset({"desk"}))
_RULES = """制度编号：TR-7
适用部门：甲组
生效日期：2026-01-01
有效期至：2026-06-30
住宿上限：320元

制度编号：TR-7
适用部门：甲组
生效日期：2026-07-01
有效期至：长期有效
住宿上限：460元"""


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "default")
    monkeypatch.delenv("OMNIMIND_ANSWER_URL", raising=False)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        yield kb


def _passage(library, tmp_path, monkeypatch, text, *quotes):
    path = tmp_path / "guide.txt"
    path.write_text(text, encoding="utf-8")
    document = library.ingest(_EDITOR, path, "desk")
    [hit] = library.segments(_READER, document["id"])
    supports = []
    for quote in quotes:
        start = hit["text"].index(quote)
        supports.append(dict(citation=1, start=start, end=start + len(quote), quote=quote))
    reader = Mock(
        return_value=dict(
            grounded=True,
            answer="\n".join(f"{quote} [1]" for quote in quotes),
            citations=[hit],
            supports=supports,
        )
    )
    monkeypatch.setattr("omnimind.answer._read_passages", reader)
    return reader


@pytest.mark.parametrize(
    ("question", "explanation"),
    [
        ("报销标准包括哪些内容？", "报销标准包括费用类别和凭证要求。"),
        ("请介绍一下住宿费标准。", "住宿费标准按出差目的地分档。"),
        ("住宿费说明里写了什么？", "住宿费说明列出了可报销的房型和所需凭证。"),
        ("差旅补贴说明里有哪些项目？", "差旅补贴包括交通和伙食补助。"),
        ("交通补贴说明涵盖哪些方式？", "交通补贴适用于公交和地铁。"),
        ("差旅报销怎么申请？", "先填写出差申请，再上传发票。"),
        ("S3 的单文件上传限额是多少？", "S3 的单文件上传限额为 8 GB。"),
    ],
)
def test_general_explanations_reach_the_reader(
    library, tmp_path, monkeypatch, question, explanation
):
    reader = _passage(library, tmp_path, monkeypatch, explanation, explanation)
    reply = library.answer(_READER, question)
    reader.assert_called_once()
    assert reply["grounded"] and explanation in reply["answer"]
    assert reply["supports"][0]["quote"] == explanation


@pytest.mark.parametrize(
    "question",
    [
        "TR-7 甲组住宿上限是多少？",
        "TR-7 的住宿上限是多少？",
        "甲组的住宿上限是多少？",
        "2026-07-01 的住宿上限是多少？",
        "现行住宿费标准是什么？",
        "最新差旅补贴是多少？",
        "现行交通补贴标准是多少？",
    ],
)
def test_incomplete_policy_check_stops_before_reading(library, monkeypatch, question):
    reader = Mock(side_effect=AssertionError("A missing qualifier requires clarification"))
    monkeypatch.setattr("omnimind.answer._read_passages", reader)
    reply = library.answer(_READER, question)
    reader.assert_not_called()
    assert not reply["grounded"] and not reply["citations"] and not reply["supports"]


@pytest.mark.parametrize("question", ["请介绍一下住宿费标准。", "住宿费说明里写了什么？"])
def test_general_answer_cannot_mix_dated_amounts(library, tmp_path, monkeypatch, question):
    reader = _passage(library, tmp_path, monkeypatch, _RULES, "住宿上限：320元", "住宿上限：460元")
    reply = library.answer(_READER, question)
    reader.assert_called_once()
    assert not reply["grounded"] and not reply["citations"] and not reply["supports"]
    assert "320" not in reply["answer"] and "460" not in reply["answer"]


def test_complete_question_uses_only_the_applicable_amount(library, tmp_path, monkeypatch):
    reader = _passage(library, tmp_path, monkeypatch, _RULES, "住宿上限：320元", "住宿上限：460元")
    reply = library.answer(_READER, "TR-7 甲组 2026-07-01 住宿上限是多少？")
    reader.assert_not_called()
    assert reply["grounded"] and "460元" in reply["answer"] and "320元" not in reply["answer"]
    quotes = {span["quote"] for span in reply["supports"]}
    assert {"生效日期：2026-07-01", "住宿上限：460元"} <= quotes
    assert "住宿上限：320元" not in quotes
