"""Standalone policy records with calendar semantics and exact source quotes."""

from __future__ import annotations

from datetime import date, datetime

import pytest

from omnimind.policy_fields import is_reserved_field, parse_policy

_ID = "TR-9/A.2"
_LEAP_DAY = date(2028, 2, 29)
_ZH = (
    "制度编号：TR-9/A.2\n"
    "适用部门：运营部\n"
    "生效日期：2028-02-01\n"
    "有效期至：2028-02-29\n"
    "报销限额：300 元"
)
_EN = (
    "Policy ID: tr-9/a.2\n"
    "Department: Field Operations\n"
    "Effective from: 2028-02-29\n"
    "Expires on: 2028-03-03\n"
    "Value.Shift start: 09:30\n"
    "Value.Limit: 75 EUR"
)


def check(text=_ZH, **overrides):
    args = {"code": _ID.lower(), "department": "运营部", "on": _LEAP_DAY, "field": "报销限额"}
    return parse_policy(text, **{**args, **overrides}).applicable


def test_offsets_and_original_spelling_across_records_and_line_endings():
    first = _ZH.replace("300 元", "300 元 🧾")
    second = _EN.replace("\n", "\r\n").replace("Value.Limit: 75 EUR", "  Value.Limit ： 75 EUR  ")
    text = "\n\r\n" + first + "\r\n \t\r\n" + second + "\r\n"
    [item] = check(text, code=_ID, department=" Field Operations  ", field="Limit")
    assert item["value"] == "75 EUR" and item["quote"] == "  Value.Limit ： 75 EUR  "
    assert set(item) == {"value", "quote", "quote_start", "quote_end", "scope"}
    scope = item["scope"]
    assert {k: v["value"] for k, v in scope.items()} == {
        "code": "tr-9/a.2",
        "department": "Field Operations",
        "effective_from": "2028-02-29",
        "expires_on": "2028-03-03",
    }
    for name, citation in scope.items():
        assert set(citation) == {"value", "quote", "quote_start", "quote_end"}, name
    for citation in [item, *scope.values()]:
        assert text[citation["quote_start"] : citation["quote_end"]] == citation["quote"]
        assert citation["quote_start"] > len(first)
    [time] = check(text, department="Field Operations", field="Shift start")
    assert time["value"] == "09:30"


@pytest.mark.parametrize(
    ("on", "included"),
    [
        (date(2028, 1, 31), False),
        (date(2028, 2, 1), True),
        (_LEAP_DAY, True),
        (date(2028, 3, 1), False),
    ],
)
def test_inclusive_bounds(on, included):
    assert bool(check(on=on)) is included


def test_single_day_and_adjacent_exclusive_periods():
    single = _ZH.replace("2028-02-01", "2028-02-29")
    previous = _ZH.replace("有效期至", "失效日期").replace("300 元", "200 元")
    for text in (previous + "\n\n" + single, single + "\n\n" + previous):
        [yesterday] = check(text, on=date(2028, 2, 28))
        assert yesterday["value"] == "200 元"
        assert yesterday["scope"]["expires_on"]["quote"] == "失效日期：2028-02-29"
        [today] = check(text)
        assert today["value"] == "300 元"
        assert today["scope"]["effective_through"]["quote"] == "有效期至：2028-02-29"
        assert check(text, on=date(2028, 3, 1)) == []


@pytest.mark.parametrize("token", ["长期有效", "open-ended", "OPEN-ENDED"])
def test_explicit_unbounded_validity_does_not_override_start(token):
    text = _ZH.replace("2028-02-29", token)
    assert check(text, on=date(2028, 1, 31)) == []
    [row] = check(text, on=date.max)
    assert row["scope"]["effective_through"]["value"] == token
    with pytest.raises(ValueError):
        check(text.replace("有效期至", "失效日期"))


def test_date_max_does_not_require_an_exclusive_successor():
    assert check(_ZH.replace("2028-02-29", "9999-12-31"), on=date.max)[0]["value"] == "300 元"


def test_overlapping_complete_entries_are_preserved_with_distinct_locations():
    changed = _ZH.replace("300 元", "250 元")
    for text in (_ZH + "\n\n" + changed, changed + "\n\n" + _ZH):
        items = check(text)
        assert len(items) == 2
        assert {item["value"] for item in items} == {"250 元", "300 元"}
        assert items[0]["quote_end"] <= items[1]["scope"]["code"]["quote_start"]


def test_exact_code_department_and_field_boundaries():
    assert check(code="TR-9") == []
    assert check(code="TR-9/A.20") == []
    assert check(department="运营") == []
    assert check(_EN, department="field Operations", field="Limit") == []
    assert check(_EN, department="Field  Operations", field="Limit") == []
    assert (
        check(_ZH.replace("适用部门：运营部", "适用部门： 运营部  "), department=" 运营部 ")[0][
            "value"
        ]
        == "300 元"
    )
    with pytest.raises(ValueError):
        check(_EN, department="Field Operations", field="limit")


def test_unrelated_complete_records_can_have_different_custom_fields():
    no_limit = _ZH.replace("报销限额：300 元", "审批人：经理")
    others = [
        no_limit.replace(_ID, "TR-9/A.20"),
        no_limit.replace("运营部", "售后部"),
        no_limit.replace("有效期至", "失效日期"),
    ]
    assert check("\n\n".join(others)) == []
    assert len(check("\n\n".join(others + [_ZH]))) == 1
    with pytest.raises(ValueError):
        check(_ZH + "\n\n" + no_limit)


@pytest.mark.parametrize(
    "broken",
    [
        "",
        "\n\n",
        _ZH.replace("制度编号：TR-9/A.2\n", ""),
        _ZH.replace("制度编号：TR-9/A.2", "制度编号：TR-9/A.2、TR-9/A.3"),
        _ZH.replace("制度编号：TR-9/A.2", "制度编号：TR--9"),
        _ZH.replace("适用部门：运营部\n", ""),
        _ZH.replace("运营部", "   "),
        _ZH.replace("生效日期：2028-02-01\n", ""),
        _ZH.replace("有效期至：2028-02-29\n", ""),
        _ZH.replace("报销限额：300 元", ""),
        _ZH.replace("报销限额：300 元", "报销限额："),
        _ZH.replace("报销限额：300 元", "报销限额=300 元"),
        _ZH.replace("生效日期：", "录入日期："),
        _ZH.replace("生效日期：", "生效日期：："),
        _ZH.replace("2028-02-01", "2028-03-01"),
        _ZH.replace("2028-02-29", "2028-02-01").replace("有效期至", "失效日期"),
        _ZH.replace("2028-02-29", "2027-02-29"),
        _ZH.replace("2028-02-29", "2028-2-29"),
        _ZH.replace("2028-02-29", "20280229"),
        _ZH.replace("2028-02-29", "2028-W09-2"),
        _ZH.replace("2028-02-29", "2028-02-29T08:00:00Z"),
        _ZH.replace("2028-02-29", "２０２８-０２-２９"),
        _ZH.replace("2028-02-29", "未注明"),
        _ZH + "\n失效日期：2028-03-01",
        _ZH + "\nDepartment: Field Operations",
        _ZH + "\n报销限额: 300 元",
        _EN + "\nLIMIT: 90 EUR",
        _ZH + "\n同类案件请联系财务部",
        _ZH + " 适用部门：售后部",
        _ZH + "\n" + _EN,
        _ZH.replace("生效日期：", "\n生效日期："),
        "审批人：负责人\n" + _ZH,
    ],
)
def test_incomplete_or_ambiguous_entries_are_not_usable(broken):
    with pytest.raises(ValueError):
        check(broken)


def test_an_incomplete_duplicate_cannot_be_hidden_by_a_good_record():
    for fragment in (
        "Policy ID: " + _ID,
        "制度编号：" + _ID + "\n报销限额：900 元",
        "报销限额：900 元",
    ):
        with pytest.raises(ValueError):
            check(_ZH + "\n\n" + fragment)


@pytest.mark.parametrize(
    "name",
    [
        "制度编号",
        "policy ID",
        "适用部门",
        "Department",
        "生效日期",
        "EFFECTIVE FROM",
        "有效期至",
        "Effective through",
        "失效日期",
        "Expires on",
    ],
)
def test_reserved_labels_are_scopes_not_answers(name):
    assert is_reserved_field(name)
    with pytest.raises(ValueError):
        check(field=name)
    assert not is_reserved_field("报销限额")
    assert not is_reserved_field("Department lead")


@pytest.mark.parametrize(
    "args",
    [
        {"department": " "},
        {"field": "报销限额："},
        {"code": "TR 9"},
        {"on": "2028-02-29"},
        {"on": datetime(2028, 2, 29, 1, 30)},
    ],
)
def test_invalid_request_cannot_turn_into_an_empty_match(args):
    with pytest.raises(ValueError):
        check(**args)


@pytest.mark.parametrize(
    "separator",
    [
        "/",
        "／",
        "，",
        "、",
        "；",
        "|",
        "｜",
        "+",
        "＋",
        " or ",
        " AND ",
        "&",
        "＆",
        "及",
        "和",
        "与",
        " 以及 ",
    ],
)
def test_do_not_discard_a_potentially_applicable_list(separator):
    for departments in (f"运营部{separator}法务部", f"财务部{separator}运营部"):
        grouped = _ZH.replace("运营部", departments).replace("300 元", "500 元")
        with pytest.raises(ValueError, match="list of departments"):
            check(grouped + "\n\n" + _ZH)
        expired = grouped.replace("有效期至", "失效日期")
        [active] = check(expired + "\n\n" + _ZH)
        assert active["value"] == "300 元"


def test_combined_departments_preserve_literal_names():
    other = _ZH.replace("运营部", "协和运营部")
    assert check(other) == []
    assert check(other, department="协和运营部")[0]["value"] == "300 元"
    assert check(_EN.replace("Field Operations", "R&D"), department="R&D", field="Limit")
    with pytest.raises(ValueError):
        check(_EN.replace("Field Operations", "R&D and Sales"), department="R&D", field="Limit")


@pytest.mark.parametrize(
    "extra", [" 失效日期=2027-05-06", " 生效日期＝2028-12-31", " 2027:900", " 88:99"]
)
def test_a_second_assignment_in_a_single_value_cannot_hide_a_qualifier(extra):
    with pytest.raises(ValueError):
        check(_ZH + extra)


def test_explicit_multi_value_records_are_not_silent_scope_conditions():
    text = _ZH.replace("报销限额", "字段.报销限额") + "\n字段.申请时间：09:30"
    [limit] = check(text)
    assert limit["value"] == "300 元" and limit["quote"] == "字段.报销限额：300 元"
    assert check(text, field="申请时间")[0]["value"] == "09:30"
    for extra in ["字段.生效日期：2028-02-01", "字段.报销限额：200 元", "适用地点：总部"]:
        with pytest.raises(ValueError):
            check(text + "\n" + extra)
