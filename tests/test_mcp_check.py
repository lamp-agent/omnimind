"""Exercise the MCP diagnostic across real stdio and authenticated loopback HTTP."""

import hashlib
import json
import os
from contextlib import closing

import pytest
from test_mcp import live_service as live_service
from typer.testing import CliRunner

from omnimind import cli, mcp_server
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import LookupRequest
from omnimind.types import Principal

_TOKEN = "temporary-mcp-probe-token"
_CODE = "VX-79317"
_TEXT = "Synthetic-Copper-Canary"
_EDITOR = Principal("team", frozenset({"manuals", "private"}), True)


@pytest.fixture(autouse=True)
def isolated_client(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.chdir(tmp_path)
    for name in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
        monkeypatch.setenv(name, str(tmp_path))
    local = tmp_path / "unused-library"
    monkeypatch.setenv("OMNIMIND_HOME", str(local))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_MCP_TENANT", "team")
    monkeypatch.setenv("OMNIMIND_MCP_COLLECTIONS", "manuals")
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", _TOKEN)
    yield
    assert not local.exists()
    assert not (tmp_path / ".omnimind").exists()


def _publish(kb, path, revision):
    path.write_text(f"Code: {_CODE}\nNote: {_TEXT} {revision}", encoding="utf8")
    doc = kb.ingest(_EDITOR, path, "manuals")
    return kb.segments(_EDITOR, doc["id"])[0]["id"]


@pytest.fixture
def shared(tmp_path, monkeypatch, live_service):
    access = tmp_path / "access.json"
    grant = {
        "subject": "probe",
        "tenant": "team",
        "collections": ["manuals"],
        "write": False,
        "sha256": hashlib.sha256(_TOKEN.encode()).hexdigest(),
    }
    access.write_text(json.dumps({"tokens": [grant]}), encoding="utf8")
    home = tmp_path / "server"
    path = tmp_path / "guide.txt"
    with closing(KnowledgeBase(home)) as kb:
        previous = _publish(kb, path, 1)
        current = _publish(kb, path, 2)
        kb.ingest(_EDITOR, path, "private")
    monkeypatch.setenv("OMNIMIND_MCP_URL", live_service(home, access))
    # Only the HTTP service owns the grant file and the index.
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE")
    return access, path, previous, current


def _check(*args, failure=None, hidden=()):
    result = CliRunner().invoke(cli.app, ["mcp-check", *args])
    for marker in (_TOKEN, _TEXT, _CODE, os.getenv("OMNIMIND_MCP_URL"), *hidden):
        if not marker:
            continue
        assert marker.casefold() not in result.output.casefold()
    assert result.exit_code == (2 if failure else 0), result.exception
    report = json.loads(result.stdout)
    assert report["ok"] is (failure is None)
    if failure:
        assert report["stage"] == failure
    else:
        assert report["tools"] == 14
        assert report["collections"] == 1
        assert report["citation"] is ("--code" in args)


def test_mcp_check_requires_url_before_starting_a_local_bridge(monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("The shared-service check must not open a local catalog")

    monkeypatch.setattr(KnowledgeBase, "__init__", unexpected)
    _check(failure="configuration")


def test_mcp_check_reopens_the_selected_current_citation(shared, monkeypatch):
    _, path, previous, current = shared
    invoke = mcp_server._invoke
    calls = []

    def observe(kb, who, args):
        calls.append(args)
        return invoke(kb, who, args)

    # Observe requests at the loopback service, leaving the full client path intact.
    monkeypatch.setattr(mcp_server, "_invoke", observe)
    hidden = (previous, current)
    _check("--expect-evidence", current, failure="configuration", hidden=hidden)
    assert not calls
    _check(hidden=hidden)
    assert len(calls) == 1 and type(calls[0]) is mcp_server._Args
    calls.clear()
    query = ("--code", _CODE, "-c", "manuals", "--expect-evidence")
    _check(*query, current, hidden=hidden)
    _, lookup, opened = calls
    assert lookup == LookupRequest(code=_CODE, collection="manuals", limit=10)
    assert opened == mcp_server._Evidence(evidence_id=current)
    _check(*query, previous, failure="lookup", hidden=hidden)

    # Another editor publishes a revision after lookup. The old ID still
    # resolves, but it can no longer certify that the live manual is current.
    reopened = []

    def revise(kb, who, args):
        result = invoke(kb, who, args)
        if isinstance(args, LookupRequest):
            _publish(kb, path, 3)
        elif isinstance(args, mcp_server._Evidence):
            reopened.append((result[1]["id"], result[1]["is_current"]))
        return result

    monkeypatch.setattr(mcp_server, "_invoke", revise)
    _check("--code", _CODE, failure="evidence", hidden=hidden)
    assert reopened == [(current, False)]


def test_mcp_check_rejects_mismatched_and_revoked_grants(shared, monkeypatch):
    access, _, previous, current = shared
    hidden = (previous, current)
    with monkeypatch.context() as changed:
        changed.setenv("OMNIMIND_MCP_COLLECTIONS", "manuals,private")
        _check(failure="collections", hidden=hidden)
    access.write_text('{"tokens":[]}', encoding="utf8")
    _check("--code", _CODE, failure="collections", hidden=hidden)
