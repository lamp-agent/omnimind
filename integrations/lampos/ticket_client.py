"""Business backend example. Use a trusted HTTPX client rooted at /v1/agent-api/.

Submit once, persist the returned receipt privately, and read with the same
viewer after a completion notification or poll with wait_turn. Never expose
the key to a browser or pass an end user's copy of a receipt to these helpers.
"""

from math import isfinite
from time import monotonic, sleep
from urllib.parse import quote

from httpx import Client, Timeout, TimeoutException

from omnimind.lampos_receipts import PolicyTurn, QuoteTurn, TicketTurn

Turn = TicketTurn | PolicyTurn | QuoteTurn
_PENDING = {"QUEUED", "RUNNING", "WAITING_REMOTE_JOB", "WAITING_SUBAGENTS", "WAITING_TIMER"}
_STOPPED = {
    "WAITING_APPROVAL",
    "COMPLETED_SUPPRESSED",
    "FAILED",
    "CANCELED",
    "QUARANTINED_POISON_PILL",
}


class TurnStopped(RuntimeError):
    """Automatic polling stopped. Inspect status for approval or a terminal outcome."""

    def __init__(self, status: str):
        self.status = status
        super().__init__(f"LampOS run stopped polling at {status}")


def _segment(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or value in (".", ".."):
        raise ValueError("Missing LampOS identifier")
    return quote(value, safe="")


def _viewer(turn: Turn):
    return {"X-Lamp-User-ID": turn.user_id, "X-Lamp-Actor-ID": turn.actor_id}


def submit_turn(client: Client, turn: Turn) -> dict:
    """Call exactly one configured Agent. Do not retry an uncertain submission here."""
    response = client.post(
        f"agents/{_segment(turn.agent_id)}/messages",
        headers=_viewer(turn),
        follow_redirects=False,
        json={
            "external_session_key": turn.external_session_key,
            "external_message_id": turn.external_message_id,
            "upsert_session": True,
            "topology": "GROUP",
            "text": turn.question,
        },
    ).raise_for_status()
    receipt = response.json()
    if (
        response.status_code != 202
        or not isinstance(receipt, dict)
        or receipt.get("duplicate") is not False
    ):
        raise ValueError("Expected a new Agent API receipt")
    return receipt


def read_turn(client: Client, turn: Turn, receipt: dict) -> dict:
    """Fetch the completed turn. Fail closed on missing or inconsistent responses."""

    def get(path):
        return (
            client.get(path, headers=_viewer(turn), follow_redirects=False)
            .raise_for_status()
            .json()
        )

    run = get(f"runs/{_segment(receipt.get('run_id'))}")
    if not isinstance(run, dict) or run.get("status") != "COMPLETED":
        raise ValueError("The request has no completed run")
    return _completed_card(turn, receipt, run, get)


def _completed_card(turn, receipt, run, get):
    path = f"sessions/{_segment(receipt.get('session_id'))}"
    return turn.card(
        receipt=receipt, run=run, events=get(path + "/events?limit=100"), session=get(path)
    )


def wait_turn(
    client: Client, turn: Turn, receipt: dict, *, timeout: float = 30.0, interval: float = 1.0
) -> dict:
    """Poll one saved run as the original viewer and return its verified card.

    Both durations are positive seconds. TurnStopped.status identifies a run
    requiring approval or ending without a usable reply. TimeoutError covers
    the overall deadline and HTTP timeouts. Neither cancels or resubmits the run.
    HTTPX limits individual network phases, so a late response is discarded.
    """
    for seconds in (timeout, interval):
        if type(seconds) not in (int, float) or not isfinite(seconds) or seconds <= 0:
            raise ValueError("Expected positive finite timeout and interval in seconds")
    if not isinstance(receipt, dict):
        raise ValueError("Expected a saved LampOS receipt")
    receipt = receipt.copy()
    path = f"runs/{_segment(receipt.get('run_id'))}"
    deadline = monotonic() + timeout

    def remaining():
        budget = deadline - monotonic()
        if budget <= 0:
            raise TimeoutError("LampOS turn deadline exceeded")
        return budget

    def get(resource):
        budget = remaining()
        limits = {
            phase: budget if limit is None else min(limit, budget)
            for phase, limit in client.timeout.as_dict().items()
        }
        try:
            response = client.get(
                resource, headers=_viewer(turn), follow_redirects=False, timeout=Timeout(**limits)
            )
        except TimeoutException as exc:
            raise TimeoutError("LampOS GET timed out") from exc
        remaining()
        return response.raise_for_status().json()

    while True:
        run = get(path)
        if not isinstance(run, dict) or run.get("id") != receipt["run_id"]:
            raise ValueError("Unexpected LampOS run ID")
        if "session_id" in run and run["session_id"] != receipt.get("session_id"):
            raise ValueError("Unexpected LampOS session ID")
        status = run.get("status")
        if status == "COMPLETED":
            card = _completed_card(turn, receipt, run, get)
            remaining()
            return card
        if isinstance(status, str) and status in _STOPPED:
            raise TurnStopped(status)
        if not isinstance(status, str) or status not in _PENDING:
            raise ValueError("Unknown LampOS run status")
        sleep(min(interval, remaining()))


# Keep the original names available for applications using the ticket example.
submit_ticket = submit_turn
read_ticket = read_turn
