"""Display real local policy results through the committed Agent API event shape."""

import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest
from test_lampos_receipts import _turn as ticket_turn
from test_lampos_receipts import wire as wire
from test_policy import library as library

from omnimind.lampos_receipts import PolicyTurn
from omnimind.policy import PolicyRequest, resolve_policy
from omnimind.types import Principal

_TRAVEL = (Path(__file__).parents[1] / "examples" / "policies" / "travel.txt").read_text("utf8")
_QUERY = dict(code="TR-7", department="研发部", on="2026-10-08", field="住宿上限")
_READER = Principal("demo", frozenset({"travel"}), subject="reader-8")


@pytest.fixture
def issue(wire, library):
    kb, add = library

    def prepare(text=_TRAVEL, **options):
        add(text=text)
        args = {**_QUERY, **options}
        tool = resolve_policy(kb, _READER, PolicyRequest(**args))
        identity = asdict(ticket_turn())
        identity["question"] = f"{args['on']} 研发部按 TR-7 的住宿上限是多少？"
        user, proposal, _, final = wire["events"]
        user["text"] = identity["question"]
        proposal["tool"]["ToolCalls"][0].update(Name="omnimind_policy", Arguments=json.dumps(args))
        final["text"] = "上限是 999 元"
        tags = tuple(args.pop("required_tags", ()))
        return PolicyTurn(**identity, **args, required_tags=tags), tool

    return prepare


def _card(wire, turn, tool):
    wire["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(tool, ensure_ascii=False)
    return turn.card(**wire)


@pytest.mark.parametrize(
    ("day", "amount", "boundary"),
    [
        ("2026-10-07", "320 元", "expires_on"),
        ("2026-10-08", "420 元", "effective_through"),
        ("2027-01-31", "420 元", "effective_through"),
    ],
)
def test_only_the_applicable_record_is_displayed(wire, issue, day, amount, boundary):
    turn, tool = issue(on=day)
    card = _card(wire, turn, tool)
    assert card["status"] == card["reason"] == "consistent"
    assert card["answer"] == amount
    (row,) = card["citations"]
    assert row == {k: v for k, v in tool["citations"][0].items() if k not in ("start", "end")}
    assert row["scope"].keys() == {"code", "department", "effective_from", boundary}
    for line in (row, *row["scope"].values()):
        assert _TRAVEL[line["quote_start"] : line["quote_end"]] == line["quote"]


def test_conflicting_rules_in_one_segment_keep_both_quotations(wire, issue):
    turn, tool = issue(_TRAVEL.replace("失效日期", "有效期至"))
    card = _card(wire, turn, tool)
    assert card["status"] == card["reason"] == "conflict" and card["answer"] == ""
    old, new = card["citations"]
    assert old["evidence_id"] == new["evidence_id"] and old["quote_start"] < new["quote_start"]
    assert [old["value"], new["value"]] == ["320 元", "420 元"]
    with pytest.raises(ValueError):
        _card(
            wire, turn, {**tool, "status": "consistent", "reason": "consistent", "answer": "420 元"}
        )
    tool["citations"][1]["version"] += 1
    with pytest.raises(ValueError):
        _card(wire, turn, tool)


@pytest.mark.parametrize(
    ("text", "options", "reason"),
    [
        (_TRAVEL, {"on": "2027-02-01"}, "not_applicable"),
        (_TRAVEL, {"code": "TR-8"}, "not_found"),
        (_TRAVEL + "\n适用地区：上海", {}, "invalid_record"),
        (_TRAVEL.replace("失效日期", "有效期至").replace("320", "420"), {}, "ambiguous"),
        ("\n\n".join([_TRAVEL.split("\n\n")[1]] * 7), {}, "truncated"),
    ],
)
def test_no_answer_or_candidates_on_uncertainty(wire, issue, text, options, reason):
    turn, tool = issue(text, **options)
    expected = dict(status="insufficient", reason=reason, answer="", citations=[])
    assert _card(wire, turn, tool) == expected
    tool["answer"] = "420 元"
    with pytest.raises(ValueError):
        _card(wire, turn, tool)


def test_multi_value_rule_with_omitted_lines_and_explicit_filters(wire, issue):
    text = _TRAVEL.replace("住宿上限：", "字段.提交时间：09:30\n字段.住宿上限：").replace(
        "\n", "\r\n"
    )
    turn, tool = issue(text, collection="travel", required_tags=["public"])
    card = _card(wire, turn, tool)
    assert card["answer"] == "420 元"
    (line,) = card["citations"]
    assert text[line["quote_start"] : line["quote_end"]] == "字段.住宿上限：420 元"
    for change in ({"collection": None}, {"required_tags": ()}, {"required_tags": ("other",)}):
        with pytest.raises(ValueError):
            _card(wire, replace(turn, **change), tool)


@pytest.mark.parametrize("filters", [{}, {"collection": "travel", "required_tags": ["public"]}])
def test_backend_can_read_a_saved_turn_after_json_roundtrip(wire, issue, filters):
    original, tool = issue(**filters)
    saved = json.loads(json.dumps(asdict(original)))
    restored = PolicyTurn(**saved)
    saved["required_tags"].append("later")
    assert original == restored
    assert _card(wire, restored, tool)["answer"] == "420 元"


def test_invalid_backend_query_never_starts_a_turn():
    for change in (
        {"on": "2026-02-29"},
        {"code": "TR-*"},
        {"field": "生效日期"},
        {"department": " 研发部"},
        {"required_tags": ("a", "a")},
        {"required_tags": "a"},
        {"required_tags": {"a"}},
        {"required_tags": ["a", "a"]},
    ):
        with pytest.raises(ValueError):
            PolicyTurn(**asdict(ticket_turn()), **{**_QUERY, **change})


def test_call_and_echo_must_each_match_the_backend_query(wire, issue):
    turn, tool = issue()
    call = wire["events"][1]["tool"]["ToolCalls"][0]
    for change in (
        {"code": "TR-8"},
        {"on": "2026-10-07"},
        {"department": "财务部"},
        {"field": "餐补"},
        {"collection": "travel"},
        {"required_tags": ["public"]},
        {"collection": None},
    ):
        call["Arguments"] = json.dumps({**_QUERY, **change})
        with pytest.raises(ValueError):
            _card(wire, turn, tool)
        call["Arguments"] = json.dumps(_QUERY)
        with pytest.raises(ValueError):
            _card(wire, turn, {**tool, **change})


def test_completed_session_and_unique_policy_call_are_mandatory(wire, issue):
    turn, tool = issue()
    for change in ({"question": "财务部呢？"}, {"actor_id": "other"}, {"agent_version": 2}):
        with pytest.raises(ValueError):
            _card(wire, replace(turn, **change), tool)
    call = wire["events"][1]["tool"]["ToolCalls"][0]
    call["Name"] = "omnimind_ticket"
    with pytest.raises(ValueError):
        _card(wire, turn, tool)
    call["Name"] = "omnimind_policy"
    wire["events"][2]["tool"]["ToolCallID"] = "other-call"
    with pytest.raises(ValueError):
        _card(wire, turn, tool)


def test_old_rule_cannot_be_reused_on_its_expiry_day(wire, issue):
    _, old = issue(on="2026-10-07")
    turn, current = issue()
    with pytest.raises(ValueError):
        _card(wire, turn, {**current, "answer": old["answer"], "citations": old["citations"]})
    # Same code, department and evidence ID, but the offsets point to the other rule.
    current["citations"][0]["scope"]["code"] = old["citations"][0]["scope"]["code"]
    with pytest.raises(ValueError):
        _card(wire, turn, current)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("answer", "999 元"),
        ("citations.0.document_id", "partial"),
        ("citations.0.evidence_id", "partial"),
        ("citations.0.collection", "drafts"),
        ("citations.0.version", True),
        ("citations.0.modality", "pdf"),
        ("citations.0.created_at", ""),
        ("citations.0.quote", "住宿上限：999 元"),
        ("citations.0.quote_start", 0),
        ("citations.0.scope.code.value", "TR-8"),
        ("citations.0.scope.department.quote", "适用部门：财务部"),
        ("citations.0.scope.effective_from.value", "2027-10-08"),
        ("citations.0.scope.effective_through.quote", "失效日期：2027-01-31"),
    ],
)
def test_mismatched_source_or_quotation_is_rejected(wire, issue, path, value):
    turn, tool = issue(collection="travel", required_tags=["public"])
    *parents, name = path.split(".")
    target = tool
    for key in parents:
        target = target[int(key) if key.isdigit() else key]
    target[name] = value
    with pytest.raises(ValueError):
        _card(wire, turn, tool)
