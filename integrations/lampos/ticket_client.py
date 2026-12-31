"""Business backend example. Use a trusted HTTPX client rooted at /v1/agent-api/.

Submit once, persist the returned receipt privately, and read with the same
viewer after your normal LampOS completion notification. Never expose the key
to a browser or pass an end user's copy of a receipt to these helpers.
"""

from urllib.parse import quote

from httpx import Client

from omnimind.lampos_receipts import PolicyTurn, TicketTurn

Turn = TicketTurn | PolicyTurn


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
    path = f"sessions/{_segment(receipt.get('session_id'))}"
    return turn.card(
        receipt=receipt, run=run, events=get(path + "/events?limit=100"), session=get(path)
    )


# Keep the original names available for applications using the ticket example.
submit_ticket = submit_turn
read_ticket = read_turn
