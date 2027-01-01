"""Support tickets through a real, revisioned catalog with independent grants."""

from __future__ import annotations

from contextlib import closing

import pytest

from omnimind.core import KnowledgeBase
from omnimind.storage import Catalog, ReadingScope
from omnimind.ticket import TicketRequest, resolve_ticket
from omnimind.types import Principal

_EDITOR = Principal("east", frozenset({"*"}), True)
_READER = Principal("east", frozenset({"service"}))
_QUESTION = "Perch v6.3.4 报 qz-54，怎么处理？"
_MANUAL = "故障码: QZ-54\n处理办法: 更换滤芯"


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    root = tmp_path / "catalog"
    with closing(KnowledgeBase(root)) as kb:

        def publish(
            source,
            text=_MANUAL,
            tags=("Perch", "v6.3.4"),
            *,
            who=_EDITOR,
            collection="service",
        ):
            path = tmp_path / (source + ".txt")
            path.write_text(text, encoding="utf8")
            doc = kb.ingest(who, path, collection, tags=list(tags))
            return kb.segments(who, doc["id"])[0]

        # Exercise the CLI's catalog-only path as a reader, separate from the writer.
        reader = Catalog(root)

        def ask(question=_QUESTION, *, who=_READER, **kwargs):
            return resolve_ticket(reader, who, TicketRequest(question=question, **kwargs))

        yield publish, ask


def test_only_the_selected_product_version_and_record_can_answer(library):
    publish, ask = library
    source = publish(
        "field-guide", "🧭 维护说明\n" + _MANUAL + "\n故障码: QZ-540\n处理办法: 启动校准"
    )
    publish("other-model", "故障码: QZ-54\n处理办法: 关机", ["Kestrel", "v6.3.4"])
    publish("older-firmware", "故障码: QZ-54\n处理办法: 冲洗", ["Perch", "v6.3.3"])
    result = ask("PERCH V6.3.4 出现 qz-54，怎么处理？")
    assert result["status"] == "consistent" and result["answer"] == "更换滤芯"
    assert set(result["required_tags"]) == {"Perch", "v6.3.4"}
    [item] = result["citations"]
    assert item["evidence_id"] == source["id"]
    text = source["text"]
    assert text[item["code_start"] : item["code_end"]] == "QZ-54"
    assert text[item["quote_start"] : item["quote_end"]] == "处理办法: 更换滤芯"
    for question in (
        "Perch v6.3.4 与 v6.3.3 出现 QZ-54，怎么处理？",
        "Perch v6.3.4 与 6.3.3 出现 QZ-54，怎么处理？",
        "Perch 和 Kestrel v6.3.4 发生 QZ-54 怎么处理？",
        "Perch v6.3.4 的 QZ-54 和 QZ-540 怎么处理？",
        "Perch v6.3.5 显示 QZ-54 怎么处理？",
        "Perch 出现 QZ-54 怎么处理？",
        "v6.3.4 QZ-54 怎么处理？",
    ):
        result = ask(question)
        assert result["status"] == "insufficient" and not result["answer"], question
        assert not result["citations"], question


def test_a_record_without_version_boundaries_cannot_resolve_two_firmware_tags(library):
    publish, ask = library
    mixed = ["Perch", "v6.3.4", "v6.3.3"]
    publish("unrelated", "故障码: WX-15\n处理办法: 第三方送检", mixed)
    publish("active")
    assert ask()["answer"] == "更换滤芯"
    publish("active", _MANUAL, mixed)
    # The tag filter still matches, but this field has no unique version owner.
    for question in (_QUESTION, "Perch v6.3.3 报 QZ-54，怎么处理？"):
        result = ask(question)
        assert result["status"] == "insufficient" and not result["answer"], question


def test_english_field_override_and_code_also_used_as_a_tag(library):
    publish, ask = library
    publish("service-plan", "Fault code: QZ-54\nDuration: 12 min", ["Perch", "v6.3.4", "QZ-54"])
    question = "How long will the QZ-54 fix take on Perch v6.3.4?"
    result = ask(question, code="QZ-54", field="Duration", expected="25 min")
    assert result["status"] == "mismatch" and result["answer"] == "12 min"
    assert result["citations"][0]["quote"] == "Duration: 12 min"
    assert ask(question, field="Duration", code="qz-54", expected="12 min")["status"] == "matched"


def test_tag_inference_and_evidence_respect_grants_and_revisions(library):
    publish, ask = library
    original = publish("leaflet")
    # The private tags would make both model and code ambiguous if visible.
    tags = ["PERCH", "v6.3.4", "QZ-54"]
    publish("team-only", "故障码: QZ-54\n处理办法: 转内部", tags, collection="internal")
    west = Principal("west", frozenset({"*"}), True)
    publish("regional", "故障码: QZ-54\n处理办法: 转西区", tags, who=west)
    assert ask()["answer"] == "更换滤芯"
    with pytest.raises(PermissionError):
        ask(collection="internal")
    selected = ReadingScope(
        "east", frozenset({"service", "internal"}), revisions=(original["document_id"],)
    )
    assert ask(who=selected)["answer"] == "更换滤芯"
    revised = publish("leaflet", "故障码: QZ-54\n处理办法: 清除积灰")
    assert revised["version"] == 2
    assert ask()["answer"] == "清除积灰"
    assert not ask(who=selected)["citations"]
    # A retired catalog tag must not change current parsing.
    publish("archive", _MANUAL, tags)
    publish("archive", "其他文档", ["Plover", "v6.3.4"])
    assert ask()["answer"] == "清除积灰"


def test_case_collisions_require_an_exact_filter(library):
    publish, ask = library
    publish("first")
    publish("second", "故障码: QZ-54\n处理办法: 连续按两次", ["PERCH", "v6.3.4"])
    assert ask()["reason"] == "ambiguous_tags"
    assert ask(required_tags=["Perch", "v6.3.4"])["answer"] == "更换滤芯"


def test_disagreement_and_truncation_never_publish_a_single_action(library):
    publish, ask = library
    publish("dissent", "故障码: QZ-54\n处理办法: 复位")
    for i in range(5):
        publish(f"note-{i}")
    result = ask()
    assert result["status"] == "conflict" and not result["answer"]
    assert {c["value"] for c in result["citations"]} == {"复位", "更换滤芯"}
    # The seventh document pushes the dissenting document past the review limit.
    publish("one-more")
    partial = ask()
    assert partial["status"] == "insufficient" and partial["reason"] == "truncated"
    assert not partial["answer"] and not partial["citations"]


def test_ticket_never_borrows_a_field_from_the_next_record(library):
    publish, ask = library
    publish("troubleshooting", "故障码: QZ-54\n故障编码: ZK18\n处理办法: 重启")
    result = ask()
    assert result["status"] == "insufficient" and not result["answer"]
    assert not result["citations"]


def test_cost_question_cannot_be_answered_with_a_remedy(library):
    publish, ask = library
    publish("fees", _MANUAL + "\n处理费用: 35 元")
    question = "Perch v6.3.4 的 QZ-54 处理费用是多少？"
    result = ask(question)
    assert result["status"] == "insufficient" and not result["answer"]
    assert ask(question, field="处理费用")["answer"] == "35 元"


def test_an_unusable_version_cannot_widen_scope_or_raise_on_valid_input(library):
    publish, ask = library
    publish("leaflet")
    result = ask("Perch v" + "7" * 90 + " QZ-54 怎么处理？")
    assert result["status"] == "insufficient" and not result["citations"]


@pytest.mark.parametrize(
    ("model", "version"),
    [
        ("Model:Perch", "Firmware:6.3.4"),
        ("型号：Perch", "固件版本=v6.3.4"),
        ("产品型号: Perch", "v6.3.4"),
    ],
)
def test_ticket_resolves_typed_scope_tags_with_literal_citations(library, model, version):
    publish, ask = library
    tags = [model, version, "Kestrel", "v7", "air"]
    text = (
        "型号: Perch\n固件版本: v6.3.4\n"
        + _MANUAL
        + "\n\n型号: Kestrel\n固件版本: v7\n故障码: QZ-54\n处理办法: 旋转阀门"
    )
    source = publish("scoped", text, tags)
    for options in ({}, {"required_tags": [model, version]}):
        result = ask(**options)
        assert result["status"] == "consistent" and result["answer"] == "更换滤芯"
        assert set(result["required_tags"]) == {model, version}
        [citation] = result["citations"]
        assert citation["evidence_id"] == source["id"]
        text = source["text"]
        for kind in ("model", "version"):
            proof = citation["scope"][kind]
            assert text[proof["quote_start"] : proof["quote_end"]] == proof["quote"]
    assert ask("Kestrel v7 QZ-54 怎么处理？")["answer"] == "旋转阀门"
    assert not ask("Perch 和 Kestrel v6.3.4 QZ-54 怎么处理？")["answer"]
    assert not ask("Perch v7 QZ-54 怎么处理？")["answer"]
    assert not ask("Perch v6.3.4、v7 QZ-54 怎么处理？")["answer"]


def test_unknown_prefix_is_not_a_typed_model(library):
    publish, ask = library
    publish("untyped", _MANUAL, ["region:Perch", "v6.3.4"])
    assert ask()["status"] == "insufficient"


def test_unknown_cost_or_warranty_never_falls_back_to_remedy(library):
    publish, ask = library
    publish("rates")
    for question in (
        "How much will it cost to fix QZ-54 on Perch v6.3.4?",
        "Perch v6.3.4 维修 QZ-54 处理要多久？",
        "Perch v6.3.4 QZ-54 修复是否在保修内？",
    ):
        item = ask(question)
        assert item["status"] == "insufficient" and item["reason"] == "unknown_field"


def test_department_tag_alone_cannot_override_typed_model(library):
    publish, ask = library
    publish("tagged", _MANUAL, ["Model:Perch", "v6.3.4", "service"])
    assert not ask("service v6.3.4 QZ-54 怎么处理？")["answer"]
    assert ask(required_tags=["Model:Perch", "v6.3.4", "service"])["answer"] == "更换滤芯"


def test_named_firmware_and_model_cannot_be_overridden_by_prior_selection(library):
    publish, ask = library
    publish("guide", _MANUAL, ["Model:Perch", "v3"])
    filters = ["Model:Perch", "v3"]
    for wording in ("固件3", "版本 3", "Firmware: 3", "FW=3", "Version 3"):
        assert ask(f"Perch {wording} QZ-54 怎么处理？")["answer"] == "更换滤芯"
    for wording in ("固件4", "版本 4", "Firmware: 4", "FW=4", "Version 4"):
        result = ask(f"Perch {wording} QZ-54 怎么处理？", required_tags=filters)
        assert result["status"] == "insufficient" and not result["answer"]
    for wording in ("型号: Kestrel", "Model: Unknown", "机型：Other"):
        result = ask(f"{wording} v3 报 QZ-54 怎么处理？", required_tags=filters)
        assert result["status"] == "insufficient" and not result["answer"]


@pytest.mark.parametrize("category", ["部门:售后", "department：Support", "Region=East"])
def test_extra_filter_cannot_supply_the_missing_product(library, category):
    publish, ask = library
    tags = [category, "v3"]
    publish("typed-filter", _MANUAL, tags)
    result = ask("固件 3 报 QZ-54 怎么处理？", required_tags=tags)
    assert result["reason"] == "missing_tags"
    assert not result["answer"] and not result["citations"]
    publish("typed-filter", _MANUAL, [*tags, "Perch"])
    assert ask("Perch 固件 3 报 QZ-54 怎么处理？", required_tags=tags)["answer"] == "更换滤芯"


def test_two_untyped_product_filters_cannot_establish_a_unique_product(library):
    publish, ask = library
    tags = ["Perch", "Kestrel", "v3"]
    publish("ambiguous", _MANUAL, tags)
    result = ask("v3 报 QZ-54 怎么处理？", required_tags=tags)
    assert result["reason"] == "ambiguous_tags" and not result["answer"]


@pytest.mark.parametrize("name", ["型号Kestrel", "机型Kestrel", "产品型号Kestrel"])
def test_chinese_model_without_spaces_cannot_be_overridden_by_filters(library, name):
    publish, ask = library
    tags = ["Model:Perch", "v3"]
    publish("manual", _MANUAL, tags)
    result = ask(f"{name}，v3 报 QZ-54 怎么处理？", required_tags=tags)
    assert result["reason"] == "ambiguous_tags" and not result["answer"]
    assert ask("型号Perch，v3 报 QZ-54 怎么处理？", required_tags=tags)["answer"] == "更换滤芯"


@pytest.mark.parametrize("kind", ["型号：", "机型是", "型号为 ", "Model: "])
def test_declared_chinese_model_must_match_the_selected_tag(library, kind):
    publish, ask = library
    tags = ["型号:云雀", "v3"]
    publish("guide", _MANUAL, tags)
    for model in ("青鸟", "云雀二代", "云雀S"):
        result = ask(f"{kind}{model}，v3 报 QZ-54 怎么处理？", required_tags=tags)
        assert result["reason"] == "ambiguous_tags" and not result["answer"]
    assert ask(f"{kind}云雀，v3 报 QZ-54 怎么处理？", required_tags=tags)["answer"] == "更换滤芯"


@pytest.mark.parametrize(
    "label", ["固件版本号为", "版本是", "固件为 ", "Firmware is ", "Version: "]
)
def test_declared_numeric_version_cannot_conflict_with_selected_tag(library, label):
    publish, ask = library
    tags = ["Model:Perch", "v3"]
    publish("guide", _MANUAL, tags)
    assert not ask(f"Perch {label}4，QZ-54 怎么处理？", required_tags=tags)["answer"]
    assert ask(f"Perch {label}3，QZ-54 怎么处理？", required_tags=tags)["answer"] == "更换滤芯"


@pytest.mark.parametrize(
    "label", ["错误码 ", "故障代码为", "Error code: ", "fault code is ", "Code="]
)
@pytest.mark.parametrize("code", ["404", "TIMEOUT"])
def test_named_error_codes_are_not_lost_to_previous_filters(library, label, code):
    publish, ask = library
    publish("manual")
    publish("other", f"故障码: {code}\n处理办法: 检查连接")
    question = f"Perch v6.3.4 {label}{code}，怎么处理？"
    stale = ask(question, code="QZ-54")
    assert stale["reason"] == "multiple_codes"
    assert not stale["answer"] and not stale["citations"]
    fresh = ask(question)
    assert fresh["code"] == code and fresh["answer"] == "检查连接"
    assert ask(question, code=code.lower())["answer"] == "检查连接"


@pytest.mark.parametrize(
    ("wrong", "right"),
    [
        ("Product: Kestrel", "Product: Perch"),
        ("Product name is Kestrel", "Product name is Perch"),
        ("产品：Kestrel", "产品：Perch"),
        ("产品为 Kestrel", "产品为 Perch"),
        ("Firmware: 4.", "Firmware: 3."),
        ("版本：4.1.", "版本：3."),
    ],
)
def test_previous_scope_does_not_hide_a_new_product_or_firmware(library, wrong, right):
    publish, ask = library
    tags = ["model:Perch", "v3"]
    publish("manual", _MANUAL, tags)
    result = ask(f"QZ-54 what should I do? {wrong}", required_tags=tags)
    assert not result["answer"] and not result["citations"]
    assert ask(f"QZ-54 what should I do? {right}", required_tags=tags)["answer"] == "更换滤芯"


@pytest.mark.parametrize(
    "intent",
    [
        "由谁处理？",
        "谁来处理？",
        "处理人是谁？",
        "支持什么操作系统？",
        "处理器型号是什么？",
        "What can I claim?",
    ],
)
def test_non_remedy_question_does_not_receive_an_instruction(library, intent):
    publish, ask = library
    publish("manual")
    result = ask(f"Perch v6.3.4 QZ-54 {intent}")
    assert result["status"] == "insufficient"
    assert not result["answer"] and not result["citations"]


@pytest.mark.parametrize("name", ["Willow", "willow", "Willow-Pro", "MY-DEVICE"])
def test_compact_unknown_model_cannot_reuse_selected_product(library, name):
    publish, ask = library
    chosen = ["model:Maple", "v2"]
    publish("handbook", "故障码: E17\n处理办法: 查看通知", chosen)
    wrong = ask(f"{name} v2 报 E17，怎么处理？", required_tags=chosen)
    assert wrong["status"] == "insufficient" and wrong["reason"] == "ambiguous_tags"
    assert not wrong["answer"] and not wrong["citations"]
    for question in (
        "Maple v2 报 E17，怎么处理？",
        "How do I fix E17 on Maple v2?",
        "Maple on firmware v2 reports E17. What should I do?",
        "How do I fix E17 on v2?",
        "v2 报 E17，怎么办？",
        "E17 v2 怎么处理？",
    ):
        assert ask(question, required_tags=chosen)["answer"] == "查看通知", question


@pytest.mark.parametrize("wording", ["报 E17", "报错E17", "显示 E17", "reports E17", "error E17"])
def test_reported_fault_code_is_not_absorbed_by_a_tag(library, wording):
    publish, ask = library
    publish("guide", "故障码: E17\n处理办法: 查看通知", ["model:Maple", "v2"])
    question = f"Maple v2 {wording}，怎么处理？"
    assert ask(question)["answer"] == "查看通知"
    publish("unrelated", "另一条记录", ["E17"])
    result = ask(question)
    assert result["code"] == "E17" and result["answer"] == "查看通知"
    assert "E17" not in result["required_tags"]
    stale = ask(question, code="E19")
    assert stale["reason"] == "multiple_codes"
    assert not stale["answer"] and not stale["citations"]


def test_initial_chinese_product_and_version_must_match_the_existing_filter(library):
    publish, ask = library
    chosen = ["型号:云雀", "v3"]
    publish("guide", _MANUAL, chosen)
    for other in ("银杏 v3", "银杏 固件 3", "请问，银杏 v3"):
        wrong = ask(f"{other} 报 QZ-54 怎么办？", required_tags=chosen)
        assert wrong["reason"] == "ambiguous_tags"
        assert not wrong["answer"] and not wrong["citations"]
    for same in ("云雀 v3", "型号为云雀 v3", "固件 v3", "云雀 固件 3"):
        assert ask(f"{same} 报 QZ-54 怎么办？", required_tags=chosen)["answer"] == "更换滤芯"


@pytest.mark.parametrize("firmware", ["v3", "（v3）", "(v3)", "固件v3"])
def test_compact_chinese_model_cannot_confirm_another_models_remedy(library, firmware):
    publish, ask = library
    previous = ["型号:云雀", "v3"]
    selected = ["型号:银杏", "v3"]
    publish("lark", "型号: 云雀\n固件版本: v3\n故障码: E17\n处理办法: 查看通知", previous)
    source = publish(
        "ginkgo", "型号: 银杏\n固件版本: v3\n故障码: E17\n处理办法: 打开帮助页", selected
    )
    question = f"银杏{firmware}报E17，怎么处理？"
    for expected in (None, "查看通知"):
        wrong = ask(question, required_tags=previous, expected=expected)
        assert wrong["status"] == "insufficient" and wrong["reason"] == "ambiguous_tags"
        assert not wrong["answer"] and not wrong["citations"]

    right = ask(question, required_tags=selected, expected="打开帮助页")
    assert right["status"] == "matched" and right["answer"] == "打开帮助页"
    [citation] = right["citations"]
    assert citation["evidence_id"] == source["id"]
    inferred = ask(question, expected="打开帮助页")
    assert inferred["status"] == "matched" and inferred["citations"] == [citation]
    assert inferred["requested"] == {"expected": "打开帮助页"}


def test_model_name_must_be_visible_and_exact_even_when_firmware_follows_it(library):
    publish, ask = library
    chosen = ["型号:云雀", "v3"]
    publish("lark", _MANUAL, chosen)
    publish("category", _MANUAL, ["银杏", "v3"])
    publish("internal", _MANUAL, ["型号:银杏", "v3"], collection="internal")
    for name in ("银杏", "云雀二代", "型号为银杏", "飞云雀"):
        question = f"{name}固件版本号为V3报QZ-54，如何处理？"
        for filters in (None, chosen):
            result = ask(question, required_tags=filters)
            assert result["status"] == "insufficient"
            assert not result["answer"] and not result["citations"]
            assert "型号:银杏" not in result["required_tags"]
    for label in ("型号为云雀v3", "云雀（固件版本 V3）", "云雀软件版本号为3"):
        answer = ask(f"{label}报QZ-54，如何处理？")
        assert answer["answer"] == "更换滤芯"
        assert set(answer["required_tags"]) == set(chosen)


def test_product_code_ending_in_v_and_a_number_is_not_a_firmware(library):
    publish, ask = library
    publish("tv", _MANUAL, ["Model:TV3", "v2"])
    for label in ("TV3 v2", "TV3（v2）", "TV3固件V2"):
        assert ask(f"{label}报QZ-54，怎么处理？")["answer"] == "更换滤芯"
    assert not ask("TV3报QZ-54，怎么处理？")["answer"]
    wrong = ask("Fawn（v2）报QZ-54，怎么处理？", required_tags=["Model:TV3", "v2"])
    assert wrong["reason"] == "ambiguous_tags" and not wrong["citations"]


def test_firmware_description_cannot_infer_a_second_product_from_prose(library):
    publish, ask = library
    tags = ["Model:Perch", "v3"]
    publish("guide", _MANUAL, tags)
    for wording in ("目前装着", "已经切换到", "使用的是", "用的是"):
        question = f"Perch {wording} v3，报 QZ-54，怎么处理？"
        assert ask(question)["answer"] == "更换滤芯"
    assert ask("Perch 使用的是v3，报QZ-54，怎么处理？", required_tags=tags)["answer"] == "更换滤芯"


def test_second_chinese_name_cannot_be_ignored_when_only_one_has_a_manual(library):
    publish, ask = library
    publish("guide", _MANUAL, ["型号:云雀", "v3"])
    result = ask("云雀v3，银杏v3，报QZ-54，怎么处理？")
    assert result["reason"] == "ambiguous_tags" and not result["citations"]


def test_firmware_without_a_model_keeps_the_selected_product(library):
    publish, ask = library
    chosen = ["型号:云雀", "v3"]
    source = publish("lark", "故障码: E17\n处理办法: 查看通知", chosen)
    for prefix in ("v3", "固件v3", "（v3）"):
        result = ask(f"{prefix}报E17，怎么处理？", required_tags=chosen)
        assert result["status"] == "consistent" and result["answer"] == "查看通知"
        [citation] = result["citations"]
        assert citation["evidence_id"] == source["id"]


def test_explicit_filters_can_be_replayed_without_promoting_an_inferred_field(library):
    publish, ask = library
    publish("casebook")
    question = "Perch v6.3.4 报 QZ-54，原因是什么？"
    params = dict(collection="service", required_tags=["Perch"])
    result = ask(question, **params)
    assert result["reason"] == "unknown_field" and not result["answer"]
    assert result["requested"] == params
    assert ask(question, **result["requested"]) == result
    params.update(field="处理办法", code="QZ-54")
    explicit = ask(question, **params)
    assert explicit["answer"] == "更换滤芯"
    assert explicit["requested"] == params
    assert ask(question, **explicit["requested"]) == explicit
