"""A code is evidence for a field only within the same unambiguous source record."""

from __future__ import annotations

import itertools

import pytest

from omnimind.record_fields import fields_for_record


def record(text, *, code="E17", key="处理办法"):
    def lines():
        start = 0
        for line in text.splitlines(keepends=True):
            yield start, line.rstrip("\r\n")
            start += len(line)

    matches, incomplete = fields_for_record(lines(), key, code)
    for line, _, anchor in matches:
        assert text[line.start : line.end] == line.text
        if code is not None:
            assert anchor and anchor.text.lower() == code.lower()
            assert text[anchor.start : anchor.end] == anchor.text
    return [value for _, value, _ in matches], incomplete


@pytest.mark.parametrize(
    "header",
    [
        "故障码: e17",
        "故障编号=E17",
        "错误代码：E17",
        "编号 E17",
        "报警码E17",
        "Fault code: E17",
        "Fault: E17",
        "故障: E17",
        "### **故障码：E17**",
        "`E17`",
        "ERROR_CODE = E17",
        "Code E17",
        "ID: E17",
        "E17",
        "## E17",
        "【E17】",
        "[E17]",
        "  - 故障码: E17",
        "2. E17",
    ],
)
def test_explicit_headers_and_unicode_offsets(header):
    original = f"👀 用户手册\r\n{header}  \r\n现象: 警示灯亮\r\n处理办法：复位"
    assert record(original) == (["复位"], False)


@pytest.mark.parametrize(
    "headers",
    list(itertools.permutations(("故障码: E17", "错误码: E170", "## E18"))),
)
def test_record_ownership_is_order_independent(headers):
    missing, near, different = "故障码: E17", "错误码: E170", "## E18"
    extra = {missing: "\n症状: 报警", near: "\n处理办法: 关机", different: "\n处理办法: 重启"}
    original = "\n".join(h + extra[h] for h in headers)
    assert record(original, code="E17") == ([], True)
    assert record(original, code="E170") == (["关机"], False)
    assert record(original, code="E18") == (["重启"], False)
    assert record(original, code=None) == ([], True)


@pytest.mark.parametrize(
    "header",
    [
        "E170",
        "E17-1",
        "X/E17",
        "A_E17",
        "E17.1",
        "错误码：E17、E18",
        "故障码：E17/E18",
        "Code: E17, E18",
        "E17 or E18",
        "另请参见 E17",
        "Symptoms: E17",
        "提示: 参阅 E17 的通用说明",
    ],
)
def test_incidental_mentions_and_partial_codes_never_bind(header):
    values, _ = record(f"{header}\n处理办法: 复位")
    assert not values


@pytest.mark.parametrize(
    "boundary",
    [
        "",
        "## 下节",
        "一般排查",
        "## 第三节: 其他产品",
        "第二章: 诊断",
        "Chapter 3: Symptoms",
        "故障码：E17、E18",
        "E18: 报警",
        "Fault: E18",
        "警告: E18",
        "故障码（新）：E18",
        "故障名称：E18",
        "显示代码：Ｅ１８",
        "错误代号：E18",
        "提示：E18、E19",
        "Err: E18",
        "Warning code (new): E18",
        "Error: E18",
        "错误: E18",
        "**Code: E18**",
        "**Code**: E18",
        "Code: ",
        "其他产品 | 其他故障",
        "另一节\t其他产品",
        "-----------",
        "### Code E18",
    ],
)
def test_no_implicit_record_continuation(boundary):
    values, _ = record(f"故障码: E17\n{boundary}\n处理办法: 复位")
    assert not values


def test_strict_table_rows_without_cross_row_inference():
    table = (
        "| 故障码 | 处理办法 |\n"
        "| --- | --- |\n"
        "| 故障码: E17 | 处理办法: 复位 |\n"
        "E18\t处理办法: 关机\n"
        "E19\t现象: 无显示\n"
        "处理办法: 重启\n"
        "| E20 | E21 | 处理办法: 未知 |"
    )
    assert record(table) == (["复位"], False)
    assert record(table, code="e18") == (["关机"], False)
    for code in ("E19", "E20", "E21", None):
        assert not record(table, code=code)[0]


def test_one_record_many_fields_and_repeated_codes():
    text = "故障码: E17\n处理办法: 复位\n处理办法=关机\n故障码: E18\n处理办法: 重启"
    assert record(text) == (["复位", "关机"], False)
    assert record(text + "\n故障码: e17\n处理办法: 取消") == (["复位", "关机", "取消"], False)
    assert record(text + "\n故障码: e17\n其他: 缺少处理办法") == (["复位", "关机"], True)


@pytest.mark.parametrize("separator", [":", "=", "："])
def test_check_the_identifier_field_itself(separator):
    text = "Manual\nSKU" + separator + " SKU-7_A.3/X"
    assert record(text, code="sku-7_a.3/x", key="SKU") == (["SKU-7_A.3/X"], False)
    assert record(text, code=None, key="SKU") == (["SKU-7_A.3/X"], False)


def test_legacy_field_only_checks_remain_literal():
    text = "处理办法: 复位\n提示: 可查 E17 和 E18\n处理办法: 关机"
    assert record(text, code=None) == (["复位", "关机"], False)
    assert not record(text)[0]
    assert record("故障码: E17\n这是 E17 的使用说明。\n处理办法: 复位", code=None) == (
        ["复位"],
        False,
    )
    assert record("故障码:\tE17\n处理办法:\t复位") == (["复位"], False)
