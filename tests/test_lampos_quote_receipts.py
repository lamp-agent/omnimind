"""Verify one labelled WebVTT turn from the two committed LampOS tool exchanges."""

import json
from contextlib import closing
from copy import deepcopy
from dataclasses import asdict, replace
from pathlib import Path

import httpx
import pytest
from test_lampos_receipts import _id, _identity
from test_lampos_receipts import wire as wire

from integrations.lampos.ticket_client import read_turn, submit_turn, wait_turn
from omnimind.core import KnowledgeBase
from omnimind.lampos import _project
from omnimind.lampos_receipts import PolicyTurn, QuoteTurn, TicketTurn
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal

_QUERY = {"voice": "顾言", "phrase": "周四能交海报"}
_QUESTION = "顾言提到周四能交海报时，完整的原话是什么？"
_WORDS = "周四能交海报初稿，终稿要等到周五。"


def _turn(**options):
    return QuoteTurn(**{**_identity(), "question": _QUESTION, **_QUERY, **options})


@pytest.fixture(scope="module")
def responses(tmp_path_factory):
    path = Path(__file__).parents[1] / "examples" / "meeting" / "briefing.vtt"
    with pytest.MonkeyPatch.context() as env:
        env.setenv("OMNIMIND_ENCODER", "local")
        env.setenv("OMNIMIND_AUDIO_MODE", "off")
        env.setenv("OMNIMIND_OCR", "0")
        with closing(KnowledgeBase(tmp_path_factory.mktemp("quoted"))) as kb:
            viewer = Principal("team", frozenset({"meetings"}))
            kb.ingest(replace(viewer, write=True), path, "meetings", tags=["weekly"])
            found = locate_quotes(kb, viewer, MomentQuoteRequest(**_QUERY))
            [hit] = found["hits"]
            opened = _project(kb.evidence(viewer, hit["evidence_id"]), 6000)
            return found, {"evidence": opened}


def _result(wire, index, payload):
    wire["events"][index]["tool"]["Parts"][0]["Text"] = json.dumps(payload, ensure_ascii=False)


@pytest.fixture
def history(wire, responses):
    found, opened = responses
    wire["session"].update(active_head_seq_no=6, last_seq_no=6)
    user, proposal, result, final = wire["events"]
    user["text"] = _QUESTION
    proposal["tool"]["ToolCalls"][0].update(Name="omnimind_quotes", Arguments=json.dumps(_QUERY))
    read, evidence = deepcopy((proposal, result))
    read.update(id=_id(20), seq_no=4, external_message_id="lamp:event:" + _id(20))
    evidence.update(id=_id(21), seq_no=5)
    args = {"evidence_id": found["hits"][0]["evidence_id"]}
    read["tool"]["ToolCalls"][0].update(
        ID="call-2", Name="omnimind_evidence", Arguments=json.dumps(args)
    )
    evidence["tool"]["ToolCallID"] = "call-2"
    final.update(seq_no=6, text="周四能交终稿。" + "f" * 32)
    wire["events"] = [user, proposal, result, read, evidence, final]
    _result(wire, 2, found)
    _result(wire, 4, opened)
    return wire


def test_verified_card_uses_both_receipts_even_when_the_agent_disagrees(history, responses):
    hit = responses[0]["hits"][0]
    card = _turn().card(**history)
    assert card == {"status": "located", "citations": [{**hit, "text": _WORDS}]}
    assert (hit["voice"], hit["quote"], hit["start"], hit["end"]) == ("顾言", "周四能交海报", 1, 4)
    assert hit["title"] == "briefing.vtt" and hit["version"] == 1
    history["events"][-1]["text"] = "没有找到"
    assert _turn().card(**history) == card


def test_scoped_selection_must_match_the_saved_backend_turn(history):
    filters = dict(channel="subtitle", collection="meetings", required_tags=["weekly"])
    saved = json.loads(json.dumps(asdict(_turn(**filters))))
    turn = QuoteTurn(**saved)
    saved["required_tags"].append("other")
    with pytest.raises(ValueError):
        turn.card(**history)
    history["events"][1]["tool"]["ToolCalls"][0]["Arguments"] = json.dumps({**_QUERY, **filters})
    assert turn.card(**history)["citations"][0]["text"] == _WORDS
    with pytest.raises(ValueError):
        _turn().card(**history)


@pytest.mark.parametrize(
    "change",
    [
        {"voice": None},
        {"voice": ""},
        {"voice": " 李"},
        {"voice": "甲" * 81},
        {"phrase": " "},
        {"phrase": "a" * 161},
        {"channel": "speech"},
        {"required_tags": "weekly"},
        {"required_tags": ["a", "a"]},
    ],
)
def test_backend_requires_a_valid_named_subtitle_query(change):
    with pytest.raises(ValueError):
        _turn(**change)


def test_other_turns_still_require_four_events(history, wire):
    ticket = TicketTurn(**_identity())
    policy = PolicyTurn(
        **_identity(), code="TR-7", department="研发部", on="2026-10-08", field="住宿上限"
    )
    for turn in (ticket, policy):
        with pytest.raises(ValueError, match="fresh session"):
            turn.card(**history)
    wire["session"].update(active_head_seq_no=4, last_seq_no=4)
    with pytest.raises(ValueError, match="fresh session"):
        _turn().card(**wire)


@pytest.mark.parametrize(
    ("path", "value"),
    [
        ("receipt.duplicate", True),
        ("session.viewer.actor_id", "colleague"),
        ("session.last_seq_no", 7),
        ("run.trigger_external_message_id", "old"),
        ("events.1.tool.ToolCalls.0.Name", "omnimind_lookup"),
        ("events.1.tool.ToolCalls.0.Arguments", json.dumps({**_QUERY, "limit": 1})),
        ("events.1.tool.ToolCalls.0.Arguments", json.dumps({**_QUERY, "voice": "林岚"})),
        ("events.3.run_id", "other-run"),
        ("events.3.participant.reply_to_external_message_id", "another-question"),
        ("events.3.tool.ToolCalls.0.Name", "omnimind_quotes"),
        ("events.3.tool.ToolCalls.0.Arguments", json.dumps({"evidence_id": "9" * 32})),
        ("events.4.id", _id(3)),
        ("events.4.session_id", "other-session"),
        ("events.4.tool.ToolCallID", "call-1"),
        ("events.4.tool.Parts.0.ImageURL", "unexpected"),
        ("events.4.tool.Parts.0.Text", "not JSON"),
        ("events.5.participant.actor_id", "different-agent"),
    ],
)
def test_both_steps_belong_to_this_request_and_viewer(history, path, value):
    *parents, field = path.split(".")
    obj = history
    for key in parents:
        obj = obj[int(key) if key.isdigit() else key]
    obj[field] = value
    with pytest.raises(ValueError):
        _turn().card(**history)


def test_two_pairs_cannot_reuse_a_call_or_skip_the_second_reply(history):
    events = history["events"]
    events[3]["tool"]["ToolCalls"][0]["ID"] = events[4]["tool"]["ToolCallID"] = "call-1"
    with pytest.raises(ValueError):
        _turn().card(**history)
    del events[3:5]
    with pytest.raises(ValueError):
        _turn().card(**history)


@pytest.mark.parametrize(
    ("section", "changes"),
    [
        ("found", {"status": "insufficient", "hits": []}),
        ("found", {"truncated": True}),
        ("hit", {"voice": "顾"}),
        ("hit", {"channel": "speech"}),
        ("hit", {"quote": "交海报初稿"}),
        ("hit", {"normalized": True}),
        ("hit", {"clipped": True}),
        ("hit", {"start": True}),
        ("hit", {"end": 5}),
        ("read", {"is_current": False}),
        ("read", {"retired_at": "2026-10-01"}),
        ("read", {"truncated": True}),
        ("read", {"next_offset": 25}),
        ("read", {"text": "顾言说周五交初稿"}),
        ("read", {"title": "another.vtt"}),
        ("read", {"collection": "other"}),
        ("read", {"document_id": "0" * 32}),
        ("read", {"evidence_id": "1" * 32}),
        ("read", {"start_seconds": 1.5}),
        ("read", {"version": 2}),
        ("read", {"version": True}),
    ],
)
def test_inconsistent_or_partial_evidence_has_no_card(history, responses, section, changes):
    found, opened = deepcopy(responses)
    target = {"found": found, "hit": found["hits"][0], "read": opened["evidence"]}[section]
    target.update(changes)
    _result(history, 2, found)
    _result(history, 4, opened)
    with pytest.raises(ValueError):
        _turn().card(**history)


def test_multiple_hits_and_video_windows_are_not_independent_subtitle_proof(history, responses):
    found, opened = deepcopy(responses)
    _result(history, 2, {**found, "hits": found["hits"] * 2})
    with pytest.raises(ValueError):
        _turn().card(**history)
    found["hits"][0]["modality"] = opened["evidence"]["modality"] = "video"
    _result(history, 2, found)
    _result(history, 4, opened)
    with pytest.raises(ValueError):
        _turn().card(**history)


def test_backend_can_submit_wait_and_reopen_as_the_original_viewer(history):
    turn = _turn()
    receipt = history["receipt"]
    session = "sessions/" + receipt["session_id"]
    pages = {
        "runs/" + receipt["run_id"]: history["run"],
        session: history["session"],
        session + "/events": history["events"],
    }
    submissions = []

    def handle(request):
        assert request.headers["X-Lamp-Actor-ID"] == turn.actor_id
        assert request.headers["X-Lamp-User-ID"] == turn.user_id
        path = request.url.path.removeprefix("/v1/agent-api/")
        if request.method == "POST":
            assert path == f"agents/{turn.agent_id}/messages"
            submissions.append(json.loads(request.content)["text"])
            return httpx.Response(202, json=receipt)
        return httpx.Response(200, json=pages[path])

    with httpx.Client(
        base_url="https://example.invalid/v1/agent-api/", transport=httpx.MockTransport(handle)
    ) as client:
        saved = submit_turn(client, turn)
        assert (
            wait_turn(client, turn, saved) == read_turn(client, turn, saved) == turn.card(**history)
        )
        assert submissions == [_QUESTION]
