"""Temporary OmniMind service for the Agent API acceptance test."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
from pathlib import Path

import uvicorn

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import policy_cases
    import support
    import transfer
else:
    from . import policy_cases, support, transfer


def application(home: Path, port: int):
    # The parent writes one JSON line to a dedicated pipe. Never copy its
    # model credential or consult a machine's existing OmniMind configuration.
    material = json.loads(sys.stdin.buffer.readline())
    config = {
        "origin": f"http://127.0.0.1:{port}",
        "jwks_file": "test.jwks.json",
        "grants": [
            {
                "tenant_id": "app.support",
                "app_id": "support",
                "agent_id": "manual-expert",
                "user_id": "account",
                "actor_id": actor,
                "actor_type": "HUMAN",
                "kb_tenant": tenant,
                "collections": [support.COLLECTION],
            }
            for actor, tenant in support.ACTORS.items()
            if actor == "customer-42" or material.get("support")
        ],
    }
    direct = material.get("direct", False)
    if direct:
        for grant in config["grants"]:
            grant["tools"] = [support.TICKET, support.POLICY]
    (home / "test.jwks.json").write_text(json.dumps(material["jwks"]), encoding="utf8")
    (home / "bridge.json").write_text(json.dumps(config), encoding="utf8")
    (home / "access.json").write_text('{"tokens":[]}', encoding="utf8")
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            del os.environ[key]
    os.environ.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_HOME=str(home / "library"),
        OMNIMIND_LAMP_CONFIG=str(home / "bridge.json"),
        OMNIMIND_ACCESS_FILE=str(home / "access.json"),
        OMNIMIND_LAMP_HMAC=material["mac"],
    )

    from omnimind.core import KnowledgeBase
    from omnimind.server import create_app
    from omnimind.types import Principal

    library = KnowledgeBase(home / "library")
    if material.get("policy"):
        if not direct or not material.get("support") or material.get("transfer"):
            raise ValueError("Policy requires a dedicated direct check")
        return create_app(library), policy_cases.seed(library, home), direct
    if material.get("transfer"):
        if not direct or not material.get("support"):
            raise ValueError("Transfer requires the direct ticket suite")
        return create_app(library), transfer.seed(library, home, support), direct
    if material.get("support"):
        return create_app(library), support.seed(library, home), direct
    owner = Principal("helpdesk", frozenset({"*"}), True)
    for group, sku in (("internal", "SKU-990"), ("published-manuals", "SKU-209")):
        path = home / (group + ".txt")
        path.write_text("Maple product version " + sku, encoding="utf8")
        library.ingest(owner, path, group, title=path.name)
    return create_app(library), [], False


async def verify(tickets, direct):
    """Keep the complete test transcripts and synthetic IDs inside the fixture."""
    if tickets:
        prompt = tickets[0].direct_prompt if direct else support.PROMPT
        print(
            json.dumps({"prompt": prompt, "tickets": [t.inputs() for t in tickets]}),
            flush=True,
        )
        for ticket in tickets:
            line = await asyncio.to_thread(sys.stdin.buffer.readline, 1 << 20)
            if not line:
                return
            if not line.endswith(b"\n"):
                raise ValueError("Oversized transcript")
            try:
                transcript = json.loads(line)
                result = ticket.score(transcript, direct=direct)
                if direct:
                    result["card"] = result["workflow"] and ticket.check_card(transcript)
            except support.ScopeMarker:
                result = {"error": "scope_marker"}
            except (AttributeError, KeyError, TypeError, ValueError):
                result = {"error": "invalid_transcript"}
            print(json.dumps(result), flush=True)
            if "error" in result:
                return
    await asyncio.to_thread(sys.stdin.buffer.readline)


async def main() -> None:
    with tempfile.TemporaryDirectory(prefix="omnimind-agent-") as folder, socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        app, tickets, direct = application(Path(folder), port)
        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            proxy_headers=False,
            access_log=False,
            log_level="error",
        )
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not task.done() and not server.started:
            await asyncio.sleep(0.01)
        if task.done():
            await task
            raise RuntimeError("Fixture exited before startup")
        print(port, flush=True)
        # Closing the pipe stops the fixture even if the test process exits unexpectedly.
        try:
            await verify(tickets, direct)
        finally:
            server.should_exit = True
            await task


if __name__ == "__main__":
    asyncio.run(main())
