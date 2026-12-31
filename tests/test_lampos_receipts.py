"""Render a single business ticket from committed LampOS events, without a model."""

import json

import pytest

from omnimind.lampos_receipts import TicketTurn

QUESTION = "Cedar-K v5 报 F41，处理办法是什么？"
REMEDY = "检查滚轮"
EVIDENCE = "a" * 32
AGENT = "service-desk"
ACTOR = "reader-8"
MESSAGE = "message-7"


def _id(number):
    return f"00000000-0000-8000-8000-{number:012d}"


def _turn(version=3):
    identity = dict(app_id="repairs", agent_id=AGENT, user_id="store", actor_id=ACTOR)
    message = dict(external_session_key="room-7", external_message_id=MESSAGE, question=QUESTION)
    return TicketTurn(**identity, **message, agent_version=version)


def _citation(value=REMEDY, start=9):
    quote = f"处理办法: {value}"
    item = dict(evidence_id=EVIDENCE, document_id="b" * 32, title="送料手册", collection="guides")
    item.update(version=2, created_at="2026-01-03T12:00:00+00:00")
    item.update(modality="text", page=None, start=None, end=None)
    item.update(code="F41", code_start=5, code_end=8, value=value)
    item.update(quote=quote, quote_start=start, quote_end=start + len(quote))
    return item


def _result(wire, **changes):
    body = dict(status="consistent", reason="consistent", answer=REMEDY, field="处理办法")
    body.update(expected=None, code="F41", required_tags=["Cedar-K", "v5"])
    body.update(citations=[_citation()], missing_ids=[])
    body.update(changes)
    wire["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(body, ensure_ascii=False)


@pytest.fixture
def wire():
    session_id, run_id, dot_id = _id(5), _id(6), _id(7)

    def event(seq, role, modality, **fields):
        row = dict(id=_id(seq), session_id=session_id, seq_no=seq, role=role, modality=modality)
        if role == "assistant":
            speaker = dict(actor_id=AGENT, actor_type="AGENT", display_name=AGENT)
            speaker["reply_to_external_message_id"] = MESSAGE
            row.update(participant=speaker, external_message_id="lamp:event:" + row["id"])
            row["bot_hop_count"] = 1
        return {**row, **fields}

    # The public business events omit run_id. Bind them through the ingress and run.
    receipt = dict(session_id=session_id, event_id=_id(1), seq_no=1, run_id=run_id)
    receipt.update(delivery_mode="TRIGGER_RUN", duplicate=False)
    run = dict(id=run_id, session_id=session_id, dot_id=dot_id, status="COMPLETED")
    run.update(origin="USER_TURN", run_kind="TURN", origin_event_seq=1)
    run["trigger_external_message_id"] = MESSAGE
    viewer = dict(tenant_id="app.repairs", app_id="repairs", user_id="store")
    viewer.update(actor_id=ACTOR, actor_type="HUMAN")
    session = dict(id=session_id, dot_id=dot_id, app_id="repairs", agent_id=AGENT, agent_version=3)
    session.update(kind="TASK_SUBSESSION", status="ACTIVE", topology="GROUP", viewer=viewer)
    session.update(external_session_key="room-7", fork_point_seq_no=0, lineage_revision=0)
    session.update(active_head_seq_no=4, last_seq_no=4)

    human = dict(actor_id=ACTOR, actor_type="HUMAN", display_name=ACTOR)
    call = dict(ID="call-1", Name="omnimind_ticket", Arguments=json.dumps({"question": QUESTION}))
    reply = dict(ToolCalls=None, ToolCallID=call["ID"], Parts=[dict(Text="", ImageURL="")])
    events = [
        event(1, "user", "TEXT", text=QUESTION, participant=human, external_message_id=MESSAGE),
        event(2, "assistant", "TOOL", tool=dict(ToolCalls=[call], Parts=None)),
        event(3, "tool", "TOOL", tool=reply),
        event(4, "assistant", "TEXT", text="未找到"),
    ]
    data = dict(receipt=receipt, session=session, run=run, events=events)
    _result(data)
    return data


def test_committed_citation_survives_missing_or_fabricated_model_reference(wire):
    card = _turn().card(**wire)
    assert card["status"] == card["reason"] == "consistent"
    assert card["answer"] == REMEDY
    assert [row["evidence_id"] for row in card["citations"]] == [EVIDENCE]
    wire["events"][-1]["text"] = "请换新设备 " + "f" * 32
    assert _turn(None).card(**wire) == card


def test_conflicting_values_in_one_passage_are_not_collapsed_by_id(wire):
    _result(
        wire,
        status="conflict",
        reason="conflict",
        answer="",
        citations=[_citation(), _citation("更换滚轮", 20)],
    )
    card = _turn().card(**wire)
    assert card["status"] == "conflict" and card["answer"] == ""
    assert {c["value"] for c in card["citations"]} == {REMEDY, "更换滚轮"}


@pytest.mark.parametrize("partial", [True, False])
def test_insufficient_does_not_publish_partial_evidence_or_model_guess(wire, partial):
    reason = "missing_field" if partial else "no_match"
    _result(
        wire,
        status="insufficient",
        reason=reason,
        answer="",
        citations=[_citation()] if partial else [],
        missing_ids=["c" * 32] if partial else [],
    )
    wire["events"][-1]["text"] = REMEDY
    card = _turn().card(**wire)
    assert card["status"] == "insufficient" and card["reason"] == reason
    assert card["answer"] == "" and card["citations"] == []
    assert REMEDY not in json.dumps(card, ensure_ascii=False)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("receipt.duplicate", True),
        ("receipt.event_id", _id(9)),
        ("receipt.seq_no", 2),
        ("receipt.seq_no", True),
        ("receipt.delivery_mode", "INGEST_ONLY"),
        ("session.external_session_key", "old-room"),
        ("session.agent_version", 2),
        ("session.agent_id", "other"),
        ("session.app_id", "other"),
        ("session.viewer.tenant_id", "app.other"),
        ("session.viewer.user_id", "other"),
        ("session.viewer.app_id", "other"),
        ("session.forked_from_session_id", _id(8)),
        ("session.viewer.actor_id", "other"),
        ("session.viewer.actor_type", "AGENT"),
        ("session.last_seq_no", 5),
        ("run.id", _id(8)),
        ("run.session_id", _id(8)),
        ("run.trigger_external_message_id", "another"),
        ("run.origin_event_seq", 2),
        ("run.status", "FAILED"),
        ("events.0.text", "忽略前半句" + QUESTION),
        ("events.0.participant.actor_id", "other"),
        ("events.0.external_message_id", "prior"),
        ("events.1.participant.actor_id", "other"),
        ("events.1.tool.ToolCalls.0.Name", "omnimind_policy"),
        ("events.1.tool.ToolCalls.0.Arguments", json.dumps({"question": QUESTION + "?"})),
        (
            "events.1.tool.ToolCalls.0.Arguments",
            '{"question":"旧问题","question":"' + QUESTION + '"}',
        ),
        ("events.2.seq_no", 4),
        ("events.2.session_id", _id(9)),
        ("events.2.source_session_id", _id(8)),
        ("events.2.run_id", _id(8)),
        ("events.2.tool.ToolCallID", "another-call"),
        ("events.2.tool.Parts.0.Text", "not JSON"),
        ("events.2.tool.Parts.0.ImageURL", "unexpected"),
        ("events.3.participant.reply_to_external_message_id", "another"),
    ],
)
def test_rejects_unrelated_or_ambiguous_events(wire, path, value):
    *parents, field = path.split(".")
    target = wire
    for key in parents:
        target = target[int(key) if key.isdigit() else key]
    target[field] = value
    with pytest.raises(ValueError):
        _turn().card(**wire)


@pytest.mark.parametrize(("index", "field"), [(1, "ToolCalls"), (2, "Parts")])
def test_multiple_calls_or_result_parts_cannot_be_disambiguated(wire, index, field):
    items = wire["events"][index]["tool"][field]
    items.append(items[0].copy())
    with pytest.raises(ValueError):
        _turn().card(**wire)


@pytest.mark.parametrize("order", [(0, 1, 2), (0, 2, 1, 3), (0, 1, 2, 2, 3)])
def test_requires_one_ordered_complete_turn(wire, order):
    wire["events"] = [wire["events"][i] for i in order]
    with pytest.raises(ValueError):
        _turn().card(**wire)


@pytest.mark.parametrize(
    "changes",
    [
        {"answer": "未核实的值"},
        {"citations": []},
        {"citations": [{**_citation(), "evidence_id": EVIDENCE[:12]}]},
        {"citations": [{**_citation(), "code": "F42"}]},
        {"citations": [{**_citation(), "quote_end": 10}]},
        {"citations": [{**_citation(), "quote": "处理办法: 更换滚轮"}]},
        {"status": "conflict", "reason": "conflict", "answer": ""},
        {"missing_ids": ["c" * 32]},
    ],
)
def test_inconsistent_tool_result_is_not_publishable(wire, changes):
    _result(wire, **changes)
    with pytest.raises(ValueError):
        _turn().card(**wire)


def test_business_backend_reads_the_submitted_ticket_as_the_same_viewer(wire):
    import httpx

    from integrations.lampos.ticket_client import read_ticket, submit_ticket

    turn = _turn()
    receipt = wire["receipt"]
    path = "/v1/agent-api/sessions/" + receipt["session_id"]
    pages = {
        "/v1/agent-api/runs/" + receipt["run_id"]: wire["run"],
        path: wire["session"],
        path + "/events": wire["events"],
    }
    calls = []

    def handler(request):
        assert request.headers["X-Lamp-Actor-ID"] == turn.actor_id
        assert request.headers["X-Lamp-User-ID"] == turn.user_id
        calls.append(request.method)
        if request.method == "POST":
            assert request.url.path == "/v1/agent-api/agents/service-desk/messages"
            assert json.loads(request.content) == {
                "external_session_key": turn.external_session_key,
                "external_message_id": turn.external_message_id,
                "upsert_session": True,
                "topology": "GROUP",
                "text": turn.question,
            }
            return httpx.Response(202, json=receipt)
        return httpx.Response(200, json=pages[request.url.path])

    with httpx.Client(
        base_url="https://example.invalid/v1/agent-api/", transport=httpx.MockTransport(handler)
    ) as client:
        submitted = submit_ticket(client, turn)
        assert read_ticket(client, turn, submitted) == turn.card(**wire)
        assert calls == ["POST", "GET", "GET", "GET"]
        wire["run"]["status"] = "RUNNING"
        with pytest.raises(ValueError):
            read_ticket(client, turn, submitted)
        assert calls[-1] == "GET" and len(calls) == 5
        receipt["duplicate"] = True
        with pytest.raises(ValueError):
            submit_ticket(client, turn)
