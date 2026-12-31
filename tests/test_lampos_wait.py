"""Wait on a saved Agent API receipt without sending another user message."""

import httpx
import pytest
from test_lampos_receipts import _turn
from test_lampos_receipts import wire as wire

from integrations.lampos import ticket_client
from integrations.lampos.ticket_client import TurnStopped, wait_turn


@pytest.fixture
def clock(monkeypatch):
    now = 10.0

    def advance(seconds):
        nonlocal now
        now += seconds

    monkeypatch.setattr(ticket_client, "monotonic", lambda: now)
    monkeypatch.setattr(ticket_client, "sleep", advance)
    return advance


def _client(handler, timeout=None):
    return httpx.Client(
        base_url="https://example.invalid/v1/agent-api/",
        transport=httpx.MockTransport(handler),
        follow_redirects=True,
        timeout=timeout,
    )


def test_wait_polls_only_saved_run_then_verifies_same_viewer(wire, clock):
    turn, receipt = _turn(), wire["receipt"]
    pending = ["QUEUED", "RUNNING", "WAITING_REMOTE_JOB", "WAITING_SUBAGENTS", "WAITING_TIMER"]
    run = f"runs/{receipt['run_id']}"
    session = f"sessions/{receipt['session_id']}"
    replies = [(run, dict(wire["run"], status=status)) for status in pending]
    replies.extend(
        [
            (run, wire["run"]),
            (session + "/events?limit=100", wire["events"]),
            (session, wire["session"]),
        ]
    )
    requests = []

    def handle(request):
        path, data = replies.pop(0)
        assert request.method == "GET"
        assert request.url.raw_path == f"/v1/agent-api/{path}".encode()
        assert request.headers["X-Lamp-Actor-ID"] == turn.actor_id
        assert request.headers["X-Lamp-User-ID"] == turn.user_id
        requests.append(request.extensions["timeout"])
        clock(0.25)
        return httpx.Response(200, json=data)

    with _client(handle, httpx.Timeout(None, connect=0.5)) as client:
        assert wait_turn(client, turn, receipt, timeout=8, interval=1) == turn.card(**wire)
    assert not replies
    assert [r["read"] for r in requests] == [8, 6.75, 5.5, 4.25, 3, 1.75, 1.5, 1.25]
    assert all(r["connect"] == 0.5 for r in requests)


@pytest.mark.parametrize(
    "status",
    ["WAITING_APPROVAL", "COMPLETED_SUPPRESSED", "FAILED", "CANCELED", "QUARANTINED_POISON_PILL"],
)
def test_wait_stops_before_events_or_another_poll(wire, status):
    calls = []

    def handle(request):
        calls.append(request.method)
        assert calls == ["GET"]
        return httpx.Response(200, json=dict(wire["run"], status=status))

    with _client(handle) as client, pytest.raises(TurnStopped) as stopped:
        wait_turn(client, _turn(), wire["receipt"])
    assert stopped.value.status == status


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "UNKNOWN"},
        {"status": []},
        {"status": "RUNNING", "id": "another-run"},
        {"status": "WAITING_TIMER", "session_id": "another-session"},
        {"id": "another-run"},
    ],
)
def test_wait_rejects_unknown_or_unrelated_run_immediately(wire, changes):
    def handle(request):
        assert "/runs/" in request.url.path
        return httpx.Response(200, json={**wire["run"], **changes})

    with _client(handle) as client, pytest.raises(ValueError):
        wait_turn(client, _turn(), wire["receipt"])


def test_wait_checks_committed_events_before_display(wire):
    wire["events"][0]["text"] = "another question"
    replies = iter([wire["run"], wire["events"], wire["session"]])
    with _client(lambda r: httpx.Response(200, json=next(replies))) as client:
        with pytest.raises(ValueError, match="question"):
            wait_turn(client, _turn(), wire["receipt"])


def test_wait_caps_sleep_and_never_starts_a_late_poll(wire, clock):
    def handle(request):
        assert request.extensions["timeout"]["read"] == 1
        clock(0.75)
        return httpx.Response(200, json=dict(wire["run"], status="RUNNING"))

    start = ticket_client.monotonic()
    with _client(handle) as client, pytest.raises(TimeoutError):
        wait_turn(client, _turn(), wire["receipt"], timeout=1, interval=5)
    assert ticket_client.monotonic() - start == 1


@pytest.mark.parametrize("late", [1, 2, 3])
def test_wait_discards_late_run_events_or_session(wire, clock, late):
    replies = [wire["run"], wire["events"], wire["session"]][:late]

    def handle(request):
        data = replies.pop(0)
        if not replies:
            clock(1)
        return httpx.Response(200, json=data)

    with _client(handle) as client, pytest.raises(TimeoutError):
        wait_turn(client, _turn(), wire["receipt"], timeout=1)
    assert not replies


def test_wait_does_not_retry_http_timeout(wire):
    def handle(request):
        raise httpx.ReadTimeout("read timed out", request=request)

    with _client(handle) as client, pytest.raises(TimeoutError):
        wait_turn(client, _turn(), wire["receipt"])


def test_wait_disables_client_redirects(wire):
    def handle(request):
        assert request.url.host == "example.invalid"
        return httpx.Response(307, headers={"location": "https://elsewhere.invalid/"})

    with _client(handle) as client, pytest.raises(httpx.HTTPStatusError):
        wait_turn(client, _turn(), wire["receipt"])


@pytest.mark.parametrize("key", ["timeout", "interval"])
@pytest.mark.parametrize("value", [0, -1, True, None, float("nan"), float("inf")])
def test_wait_rejects_invalid_duration_before_io(wire, key, value):
    with _client(lambda r: pytest.fail("unexpected request")) as client, pytest.raises(ValueError):
        wait_turn(client, _turn(), wire["receipt"], **{key: value})
