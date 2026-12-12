"""Contract tests for the two signed LampOS tools using an ephemeral test runtime."""

import base64
import contextlib
import hmac
import json
import os
import time
from pathlib import Path

import httpx
import jwt
import pytest
import yaml
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from omnimind.server import create_app
from omnimind.types import Principal

_EXAMPLES = Path(__file__).parents[1] / "integrations" / "lampos"
_TOOLS = yaml.safe_load((_EXAMPLES / "lamp-extension.yaml").read_text(encoding="utf8"))["tools"]
_ISSUER = "spiffe://lamp/svc/runtime"


@pytest.fixture
def bridge(monkeypatch, tmp_path):
    """Build the wire format using a throwaway fixture identity and the shipped examples."""
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    config = json.loads((_EXAMPLES / "bridge.example.json").read_bytes())
    file = tmp_path / "bridge.json"
    file.write_text(json.dumps(config), encoding="utf8")
    key = Ed25519PrivateKey.generate()
    public = key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    jwk = {
        "kid": "local-tests",
        "kty": "OKP",
        "crv": "Ed25519",
        "iss": _ISSUER,
        "x": base64.urlsafe_b64encode(public).decode().rstrip("="),
    }
    (tmp_path / config["jwks_file"]).write_text(json.dumps({"keys": [jwk]}), encoding="utf8")
    secret = os.urandom(32).hex()
    monkeypatch.setenv("OMNIMIND_LAMP_CONFIG", str(file))
    monkeypatch.setenv("OMNIMIND_LAMP_HMAC", secret)

    api_access = tmp_path / "access.json"
    api_access.write_text('{"tokens":[]}', encoding="utf8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(api_access))

    @contextlib.asynccontextmanager
    async def attach(kb):
        async def call(action, arguments, **overrides):
            name = "omnimind_" + action
            spec = next(tool for tool in _TOOLS if tool["name"] == name)
            stamp = int(time.time())
            claims = {
                "iss": _ISSUER,
                "sub": "customer-42",
                "user_id": "customer-42",
                "traffic_class": "LIVE",
                "aud": spec["endpoint_url"],
                "scopes": ["tool:" + name],
                "agent_id": "manual-expert",
                "agent_version": 1,
                "app_id": "support",
                "tenant_id": "app.support",
                "actor_id": "customer-42",
                "actor_type": "HUMAN",
                "session_id": "support-session",
                "iat": stamp,
                "exp": stamp + 45,
                "jti": os.urandom(12).hex(),
                "act": {
                    "session_id": "support-session",
                    "agent_id": "manual-expert",
                    "agent_version": 1,
                    "run_id": "example-run",
                    "lease_epoch": 1,
                },
                **overrides,
            }
            token = jwt.encode(
                claims,
                key,
                algorithm="EdDSA",
                headers={"typ": "lamp-remote-passport+jwt", "kid": jwk["kid"]},
            )
            body = json.dumps(arguments, ensure_ascii=False).encode("utf8")
            headers = {
                "Content-Type": "application/json",
                "X-Lamp-Agent-Passport": token,
                "X-Lamp-Signature-256": "sha256="
                + hmac.digest(secret.encode(), body, "sha256").hex(),
            }
            return await client.post(
                spec["endpoint_url"].removeprefix(config["origin"]), content=body, headers=headers
            )

        transport = httpx.ASGITransport(app=create_app(kb))
        async with httpx.AsyncClient(transport=transport, base_url=config["origin"]) as client:
            assert (await client.get("/api/status")).status_code == 401
            assert (await client.post("/integrations/lampos/search", json={})).status_code == 401
            yield call

    return attach


class _Catalog:
    expected = Principal("helpdesk", frozenset(["published-manuals"]), False, "customer-42")
    record = {
        "id": "clip01",
        "title": "操作说明",
        "text": "演示片段" * 200,
        "meta": {"internal": "omit"},
        "source": "private-file-path",
        "modality": "video",
        "start": 7.5,
        "end": 16.0,
        "version": 3,
        "is_current": True,
        "retired_at": None,
        "collection": "published-manuals",
    }

    def search(self, who, **kwargs):
        assert who == self.expected
        assert kwargs == {
            "query": "操作",
            "evidence_id": None,
            "modalities": ["video"],
            "limit": 1,
            "collection": None,
        }
        return [self.record]

    def evidence(self, who, evidence_id):
        assert who == self.expected
        if evidence_id != self.record["id"]:
            raise KeyError
        return self.record


@pytest.mark.asyncio
async def test_signed_tools_preserve_location_and_restrict_projection(bridge):
    async with bridge(_Catalog()) as call:
        response = await call("search", {"query": "操作", "modalities": ["video"], "limit": 1})
        assert response.status_code == 200, response.text
        (hit,) = response.json()["hits"]
        assert hit["truncated"] and hit["version"] == 3
        assert hit["is_current"] and hit["retired_at"] is None
        assert hit["start_seconds"] == 7.5 and hit["end_seconds"] == 16.0
        evidence = (await call("evidence", {"evidence_id": hit["evidence_id"]})).json()["evidence"]
        assert evidence["text"] == _Catalog.record["text"]
        tail = await call(
            "evidence", {"evidence_id": hit["evidence_id"], "offset": hit["next_offset"]}
        )
        assert hit["text"] + tail.json()["evidence"]["text"] == evidence["text"]
        for record in (hit, evidence):
            assert "source" not in record and "meta" not in record
        assert (await call("evidence", {"evidence_id": "other"})).status_code == 422


@pytest.mark.asyncio
async def test_grant_and_argument_boundaries(bridge):
    async with bridge(_Catalog()) as call:
        assert (await call("search", {"query": "操作"}, actor_id="colleague")).status_code == 403
        assert (await call("search", {"query": "操作", "collection": "payroll"})).status_code == 403
        assert (await call("search", {"query": "操作", "tenant_id": "sales"})).status_code == 422
        assert (
            await call("evidence", {"evidence_id": "clip01"}, actor_type="AGENT")
        ).status_code == 403
        assert (
            await call("evidence", {"evidence_id": "clip01"}, scopes=["tool:omnimind_search"])
        ).status_code == 401
        assert (await call("search", {"query": "操作"}, exp=1)).status_code == 401


@pytest.mark.asyncio
async def test_refresh_grants_in_active_conversation(bridge, tmp_path):
    policy = tmp_path / "bridge.json"
    initial = policy.read_bytes()

    def update(data):
        next_file = tmp_path / "bridge.next"
        next_file.write_bytes(data)
        next_file.replace(policy)

    async with bridge(_Catalog()) as call:
        lookup = {"query": "操作", "modalities": ["video"], "limit": 1}
        read = {"evidence_id": "clip01"}
        assert (await call("search", lookup)).status_code == 200
        assert (await call("evidence", read)).status_code == 200
        removed = {**json.loads(initial), "grants": []}
        update(json.dumps(removed).encode())
        assert (await call("search", lookup)).status_code == 403
        assert (await call("evidence", read)).status_code == 403
        update(initial)
        assert (await call("evidence", read)).status_code == 200
        update(b"{}")
        assert (await call("search", lookup)).status_code == 503
        policy.unlink()
        assert (await call("evidence", read)).status_code == 503
        update(initial)
        assert (await call("search", lookup)).status_code == 200


def test_runtime_example_matches_manifest():
    deploy = yaml.safe_load((_EXAMPLES / "runtime.example.yaml").read_text(encoding="utf8"))
    (grant,) = json.loads((_EXAMPLES / "bridge.example.json").read_bytes())["grants"]
    destinations = {d["url"]: d for d in deploy["remote_tools"]["endpoints"]}
    assert len(_TOOLS) == len(destinations) == 2
    for tool in _TOOLS:
        dest = destinations[tool["endpoint_url"]]
        assert dest["side_effect_class"] == tool["side_effect_class"] == "READ_ONLY"
        assert tool["type"] == "HTTP_WEBHOOK" and dest["untrusted_output"]
        assert dest["secrets"][tool["signing_secret"]] == "OMNIMIND_LAMP_HMAC"
        assert grant["agent_id"] in dest["allowed_agent_ids"]
        assert grant["app_id"] in dest["allowed_app_ids"]


@pytest.mark.asyncio
async def test_search_then_evidence_over_real_index(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "db")
    who = Principal("helpdesk", frozenset(["*"]), True)
    for group in ("published-manuals", "internal"):
        doc = tmp_path / f"{group}.txt"
        doc.write_text(f"Maple onboarding instructions for {group}.", encoding="utf8")
        kb.ingest(who, doc, group)
    hidden_id = kb.search(who, query="Maple", collection="internal")[0]["id"]
    async with bridge(kb) as call:
        response = await call("search", {"query": "Maple"})
        assert response.status_code == 200, response.text
        hits = response.json()["hits"]
        assert hits and {h["collection"] for h in hits} == {"published-manuals"}
        read = await call("evidence", {"evidence_id": hits[0]["evidence_id"]})
        assert "Maple onboarding" in read.json()["evidence"]["text"]
        assert (await call("evidence", {"evidence_id": hidden_id})).status_code == 422
        assert (await call("search", {"evidence_id": hits[0]["evidence_id"]})).status_code == 200
        assert (await call("search", {"evidence_id": hidden_id})).status_code == 422


@pytest.mark.asyncio
async def test_historical_reference_is_labelled(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "db")
    who = Principal("helpdesk", frozenset(["published-manuals"]), True)
    path = tmp_path / "schedule.txt"
    async with bridge(kb) as call:
        path.write_text("Maple opens at 10:00.", encoding="utf8")
        kb.ingest(who, path, "published-manuals")
        original = (await call("search", {"query": "Maple"})).json()["hits"][0]
        assert original["is_current"] and original["retired_at"] is None

        path.write_text("Maple opens at 11:00.", encoding="utf8")
        kb.ingest(who, path, "published-manuals")
        current = (await call("search", {"query": "Maple"})).json()["hits"][0]
        assert current["version"] == 2 and "11:00" in current["text"]
        assert current["is_current"] and current["retired_at"] is None
        response = await call("evidence", {"evidence_id": original["evidence_id"]})
        historical = response.json()["evidence"]
        assert historical["version"] == 1 and "10:00" in historical["text"]
        assert historical["is_current"] is False and historical["retired_at"]
