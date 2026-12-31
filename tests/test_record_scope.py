"""A manual's tags permit a candidate. Its original text must support the selected variant."""

from __future__ import annotations

from contextlib import closing
from itertools import permutations

import pytest

from omnimind.core import KnowledgeBase
from omnimind.evidence_review import ReviewRequest, review_evidence
from omnimind.record_fields import fields_for_record
from omnimind.record_scope import RecordScope
from omnimind.ticket import TicketRequest, resolve_ticket
from omnimind.types import Principal

_TAGS = ["Perch", "Kestrel", "v3", "v4", "service"]
_TARGET = ["Perch", "v4"]
_RECORD = "故障码: XR9\n处理办法: 复位"


def read(text, *, tags=_TAGS, required=_TARGET, code="XR9", field="处理办法"):
    def lines():
        start = 0
        for line in text.splitlines(keepends=True):
            yield start, line.rstrip("\r\n")
            start += len(line)

    scope = RecordScope(tags, required)
    matches, missing = fields_for_record(lines(), field, code, scope=scope)
    results = []
    for line, value, anchor in matches:
        assert text[line.start : line.end] == line.text
        detail = scope.citation_for(anchor)
        for marker in detail.values():
            assert text[marker["quote_start"] : marker["quote_end"]] == marker["quote"]
            assert marker["value"] in marker["quote"]
        results.append((value, {k: v["value"] for k, v in detail.items()}))
    return results, missing


@pytest.mark.parametrize("order", list(permutations((0, 1, 2))))
def test_same_code_different_products_and_versions(order):
    records = [
        "型号: Perch\r\n固件版本: v4\r\n故障码: XR9\r\n处理办法: 复位",
        "故障码: XR9\nModel: Kestrel\nFW: v4\n处理办法: 清理",
        "Product: Perch\nFault code: XR9\nFirmware version: v3\n处理办法: 冲洗",
    ]
    text = "🧭\n" + "\n".join(records[i] for i in order)
    assert read(text) == ([("复位", {"model": "Perch", "version": "v4"})], False)
    assert read(text, required=["Perch", "v3"]) == (
        [("冲洗", {"model": "Perch", "version": "v3"})],
        False,
    )
    assert read(text, required=["Kestrel", "v4"]) == (
        [("清理", {"model": "Kestrel", "version": "v4"})],
        False,
    )


@pytest.mark.parametrize(
    "text",
    [
        _RECORD,
        "固件: v3/v4\n" + _RECORD,
        "FW: v3-v4\n" + _RECORD,
        "版本: v4*\n" + _RECORD,
        "固件版本: v4\n固件版本: v3\n" + _RECORD,
        "版本: v4\n\n" + _RECORD,
        "版本: v4\n故障码: XR8\n处理办法: 待机\n" + _RECORD,
        "型号: Kestrel\n固件: v4\n故障码: XR8\n处理办法: 待机\n固件: v4\n" + _RECORD,
        "型号: Perch/Kestrel\n版本: v4\n" + _RECORD,
    ],
)
def test_ambiguous_or_detached_labels_do_not_bind(text):
    assert read(text) == ([], True)


def test_distinguish_a_different_record_from_an_unknown_record():
    assert read("固件: v3\n" + _RECORD) == ([], False)
    assert read("固件: v3\n" + _RECORD, required=["Perch"]) == ([], True)
    assert read("固件: v4\n" + _RECORD, required=["Perch", "v3", "v4"]) == ([], True)
    assert read(_RECORD, tags=["Perch", "v4", "public", "support"]) == ([("复位", {})], False)
    assert read(_RECORD, tags=["Model-P", "Model-K", "v4"], required=["Model-P", "v4"]) == (
        [],
        True,
    )


def test_ordinary_fields_and_model_identifiers_still_work():
    assert read("处理办法: 复位", code=None) == ([("复位", {})], False)
    assert read(
        "型号: JW-2\n保修: 两年", code="JW-2", field="保修", tags=["售后"], required=None
    ) == ([("两年", {})], False)
    assert read("SKU: RS-77", code="RS-77", field="SKU", tags=[], required=None) == (
        [("RS-77", {})],
        False,
    )


def test_explicit_scope_headings_and_mixed_models_without_a_requested_model():
    text = "## Model Perch\n**固件版本: v4**\n" + _RECORD
    assert read(text) == ([("复位", {"model": "Perch", "version": "v4"})], False)
    assert not read("## Firmware v3\n" + _RECORD, tags=["Perch", "v4"])[0]
    scope = RecordScope(_TAGS, ["v4"])
    for model in ("Perch", "Kestrel"):
        scope.observe_model(model)
    assert not scope.accepts(model="Kestrel", version="v4")


def test_explicit_table_scope_is_per_row():
    text = (
        "| 型号: Perch | 版本: v4 | XR9 | 处理办法: 换芯 |\n"
        "| 型号: Perch | 版本: v3 | XR9 | 处理办法: 清灰 |"
    )
    assert read(text) == ([("换芯", {"model": "Perch", "version": "v4"})], False)
    assert read(text + "\n| XR9 | 处理办法: 冲洗 |")[1]


@pytest.mark.parametrize(
    ("tag", "kind", "value"),
    [
        ("Model: Kite", "model", "Kite"),
        ("机型：甲", "model", "甲"),
        ("FW=V4", "version", "V4"),
        ("固件版本: v3", "version", "v3"),
        ("manual:alpha", None, "manual:alpha"),
        ("v4", None, "v4"),
        ("Model-X", None, "Model-X"),
    ],
)
def test_typed_tags(tag, kind, value):
    assert RecordScope.tag_kind(tag) == (kind, value)


def test_typed_model_and_firmware_tags_and_ordinary_labels():
    tags = ["Model: Perch", "Model: Kestrel", "Firmware: v3", "Firmware: v4", "Service", "Manual"]
    required = ["Model: Perch", "Firmware: v4", "Service"]
    scope = RecordScope(tags, required)
    assert scope.accepts(model="perch", version="4")
    assert not scope.accepts(model="Kestrel", version="4")
    assert not scope.accepts(model="Perch")
    assert not scope.accepts(version="4")
    assert not RecordScope(tags, None).accepts(model="Perch", version="4")
    assert not RecordScope(["v3-v5"], ["v3-v5"]).accepts(version="v3-v5")


def test_current_document_filters_and_field_ownership_must_both_agree(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    writer = Principal("fleet", frozenset({"guides"}), True)
    reader = Principal("fleet", frozenset({"guides"}))
    ticket = TicketRequest(question="Perch v4 遇到 XR9 怎么处理？")
    with closing(KnowledgeBase(tmp_path / "library")) as kb:

        def publish(text, tags):
            path = tmp_path / "manual.txt"
            path.write_text(text, encoding="utf8")
            doc = kb.ingest(writer, path, "guides", tags=tags)
            hit = kb.segments(reader, doc["id"])[0]
            check = ReviewRequest(
                code="XR9", field="处理办法", evidence_ids=[hit["id"]], required_tags=_TARGET
            )
            return review_evidence(kb, reader, check), resolve_ticket(kb, reader, ticket)

        for text, tags in [
            (_RECORD, _TAGS),
            ("型号: Kestrel\n" + _RECORD, ["Perch", "Kestrel", "v4"]),
            ("故障码: XR9\n固件版本: v3\n处理办法: 清理", _TARGET),
        ]:
            direct, result = publish(text, tags)
            assert direct["status"] == result["status"] == "insufficient"
            assert not direct["citations"] and not result["answer"]

        selected = "型号: Perch\n固件: v4\n" + _RECORD
        other = "型号: Kestrel\n固件: v3\n故障码: XR9\n处理办法: 清理"
        direct, result = publish(other + "\n" + selected, _TAGS)
        assert direct["status"] == result["status"] == "consistent"
        assert result["answer"] == "复位"
        [citation] = result["citations"]
        assert citation["scope"]["model"]["quote"] == "型号: Perch"
        assert citation["scope"]["version"]["quote"] == "固件: v4"
