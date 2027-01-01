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


def _identity(version=3):
    identity = dict(app_id="repairs", agent_id=AGENT, user_id="store", actor_id=ACTOR)
    message = dict(external_session_key="room-7", external_message_id=MESSAGE, question=QUESTION)
    return dict(**identity, **message, agent_version=version)


def _turn(version=3):
    return TicketTurn(**_identity(version))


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


@pytest.mark.parametrize("reason", ["missing_field", "no_match", "historical_request"])
def test_insufficient_does_not_publish_partial_evidence_or_model_guess(wire, reason):
    partial = reason == "missing_field"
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


def _filtered(wire, **filters):
    from dataclasses import replace

    arguments = {"question": QUESTION, **filters}
    wire["events"][1]["tool"]["ToolCalls"][0]["Arguments"] = json.dumps(arguments)
    return replace(_turn(), **filters)


def test_business_card_replays_a_scoped_custom_field(wire, tmp_path, monkeypatch):
    from contextlib import closing
    from dataclasses import asdict

    from omnimind.core import KnowledgeBase
    from omnimind.ticket import TicketRequest, resolve_ticket
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    field = "Repair (A.1)"
    tags = ["Cedar-K", "v5"]
    options = dict(collection="guides", code="F41", required_tags=tags, field=field)
    turn = _filtered(wire, **options)
    recovered = TicketTurn(**json.loads(json.dumps(asdict(turn))))
    assert recovered == turn
    person = Principal("team", frozenset({"guides", "drafts"}), True)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        for collection, action in (("guides", REMEDY), ("drafts", "内部建议")):
            path = tmp_path / (collection + ".txt")
            path.write_text(f"F41\n{field}: {action}", encoding="utf8")
            kb.ingest(person, path, collection, tags=tags)
        ticket = TicketRequest(question=QUESTION, **options)
        result = resolve_ticket(kb, person, ticket)
        assert result["status"] == "consistent" and result["answer"] == REMEDY
        wire["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(result)
        tags.clear()
        assert recovered.required_tags == turn.required_tags == ("Cedar-K", "v5")
        card = turn.card(**wire)
        assert card == recovered.card(**wire)
        (row,) = card["citations"]
        assert row["collection"] == "guides" and card["field"] == field
        assert row["quote"] == f"{field}: {REMEDY}"
        with pytest.raises(ValueError):
            _turn().card(**wire)


@pytest.mark.parametrize("changed", ["requested", "scope", "field", "tags", "code", "label"])
def test_card_rejects_a_change_to_the_selected_record(wire, changed):
    args = dict(collection="guides", field="Remedy", required_tags=["Cedar-K", "v5"], code="F41")
    turn = _filtered(wire, **args)
    row = _citation()
    row["quote"] = f"Remedy: {REMEDY}"
    row["quote_end"] = row["quote_start"] + len(row["quote"])
    changes = dict(requested=args, field="Remedy", citations=[row])
    _result(wire, **changes)
    assert turn.card(**wire)["answer"] == REMEDY
    if changed == "requested":
        changes["requested"] = {**args, "collection": "drafts"}
    elif changed == "scope":
        row["collection"] = "drafts"
    elif changed == "field":
        changes["field"] = "处理办法"
    elif changed == "tags":
        changes["required_tags"] = ["Cedar-K", "v4"]
    elif changed == "code":
        changes["code"] = row["code"] = "F42"
    else:
        row["quote"] = row["quote"].replace("Remedy", "Ticket")
    _result(wire, **changes)
    with pytest.raises(ValueError):
        turn.card(**wire)


def test_ticket_filters_survive_an_insufficient_result(wire):
    turn = _filtered(wire, collection="guides")
    _result(
        wire,
        requested={"collection": "guides"},
        status="insufficient",
        reason="no_match",
        answer="",
        citations=[],
    )
    assert turn.card(**wire)["status"] == "insufficient"
    _result(wire, status="insufficient", reason="no_match", answer="", citations=[])
    with pytest.raises(ValueError):
        turn.card(**wire)


# A document tag can match while every individual occurrence lies outside the requested version.
@pytest.mark.parametrize(
    ("other", "detail", "expected"),
    [
        ("v6", "处理办法: 更换滤芯", "no_match"),
        ("v6", "现象: 黄灯", "no_match"),
        ("v5", "现象: 黄灯", "missing_field"),
    ],
)
def test_ticket_card_distinguishes_scope_from_missing_remedy(
    wire, tmp_path, monkeypatch, other, detail, expected
):
    from contextlib import closing

    from omnimind.core import KnowledgeBase
    from omnimind.ticket import TicketRequest, resolve_ticket
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    turn = _filtered(wire, collection="guides")
    person = Principal("team", frozenset({"guides"}), True)
    path = tmp_path / "manual.txt"
    path.write_text(
        "型号: Cedar-K\n固件版本: v5\n故障码: F40\n处理办法: 重启\n\n"
        f"型号: Cedar-K\n固件版本: {other}\n故障码: F41\n{detail}\n",
        encoding="utf8",
    )
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        kb.ingest(person, path, "guides", tags=["Model:Cedar-K", "v5", "v6"])
        result = resolve_ticket(kb, person, TicketRequest(question=QUESTION, collection="guides"))
    assert result["status"] == "insufficient" and result["citations"] == []
    wire["events"][2]["tool"]["Parts"][0]["Text"] = json.dumps(result)
    card = turn.card(**wire)
    assert card["reason"] == expected and not card["answer"]
    assert bool(result["missing_ids"]) == (expected == "missing_field")


def test_printed_firmware_stays_with_the_remedy(wire, tmp_path, monkeypatch):
    from contextlib import closing

    from omnimind.core import KnowledgeBase
    from omnimind.ticket import TicketRequest, resolve_ticket
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    person = Principal("team", frozenset({"guides"}), True)
    path = tmp_path / "manual.txt"
    path.write_text(
        f"型号: Cedar-K\n固件版本: v5\n故障码: F41\n处理办法: {REMEDY}\n\n"
        "型号: Cedar-K\n固件版本: v6\n故障码: F41\n处理办法: 查看日志",
        encoding="utf8",
    )
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        kb.ingest(person, path, "guides", tags=["Model:Cedar-K", "v5", "v6"])
        result = resolve_ticket(kb, person, TicketRequest(question=QUESTION))
    assert result["status"] == "consistent" and result["answer"] == REMEDY
    raw = result["citations"][0]["scope"]
    _result(wire, **result)
    row = _turn().card(**wire)["citations"][0]
    assert row["scope"] == raw and raw["version"]["quote"] == "固件版本: v5"
    raw["version"]["value"] = "v6"
    _result(wire, **result)
    with pytest.raises(ValueError):
        _turn().card(**wire)
    raw["version"]["quote"] = "固件版本: v6"
    _result(wire, **result)
    with pytest.raises(ValueError):
        _turn().card(**wire)


def test_card_keeps_the_pdf_row_and_drops_unrelated_metadata(wire, tmp_path, monkeypatch):
    from contextlib import closing

    from reportlab.pdfgen.canvas import Canvas

    from omnimind.core import KnowledgeBase
    from omnimind.ticket import TicketRequest, resolve_ticket
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    person = Principal("team", frozenset({"guides"}), True)
    path = tmp_path / "manual.pdf"
    pdf = Canvas(str(path), pagesize=(660, 300))
    for i, cells in enumerate(
        [
            ["Model", "Firmware", "Code", "Remedy"],
            ["Cedar-K", "v6", "F41", "Wait"],
            ["Cedar-K", "v5", "F41", "Check cable"],
        ]
    ):
        for j, value in enumerate(cells):
            pdf.drawString(22 + j * 165, 255 - i * 33, value)
    pdf.save()
    options = dict(collection="guides", field="Remedy")
    turn = _filtered(wire, **options)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        kb.ingest(person, path, "guides", tags=["Cedar-K", "v5", "v6"])
        result = resolve_ticket(kb, person, TicketRequest(question=QUESTION, **options))
    assert result["answer"] == "Check cable"
    raw = result["citations"][0]
    _result(wire, **result)
    card = turn.card(**wire)
    row = card["citations"][0]
    assert row["table"] == raw["table"] and row["scope"] == raw["scope"]
    assert row["scope"]["version"]["value"] == "v5" and row["page"] == 1
    raw["scope"]["version"]["header"]["unused"] = "extra"
    raw["table"]["unused"] = "extra"
    _result(wire, **result)
    assert turn.card(**wire) == card
    raw["scope"]["version"]["header"]["quote"] = "Location"
    _result(wire, **result)
    with pytest.raises(ValueError):
        turn.card(**wire)
    raw["scope"]["version"]["header"]["quote"] = "Firmware"
    raw["table"]["value_quad"][0][1] = 7
    _result(wire, **result)
    with pytest.raises(ValueError):
        turn.card(**wire)
