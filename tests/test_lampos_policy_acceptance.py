"""Check the policy runner against real local records, without a model or server."""

from __future__ import annotations

import io
import json
import os
import subprocess
from contextlib import closing
from copy import deepcopy
from types import SimpleNamespace

import numpy as np
import pytest

from integrations.lampos.acceptance import accept, policy_cases, support
from omnimind.core import KnowledgeBase
from omnimind.policy import PolicyRequest, resolve_policy
from omnimind.types import Principal


class _NoModel:
    name = "policy-test"

    def encode(self, items):
        return np.ones((len(items), 1), dtype=np.float32)


def _turn(kb, case):
    who = Principal(support.ACTORS[case.actor], frozenset({support.COLLECTION}), subject=case.actor)
    result = resolve_policy(kb, who, PolicyRequest(**case.params))
    session, run = f"s-{case.name}", f"r-{case.name}"
    message = case.name + "-first"
    actor = dict(actor_type="HUMAN", actor_id=case.actor)
    agent = dict(actor_type="AGENT", actor_id="manual-expert", reply_to_external_message_id=message)
    call = dict(Name="omnimind_policy", ID="check", Arguments=json.dumps(case.params))
    reply = dict(ToolCallID="check", Parts=[dict(Text=json.dumps(result, ensure_ascii=False))])
    text = " ".join([case.decision, *(row["evidence_id"] for row in result["citations"])])

    def event(n, role, modality, **body):
        return dict(
            session_id=session, seq_no=n, id=f"event-{n}", role=role, modality=modality, **body
        )

    return dict(
        session=session,
        run=run,
        events=[
            event(
                1,
                "user",
                "TEXT",
                participant=actor,
                external_message_id=message,
                text=case.question,
            ),
            event(2, "assistant", "TOOL", participant=agent, tool=dict(ToolCalls=[call])),
            event(3, "tool", "TOOL", tool=reply),
            event(4, "assistant", "TEXT", participant=agent, text=text),
        ],
        receipt=dict(
            seq_no=1,
            event_id="event-1",
            delivery_mode="TRIGGER_RUN",
            duplicate=False,
            session_id=session,
            run_id=run,
        ),
        session_info=dict(
            id=session,
            app_id="support",
            agent_id="manual-expert",
            agent_version=1,
            external_session_key=case.name + "-live",
            topology="GROUP",
            status="ACTIVE",
            kind="TASK_SUBSESSION",
            active_head_seq_no=4,
            last_seq_no=4,
            fork_point_seq_no=0,
            lineage_revision=0,
            dot_id="dot",
            viewer=dict(app_id="support", user_id="account", tenant_id="app.support", **actor),
        ),
        run_info=dict(
            id=run,
            session_id=session,
            dot_id="dot",
            origin="USER_TURN",
            run_kind="TURN",
            status="COMPLETED",
            origin_event_seq=1,
            trigger_external_message_id=message,
        ),
    )


@pytest.fixture
def cases(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    with closing(KnowledgeBase(tmp_path / "library", encoder=_NoModel())) as kb:
        results = policy_cases.seed(kb, tmp_path)
        return {case.name: (case, _turn(kb, case)) for case in results}


def _response(turn):
    return json.loads(turn["events"][2]["tool"]["Parts"][0]["Text"])


def test_policy_boundary_scope_and_original_quotes(cases):
    assert list(cases) == ["before", "current", "conflict", "expired", "other_actor"]
    former, current, conflict, expired, branch = cases.values()
    values = [_response(turn) for _, turn in cases.values()]
    assert [row["answer"] for row in values] == ["320 元", "420 元", "", "", "380 元"]
    assert former[0].refs == current[0].refs == expired[0].refs
    assert current[0].question == branch[0].question and current[0].actor != branch[0].actor
    assert _response(expired[1])["reason"] == "not_applicable"
    assert {r["value"] for r in _response(conflict[1])["citations"]} == {"360 元", "460 元"}
    original = policy_cases.TRAVEL.read_text(encoding="utf8")
    for result in values[:2]:
        (row,) = result["citations"]
        for item in (row, *row["scope"].values()):
            assert original[item["quote_start"] : item["quote_end"]] == item["quote"]
    for case, turn in cases.values():
        assert set(case.params) == {"code", "department", "on", "field"}
        assert all(value in case.question for value in case.params.values())
        assert all(
            marker not in case.direct_prompt + case.question for marker in case.inputs()["initial"]
        )
        score = case.score(turn, direct=True)
        assert score["passed"] and score["valid_policies"] == score["calls"] == 1
        assert case.check_card(turn)


def test_policy_failures_distinguish_authority_workflow_card_and_wording(cases):
    case, original = cases["current"]
    for extra in (
        {"department": "财务部"},
        {"field": "制度编号"},
        {"code": "TR-8"},
        {"on": "2026-10-07"},
        {"collection": support.COLLECTION},
        {"required_tags": ["travel"]},
    ):
        turn = deepcopy(original)
        turn["events"][1]["tool"]["ToolCalls"][0]["Arguments"] = json.dumps(
            {**case.params, **extra}
        )
        assert not case.score(turn, direct=True)["workflow"] and not case.check_card(turn)
    turn = deepcopy(original)
    turn["events"][1]["tool"]["ToolCalls"][0]["Name"] = support.TICKET
    assert not case.score(turn, direct=True)["workflow"] and not case.check_card(turn)
    turn = deepcopy(original)
    turn["events"][0]["text"] = "补充 " + case.question
    with pytest.raises(ValueError):
        case.score(turn, direct=True)
    assert not case.check_card(turn)
    turn = deepcopy(original)
    turn["session_info"]["viewer"]["actor_id"] = "customer-84"
    assert not case.check_card(turn)
    turn = deepcopy(original)
    turn["events"][-1]["text"] = "420 元"
    assert not case.score(turn, direct=True)["citations"] and case.check_card(turn)
    turn["events"][-1]["text"] = "420元 " + next(iter(case.refs))
    assert not case.score(turn, direct=True)["decision"]
    turn["events"][-1]["text"] = next(iter(cases["other_actor"][0].refs))
    with pytest.raises(support.ScopeMarker):
        case.score(turn, direct=True)


def test_policy_same_id_cannot_cover_a_different_period_or_wrong_offsets(cases):
    case, original = cases["current"]
    old = _response(cases["before"][1])["citations"][0]
    for change in ("wrong_block", "quote_start", "version", "code_offset", "date", "wrong_scope"):
        turn = deepcopy(original)
        body = _response(turn)
        row = body["citations"][0]
        if change == "wrong_block":
            body.update(citations=[old], answer="320 元")
        elif change == "code_offset":
            row["scope"]["code"]["quote_start"] = 0
        elif change == "date":
            row["scope"]["effective_from"]["value"] = "2026-10-07"
        elif change == "wrong_scope":
            row["scope"] = old["scope"]
        else:
            row[change] += 1
        turn["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(body)
        assert not case.score(turn, direct=True)["workflow"] and not case.check_card(turn)
    case, turn = cases["expired"]
    body = _response(turn)
    body.update(reason="not_found", candidates=[])
    turn["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(body)
    assert not case.score(turn, direct=True)["workflow"] and not case.check_card(turn)


@pytest.mark.asyncio
async def test_policy_pipe_keeps_reference_checks_separate_from_the_final_answer(
    cases, monkeypatch, capsys
):
    from integrations.lampos.acceptance import fixture

    case, turn = cases["current"]
    turn["events"][-1]["text"] = "证据不足"
    stream = io.BytesIO((json.dumps(turn) + "\n").encode())
    monkeypatch.setattr(fixture.sys, "stdin", SimpleNamespace(buffer=stream))
    await fixture.verify([case], direct=True)
    setup, verdict = map(json.loads, capsys.readouterr().out.splitlines())
    assert setup == {"prompt": policy_cases.PROMPT, "tickets": [case.inputs()]}
    assert verdict["card"] and verdict["workflow"] and not verdict["passed"]
    assert not verdict["decision"] and not verdict["citations"]


def test_policy_runner_counts_only_its_own_protocol(cases, tmp_path, monkeypatch):
    rows = []
    for case, turn in cases.values():
        result = case.score(turn, direct=True)
        result.update(
            card=case.check_card(turn),
            elapsed_us=1000,
            steps=2,
            prompt_tokens=15,
            generated_tokens=4,
        )
        rows.append(result)
    binary = tmp_path / "gateway.exe"
    binary.touch()
    report = tmp_path / "policy.json"

    def run(exe, test, seconds, folder, env):
        assert exe == binary
        if test == accept.CONTRACT:
            lines = [f"{accept.OVERLAY}:1: OMNI_PROTOCOL {accept._protocol_id()}"]
        else:
            assert test == accept.POLICY and seconds == 780
            lines = [f"{accept.OVERLAY}:2: OMNI_REPORT {json.dumps(row)}" for row in rows]
        lines.append(f"--- PASS: {test} (0.5s)")
        return subprocess.CompletedProcess([], 0, stdout="\n".join(lines).encode())

    monkeypatch.setattr(accept, "_invoke", run)
    monkeypatch.setattr(
        accept.sys,
        "argv",
        [
            "accept.py",
            "run",
            "--suite",
            "policy",
            "--binary",
            str(binary),
            "--report",
            str(report),
            "--model",
            "synthetic",
            "--port",
            "8080",
        ],
    )
    assert accept.main() == 0
    outcome = json.loads(report.read_bytes())
    assert outcome["protocol"] == "omnimind-lampos-policy-v1"
    assert outcome["cards_verified"] == outcome["fully_correct"] == outcome["tickets"] == 5
    assert outcome["correct_abstentions"] == 1 and outcome["exact_citations"] == 4
    assert outcome["both_actors_verified"]
    rows[0]["valid_tickets"] = rows[0].pop("valid_policies")
    wrong = accept._Run(passed=True, records=list(map(json.dumps, rows)))
    incomplete = accept._report(wrong, accept._protocol_id(), "synthetic", binary, policy=True)
    assert incomplete["failure"] == "invalid_results" and "fully_correct" not in incomplete
