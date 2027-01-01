"""Contract tests for the signed LampOS tools using an ephemeral test runtime."""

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
        "document_id": "4597236991274808b1d56b04f533715c",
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

    def sequence(self, who, **kwargs):
        assert who == self.expected
        assert kwargs == {
            "first": "red",
            "then": "blue",
            "collection": None,
            "limit": 3,
            "max_gap": 60,
        }
        second = {**self.record, "id": "clip02", "start": 17.5, "end": 22.0}
        return [{"first": self.record, "then": second, "gap": 1.5, "score": 0.82}]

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
            assert record["document_id"] == _Catalog.record["document_id"]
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
        assert (await call("evidence", {**read, "related_limit": 1})).status_code == 403
        assert (await call("moments", {"query": "red"})).status_code == 403
        assert (await call("lookup", {"code": "SKU-209"})).status_code == 403
        check = {"evidence_ids": ["clip01"], "field": "SKU"}
        assert (await call("review", check)).status_code == 403
        assert (await call("sequence", {"first": "red", "then": "blue"})).status_code == 403
        update(initial)
        assert (await call("evidence", read)).status_code == 200
        update(b"{}")
        assert (await call("search", lookup)).status_code == 503
        policy.unlink()
        assert (await call("evidence", read)).status_code == 503
        update(initial)
        assert (await call("search", lookup)).status_code == 200


def _replace_grant(path, **changes):
    config = json.loads(path.read_bytes())
    config["grants"][0].update(changes)
    pending = path.with_suffix(".next")
    pending.write_text(json.dumps(config), encoding="utf8")
    pending.replace(path)


@pytest.mark.asyncio
async def test_tool_grants_apply_to_each_authenticated_call(bridge, tmp_path):
    path = tmp_path / "bridge.json"
    search = {"query": "操作", "modalities": ["video"], "limit": 1}
    read = {"evidence_id": "clip01"}
    async with bridge(_Catalog()) as call:
        _replace_grant(path, tools=["omnimind_evidence"])
        assert (await call("evidence", read)).status_code == 200
        for tool in _TOOLS:
            action = tool["name"].removeprefix("omnimind_")
            if action != "evidence":
                assert (await call(action, {})).status_code == 403
        _replace_grant(path, tools=["omnimind_search"])
        assert (await call("search", search)).status_code == 200
        assert (await call("evidence", read)).status_code == 403
        _replace_grant(path, tools=[])
        assert (await call("search", search)).status_code == 403
        for bad in (["*"], ["lookup"], None, ["omnimind_search", "omnimind_search"]):
            _replace_grant(path, tools=bad)
            assert (await call("search", search)).status_code == 503
        _replace_grant(path, tools=["omnimind_search"], media_review=True)
        assert (await call("search", search)).status_code == 503
        _replace_grant(path, media_review=False)
        assert (await call("search", search)).status_code == 200


def test_runtime_example_matches_manifest():
    manifest = yaml.safe_load((_EXAMPLES / "lamp-extension.yaml").read_text(encoding="utf8"))
    assert manifest["version"] == "1.13.0"
    deploy = yaml.safe_load((_EXAMPLES / "runtime.example.yaml").read_text(encoding="utf8"))
    (grant,) = json.loads((_EXAMPLES / "bridge.example.json").read_bytes())["grants"]
    destinations = {d["url"]: d for d in deploy["remote_tools"]["endpoints"]}
    assert "tools" not in grant
    assert len(_TOOLS) == len(destinations) == len(deploy["remote_tools"]["endpoints"]) == 9
    assert len({t["name"] for t in _TOOLS}) == 9
    for tool in _TOOLS:
        action = tool["name"].removeprefix("omnimind_")
        assert tool["endpoint_url"].endswith(f"/integrations/lampos/{action}")
        dest = destinations[tool["endpoint_url"]]
        assert dest["side_effect_class"] == tool["side_effect_class"] == "READ_ONLY"
        assert (
            tool["type"] == "HTTP_WEBHOOK" and dest["untrusted_output"] and tool["untrusted_output"]
        )
        assert dest["secrets"][tool["signing_secret"]] == "OMNIMIND_LAMP_HMAC"
        assert grant["agent_id"] in dest["allowed_agent_ids"]
        assert grant["app_id"] in dest["allowed_app_ids"]


_TICKET = {"question": "Maple v2 报 E17，怎么处理？"}
_POLICY = {"code": "TR-7", "department": "研发部", "on": "2026-04-01", "field": "住宿上限"}
_QUOTE = {"phrase": "请开启风扇", "match": "han", "voice": "A Li"}
_NEW_TOOLS = ["omnimind_ticket", "omnimind_policy"]
_MANUAL = "故障码: E17\n处理办法: 复位"
_TAGS = ("model:Maple", "v2")
_RULE = (
    "制度编号: TR-7\n适用部门: 研发部\n生效日期: 2026-04-01\n有效期至: 长期有效\n住宿上限: 420 元"
)


def test_optional_tools_publish_bounded_native_schemas():
    schemas = {t["name"]: t["parameters_schema"] for t in _TOOLS}
    review = schemas["omnimind_review"]["properties"]
    ticket = schemas["omnimind_ticket"]
    policy = schemas["omnimind_policy"]
    assert ticket["required"] == ["question"]
    # Quote "on" in both places in YAML so older parsers keep the literal field name.
    assert policy["required"] == ["code", "department", "on", "field"]
    assert policy["properties"]["on"]["pattern"] == "^[0-9]{4}-[0-9]{2}-[0-9]{2}$"
    assert policy["properties"]["department"]["maxLength"] == 80
    for spec in (ticket, policy):
        assert spec["additionalProperties"] is False
        for name in ("code", "field", "required_tags", "collection"):
            assert spec["properties"][name] == review[name]
    for name in ("question", "expected"):
        assert ticket["properties"][name] == review[name]
    quotes = schemas["omnimind_quotes"]
    assert quotes["required"] == ["phrase"] and quotes["additionalProperties"] is False
    props = quotes["properties"]
    for name in ("collection", "required_tags", "evidence_ids"):
        assert props[name] == review[name]
    assert props["phrase"] == {**review["expected"], "minLength": 2}
    assert props["voice"] == {**review["expected"], "maxLength": 80}
    assert props["channel"]["enum"] == ["any", "speech", "subtitle"]
    assert props["channel"]["default"] == "any"
    assert props["match"]["enum"] == ["literal", "words", "han"]
    assert props["match"]["default"] == "literal"
    assert props["limit"] == {"type": "integer", "minimum": 1, "maximum": 5, "default": 5}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "args", "other"),
    [
        ("ticket", _TICKET, "omnimind_policy"),
        ("policy", _POLICY, "omnimind_ticket"),
        ("quotes", _QUOTE, "omnimind_moments"),
    ],
)
async def test_optional_tools_require_signed_explicit_grants(
    bridge, tmp_path, monkeypatch, action, args, other
):
    path = tmp_path / "bridge.json"
    other_tools = [t["name"] for t in _TOOLS if t["name"] != "omnimind_" + action]
    async with bridge(_Catalog()) as call:
        # The shipped grant does not declare tools. No legacy grant inherits these routes.
        assert (await call(action, args)).status_code == 403
        _replace_grant(path, media_review=True)
        assert (await call(action, args)).status_code == 403
        for tools in ([], [other], ["omnimind_lookup", "omnimind_review"], other_tools):
            _replace_grant(path, tools=tools, media_review=False)
            assert (await call(action, args)).status_code == 403
        _replace_grant(path, tools=["omnimind_" + action])
        assert (await call(action, args, scopes=["tool:" + other])).status_code == 401
        assert (await call(action, args, actor_id="someone-else")).status_code == 403
        assert (await call(action, {**args, "collection": "internal"})).status_code == 403
        assert (await call(action, {**args, "collection": "*"})).status_code == 403
        assert (await call(action, {**args, "question": "a" * 16384})).status_code == 413
        for extra in [
            {"tenant_id": "another"},
            {"actor_id": "customer-42"},
            {"limit": 20},
            {"bind_code": False},
            {"collection": None},
            {"required_tags": None},
            {"required_tags": ["a", "a"]},
            {"required_tags": [str(n) for n in range(9)]},
            {"code": "TR-*"},
            {"field": "name: value"},
        ]:
            assert (await call(action, {**args, **extra})).status_code == 422
        if action == "ticket":
            invalid = [{"question": " "}, {"question": "x" * 1025}, {"expected": "x" * 161}]
        elif action == "policy":
            invalid = [{"on": "2026-02-29"}, {"department": " "}, {"field": "生效日期"}]
        else:
            invalid = [
                {"phrase": "词", "match": "literal"},
                {"phrase": "词" * 161},
                {"phrase": "开始了"},
                {"phrase": "开始 会议"},
                {"voice": " A Li"},
                {"voice": "A" * 81},
                {"voice": ""},
                {"channel": "speech"},
                {"channel": "video"},
                {"match": "similar"},
                {"evidence_ids": []},
                {"evidence_ids": ["one", "one"]},
                {"evidence_ids": [str(n) for n in range(7)]},
                {"evidence_ids": ["not one id"]},
                {"evidence_ids": ["X" * 129]},
                *({"limit": n} for n in (0, 6, True, "1")),
                *({k: None} for k in ("voice", "match", "channel", "evidence_ids", "limit")),
            ]
        for extra in invalid:
            assert (await call(action, {**args, **extra})).status_code == 422
        _replace_grant(path, tools=[tool["name"] for tool in _TOOLS])
        assert (await call(action, {})).status_code == 422
        assert (await call("evidence", {"evidence_id": "clip01"})).status_code == 200

    # Even local mode with every tool explicitly granted requires a signed call.
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE")
    transport = httpx.ASGITransport(app=create_app(_Catalog()))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert (await client.get("/api/usage")).status_code == 200
        response = await client.post(f"/integrations/lampos/{action}", json=args)
        assert response.status_code == 401


@pytest.fixture
def records(bridge, tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    _replace_grant(tmp_path / "bridge.json", tools=_NEW_TOOLS)
    with contextlib.closing(KnowledgeBase(tmp_path / "library")) as kb:

        def publish(
            name, text, tags=(), *, tenant="helpdesk", collection="published-manuals", suffix=".txt"
        ):
            who = Principal(tenant, frozenset({"*"}), True)
            path = tmp_path / f"{name}{suffix}"
            path.write_text(text, encoding="utf8")
            doc = kb.ingest(who, path, collection, source=f"private/{name}", tags=list(tags))
            return kb.segments(who, doc["id"])[0]

        yield kb, publish


@pytest.mark.asyncio
async def test_signed_quotes_keep_the_named_turn_and_recheck_the_revision(
    bridge, records, tmp_path
):
    kb, publish = records
    path = tmp_path / "bridge.json"
    _replace_grant(path, tools=["omnimind_quotes"])
    text = "WEBVTT\n\n00:01.250 --> 00:03.500\n<v A Li>請開啟風扇</v><v Bo>請開啟風扇</v>"
    cue = publish("meeting", text, ["weekly"], suffix=".vtt")
    hidden = publish("staff", text, ["weekly"], collection="internal", suffix=".vtt")
    filters = {**_QUOTE, "collection": "published-manuals", "required_tags": ["weekly"]}
    empty = {"status": "insufficient", "hits": [], "truncated": False}
    async with bridge(kb) as call:
        response = await call("quotes", _QUOTE)
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["status"] == "located" and result["truncated"] is False
        [item] = result["hits"]
        assert item["evidence_id"] == cue["id"] and item["version"] == 1
        assert item["channel"] == "subtitle" and item["precision"] == "cue"
        assert (item["start"], item["end"], item["clipped"]) == (1.25, 3.5, False)
        assert (item["quote"], item["voice"], item["normalized"]) == ("請開啟風扇", "A Li", True)
        assert "private/" not in response.text and not {"text", "source", "meta"} & item.keys()
        selected = {**filters, "channel": "subtitle", "evidence_ids": [cue["id"]], "limit": 1}
        assert (await call("quotes", selected)).json() == result
        for change in ({"voice": "Li"}, {"voice": "a li"}, {"required_tags": ["other"]}):
            assert (await call("quotes", {**filters, **change})).json() == empty
        mixed = {**_QUOTE, "evidence_ids": [cue["id"], hidden["id"]]}
        assert (await call("quotes", mixed)).status_code == 422

        # Reading the original passage is a separate grant, even with a valid citation.
        read = {"evidence_id": item["evidence_id"]}
        assert (await call("evidence", read)).status_code == 403
        _replace_grant(path, tools=["omnimind_quotes", "omnimind_evidence"])
        opened = (await call("evidence", read)).json()["evidence"]
        assert opened["text"] == item["quote"] and opened["version"] == item["version"]
        assert (opened["start_seconds"], opened["end_seconds"]) == (item["start"], item["end"])
        publish("meeting", text.replace("開啟", "關閉"), ["weekly"], suffix=".vtt")
        assert (await call("quotes", filters)).json() == empty
        assert (await call("quotes", selected)).status_code == 422
        assert (await call("evidence", read)).json()["evidence"]["is_current"] is False
        _replace_grant(path, tools=["omnimind_evidence"])
        assert (await call("quotes", _QUOTE)).status_code == 403


@pytest.mark.asyncio
async def test_signed_quotes_default_to_five_and_preserve_unsigned_text(bridge, records, tmp_path):
    kb, publish = records
    _replace_grant(tmp_path / "bridge.json", tools=["omnimind_quotes"])
    text = "WEBVTT\n\n" + "\n\n".join(
        f"00:0{i}.000 --> 00:0{i + 1}.000\nturn, left now" for i in range(6)
    )
    publish("tour", text, suffix=".vtt")
    async with bridge(kb) as call:
        result = (await call("quotes", {"phrase": "turn, left"})).json()
        assert result["truncated"] and len(result["hits"]) == 5
        for item in result["hits"]:
            assert (
                item["quote"] == "turn, left" and "voice" not in item and "normalized" not in item
            )
        narrow = {"phrase": "turn left", "match": "words", "limit": 1}
        [hit] = (await call("quotes", narrow)).json()["hits"]
        assert hit["normalized"] is True and hit["quote"] == "turn, left"
        assert not (await call("quotes", {**narrow, "voice": "Guide"})).json()["hits"]


@pytest.mark.asyncio
async def test_ticket_binds_model_version_and_field_in_one_call(bridge, records, tmp_path):
    kb, publish = records
    hit = publish("manual", _MANUAL + "\n故障码: E18\n处理办法: 重启", _TAGS)
    publish("other-model", _MANUAL.replace("复位", "更换"), ("model:Willow", "v2"))
    publish("old", _MANUAL.replace("复位", "升级"), ("model:Maple", "v1"))
    publish("hidden", _MANUAL.replace("复位", "内部"), _TAGS, collection="internal")
    publish("other-tenant", _MANUAL.replace("复位", "其他"), _TAGS, tenant="other")
    async with bridge(kb) as call:
        # Neither lookup nor review is granted. The resolver performs both steps internally.
        assert (await call("lookup", {"code": "E17"})).status_code == 403
        response = await call("ticket", _TICKET)
        assert response.status_code == 200 and "private/" not in response.text
        result = response.json()
        assert result["status"] == "consistent" and result["answer"] == "复位"
        assert set(result["required_tags"]) == set(_TAGS)
        (row,) = result["citations"]
        assert row["evidence_id"] == hit["id"] and row["code"] == "E17"
        assert (
            hit["text"][row["quote_start"] : row["quote_end"]] == row["quote"] == "处理办法: 复位"
        )
        check = dict(question="如何处理？", code="E17", required_tags=list(_TAGS), field="处理办法")
        verified = await call("ticket", {**check, "expected": "更换"})
        assert verified.json()["status"] == "mismatch" and verified.json()["answer"] == "复位"
        publish("manual", "故障码: E17\n现象: 闪烁\n故障码: E18\n处理办法: 重启", _TAGS)
        absent = (await call("ticket", _TICKET)).json()
        assert absent["status"] == "insufficient" and not absent["answer"]
        assert not absent["citations"] and hit["id"] not in absent["missing_ids"]
        _replace_grant(tmp_path / "bridge.json", tools=["omnimind_policy"])
        assert (await call("ticket", _TICKET)).status_code == 403


@pytest.mark.asyncio
async def test_policy_matches_effective_date_and_department_in_one_call(bridge, records):
    kb, publish = records
    before = (
        _RULE.replace("2026-04-01", "2025-01-01")
        .replace("有效期至: 长期有效", "失效日期: 2026-04-01")
        .replace("420 元", "360 元")
    )
    hit = publish("current", before + "\n\n" + _RULE)
    publish("finance", _RULE.replace("研发部", "财务部").replace("420 元", "300 元"))
    publish("other-tenant", _RULE.replace("420 元", "999 元"), tenant="other")
    async with bridge(kb) as call:
        for day, answer in (("2026-03-31", "360 元"), ("2026-04-01", "420 元")):
            response = await call("policy", {**_POLICY, "on": day})
            assert response.status_code == 200 and "private/" not in response.text
            result = response.json()
            assert result["status"] == "consistent" and result["answer"] == answer
            (row,) = result["citations"]
            assert row["evidence_id"] == hit["id"]
            assert row["scope"]["department"]["value"] == "研发部"
            for quote in (row, *row["scope"].values()):
                assert hit["text"][quote["quote_start"] : quote["quote_end"]] == quote["quote"]
        other = (await call("policy", {**_POLICY, "department": "销售部"})).json()
        assert other["reason"] == "not_applicable" and not other["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("action", "args", "text", "tags", "values"),
    [
        ("ticket", _TICKET, _MANUAL, _TAGS, ("复位", "重启")),
        ("policy", _POLICY, _RULE, (), ("420 元", "360 元")),
    ],
)
async def test_business_conflicts_and_overflow_never_choose_a_winner(
    bridge, records, action, args, text, tags, values
):
    kb, publish = records
    publish("first", text, (*tags, "published"))
    publish("other", text.replace(*values), tags)
    async with bridge(kb) as call:
        result = (await call(action, args)).json()
        assert result["status"] == "conflict" and not result["answer"]
        assert {q["value"] for q in result["citations"]} == set(values)
        for index in range(5):
            publish(f"extra-{index}", text, tags)
        broad = (await call(action, args)).json()
        assert broad["status"] == "insufficient" and broad["reason"] == "truncated"
        assert not broad["answer"] and not broad["citations"]
        narrow = await call(action, {**args, "required_tags": [*tags, "published"]})
        assert narrow.json()["answer"] == values[0]


@pytest.mark.asyncio
async def test_same_app_keeps_actor_grants_quotas_and_audit_separate(
    bridge, records, tmp_path, monkeypatch, capsys
):
    kb, publish = records
    monkeypatch.setenv("OMNIMIND_AUDIT", "1")
    monkeypatch.setenv("OMNIMIND_REQUESTS_PER_MINUTE", "2")
    path = tmp_path / "bridge.json"
    cfg = json.loads(path.read_bytes())
    # Keep the same signed app, agent and user account. Only the actual actor changes.
    cfg["grants"].append({**cfg["grants"][0], "actor_id": "colleague", "collections": ["staff"]})
    path.write_text(json.dumps(cfg), encoding="utf8")
    visible = publish("customer", _MANUAL, _TAGS)
    publish("customer-policy", _RULE)
    internal = publish("staff", _MANUAL.replace("复位", "重启"), _TAGS, collection="staff")
    publish("staff-policy", _RULE.replace("420 元", "300 元"), collection="staff")
    async with bridge(kb) as call:
        customer = await call("ticket", _TICKET)
        rule = await call("policy", _POLICY)
        limited = await call("policy", _POLICY)
        assert limited.status_code == 429 and "Retry-After" in limited.headers
        employee = await call("ticket", _TICKET, actor_id="colleague")
        other = await call("policy", _POLICY, actor_id="colleague")
        assert customer.json()["answer"] == "复位" and employee.json()["answer"] == "重启"
        assert rule.json()["answer"] == "420 元" and other.json()["answer"] == "300 元"
        assert internal["id"] not in customer.text and visible["id"] not in employee.text
    audit = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith('{"event":"omnimind.request"')
    ]
    events = {event["request_id"]: event for event in audit}
    scopes = []
    for response, operation in (
        (customer, "lamp.ticket"),
        (rule, "lamp.policy"),
        (employee, "lamp.ticket"),
        (other, "lamp.policy"),
    ):
        event = events[response.headers["X-OmniMind-Request-Id"]]
        assert event["operation"] == operation and event["hit"] is True
        assert len(event["references"]) == 1
        scopes.append(event["scope"])
    assert scopes[0] == scopes[1] != scopes[2] == scopes[3]
    redacted = json.dumps(audit, ensure_ascii=False)
    for value in ("customer-42", "colleague", "Maple", "研发部", visible["id"], internal["id"]):
        assert value not in redacted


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
async def test_lookup_and_review_are_signed_and_strict(bridge):
    schemas = {t["name"]: t["parameters_schema"] for t in _TOOLS}
    assert schemas["omnimind_lookup"]["required"] == ["code"]
    review = schemas["omnimind_review"]
    assert review["required"] == ["evidence_ids"]
    assert [mode["required"] for mode in review["oneOf"]] == [["field"], ["question"]]
    assert review["properties"]["evidence_ids"]["uniqueItems"]
    assert review["properties"]["code"] == schemas["omnimind_lookup"]["properties"]["code"]
    assert review["oneOf"][1]["properties"]["code"] is False
    assert review["oneOf"][0]["properties"]["require_channels"] is False
    channels = review["properties"]["require_channels"]
    assert channels["uniqueItems"] and channels["maxItems"] == 4
    assert set(channels["items"]["enum"]) == {"audio", "frame", "image", "pdf"}

    async with bridge(_Catalog()) as call:
        for tool, args in (
            ("lookup", {"code": "SKU-209"}),
            ("review", {"evidence_ids": ["clip01"], "field": "SKU"}),
        ):
            denied = await call(tool, args, scopes=["tool:omnimind_search"])
            assert denied.status_code == 401
            assert (await call(tool, args, actor_id="other")).status_code == 403
            assert (await call(tool, {**args, "collection": "internal"})).status_code == 403
            for bad in (
                {"tenant_id": "other"},
                {"required_tags": []},
                {"required_tags": ["a", "a"]},
            ):
                assert (await call(tool, {**args, **bad})).status_code == 422
        for bad in ({"code": "SKU--209"}, {"code": "SKU-209", "limit": "2"}, {"code": 209}):
            assert (await call("lookup", bad)).status_code == 422
        for bad in (
            {},
            {"field": "SKU", "question": "Which SKU?"},
            {"code": "SKU-209", "question": "Which SKU?"},
            {"code": "SKU--209", "field": "SKU"},
            {"code": 209, "field": "SKU"},
            {"require_channels": ["image"], "field": "SKU"},
            {"require_channels": [], "question": "Color?"},
            {"require_channels": ["ocr"], "question": "Color?"},
            {"require_channels": ["frame", "frame"], "question": "Color?"},
            {"expected": "SKU-209", "question": "Which SKU?"},
            {"field": "SKU", "evidence_ids": ["clip01", "clip01"]},
            {"field": "SKU", "evidence_ids": ["a b"]},
        ):
            assert (await call("review", {"evidence_ids": ["clip01"], **bad})).status_code == 422


@pytest.mark.asyncio
async def test_lookup_and_review_only_current_granted_evidence(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "db")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    tags = ["model:Maple", "region:CN"]

    def manual(name, sku, collection="published-manuals", labels=tags):
        path = tmp_path / f"{name}.txt"
        path.write_text(f"SKU: {sku}\n保修期: 18 个月", encoding="utf8")
        doc = kb.ingest(owner, path, collection, tags=labels, source=f"private/{name}")
        return kb.segments(owner, doc["id"])[0]["id"]

    current = manual("Maple", "SKU-209")
    other = manual("Maple2", "SKU-209/2")
    private = manual("Hidden", "SKU-209", "internal")
    excluded = manual("Overseas", "SKU-209", labels=tags[:1])
    async with bridge(kb) as call:
        query = {"code": "SKU-209", "required_tags": tags}
        response = await call("lookup", query)
        assert response.status_code == 200 and "private/" not in response.text
        assert response.json()["truncated"] is False
        (hit,) = response.json()["hits"]
        assert hit["evidence_id"] == current and hit["collection"] == "published-manuals"
        assert "SKU-209" in hit["quote"]
        check = {"field": "保修期", "expected": "18 个月", "required_tags": tags}
        read = {**query, **check, "evidence_ids": [hit["evidence_id"]]}
        _replace_grant(tmp_path / "bridge.json", tools=["omnimind_review"], media_review=False)
        assert (await call("lookup", query)).status_code == 403
        result = await call("review", read)
        _replace_grant(tmp_path / "bridge.json", tools=["omnimind_lookup", "omnimind_review"])
        assert result.json()["status"] == "matched" and "private/" not in result.text
        (citation,) = result.json()["citations"]
        assert citation["evidence_id"] == current and citation["value"] == "18 个月"
        assert citation["quote"] == "保修期: 18 个月"
        assert citation["code"] == query["code"]
        conflict = await call("review", {**check, "field": "SKU", "evidence_ids": [current, other]})
        assert conflict.json()["status"] == "conflict"
        for unavailable in (private, excluded, "unknown"):
            denied = await call("review", {**check, "evidence_ids": [current, unavailable]})
            assert denied.status_code == 422 and unavailable not in denied.text
            assert current not in denied.text
        manual("Maple", "SKU-210")
        assert (await call("review", read)).status_code == 422
        assert (await call("lookup", query)).json() == {"hits": [], "truncated": False}


@pytest.mark.asyncio
async def test_review_keeps_each_code_with_its_own_fields(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "db")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    scope = {"collection": "published-manuals", "required_tags": ["model:Maple", "v2"]}
    path = tmp_path / "guide.txt"
    path.write_text("故障码: E17\n现象: 黄灯\n\n故障码: E18\n处理办法: 复位", encoding="utf8")
    kb.ingest(owner, path, scope["collection"], tags=scope["required_tags"])
    async with bridge(kb) as call:
        (hit,) = (await call("lookup", {**scope, "code": "E17"})).json()["hits"]
        ids = [hit["evidence_id"]]
        check = {**scope, "field": "处理办法", "expected": "复位", "evidence_ids": ids}
        for extra in ({"code": "E17"}, {"code": "E19"}, {}):
            result = (await call("review", {**check, **extra})).json()
            assert result["status"] == "insufficient" and result["missing_ids"] == ids
            assert not result["citations"]
        verified = (await call("review", {**check, "code": "e18"})).json()
        assert verified["status"] == "matched" and not verified["missing_ids"]
        (row,) = verified["citations"]
        assert row["evidence_id"] == ids[0] and row["code"] == "E18"
        text = kb.evidence(owner, ids[0])["text"]
        assert text[row["code_start"] : row["code_end"]] == "E18"
        assert text[row["quote_start"] : row["quote_end"]] == "处理办法: 复位"


@pytest.mark.asyncio
async def test_media_review_requires_operator_opt_in(bridge, tmp_path, monkeypatch):
    from PIL import Image

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "db")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    path = tmp_path / "panel.png"
    Image.new("RGB", (64, 64), "blue").save(path)
    doc = kb.ingest(owner, path, "published-manuals", source="internal-path")
    image_id = kb.segments(owner, doc["id"])[0]["id"]
    monkeypatch.delenv("OMNIMIND_AGENT_MEDIA_REVIEW", raising=False)
    monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "http://127.0.0.1/v1/chat/completions")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "fixture")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
    calls = []

    def post(cfg, content, **_):
        calls.append(content)
        if len(calls) > 1:
            raise RuntimeError("private provider detail")
        return '{"claims":[{"text":"Blue.","refs":["m1"]}]}'

    monkeypatch.setattr("omnimind.perception._post", post)
    async with bridge(kb) as call:
        request = {"evidence_ids": [image_id], "question": "What color is the panel?"}
        assert (await call("review", request)).status_code == 403
        assert not calls
        monkeypatch.setenv("OMNIMIND_AGENT_MEDIA_REVIEW", "1")
        policy = tmp_path / "bridge.json"
        initial = policy.read_bytes()
        _replace_grant(policy, tools=["omnimind_review"])
        assert (await call("review", request)).status_code == 403
        _replace_grant(policy, media_review=False)
        assert (await call("review", request)).status_code == 403
        _replace_grant(policy, media_review=True)
        monkeypatch.delenv("OMNIMIND_AGENT_MEDIA_REVIEW")
        assert (await call("review", request)).status_code == 403
        assert not calls
        monkeypatch.setenv("OMNIMIND_AGENT_MEDIA_REVIEW", "1")
        seen = await call("review", {**request, "require_channels": ["image"]})
        assert seen.status_code == 200 and len(calls) == 1
        assert seen.json()["status"] == "observed" and "Blue." in seen.json()["answer"]
        (citation,) = seen.json()["citations"]
        assert citation["evidence_id"] == image_id and citation["reviewed"]
        assert "internal-path" not in seen.text and "base64" not in seen.text
        # Legacy grants without either key continue to inherit the service opt-in.
        policy.write_bytes(initial)
        failed = await call("review", request)
        assert failed.status_code == 503 and "private provider detail" not in failed.text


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
        assert historical["document_id"] == original["document_id"] != current["document_id"]
        assert historical["version"] == 1 and "10:00" in historical["text"]
        assert historical["is_current"] is False and historical["retired_at"]
        old = await call("evidence", {"evidence_id": original["evidence_id"], "related_limit": 3})
        assert old.json() == {"evidence": historical, "related": []}


@pytest.mark.asyncio
async def test_signed_sequence_projection_and_limits(bridge):
    query = {"first": "red", "then": "blue"}
    async with bridge(_Catalog()) as call:
        response = await call("sequence", query)
        assert response.status_code == 200, response.text
        (pair,) = response.json()["pairs"]
        assert pair["gap"] == 1.5 and pair["score"] == 0.82
        for event in ("first", "then"):
            clip = pair[event]
            assert clip["truncated"] and clip["next_offset"] == len(clip["text"]) == 450
            assert clip["is_current"] and "source" not in clip and "meta" not in clip
        assert pair["first"]["end_seconds"] == 16 and pair["then"]["start_seconds"] == 17.5
        assert (await call("sequence", query, scopes=["tool:omnimind_search"])).status_code == 401
        assert (await call("sequence", {**query, "collection": "internal"})).status_code == 403
        for args in (
            {"limit": 6},
            {"max_gap": -1},
            {"max_gap": 21601},
            {"then": ""},
            {"tenant": "internal"},
        ):
            assert (await call("sequence", {**query, **args})).status_code == 422


@pytest.mark.asyncio
async def test_sequence_expands_both_authorized_windows(bridge, tmp_path):
    from runpy import run_path

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    run_path(str(_EXAMPLES / "smoke" / "serve.py"))["add_movie"](kb, owner, tmp_path)
    async with bridge(kb) as call:
        response = await call("sequence", {"first": "red", "then": "blue", "max_gap": 0.5})
        assert response.status_code == 200, response.text
        (pair,) = response.json()["pairs"]
        assert pair["gap"] == 0
        assert pair["first"]["end_seconds"] == pair["then"]["start_seconds"] == 3
        assert pair["first"]["document_id"] == pair["then"]["document_id"]
        assert pair["first"]["evidence_id"] != pair["then"]["evidence_id"]
        for clip in (pair["first"], pair["then"]):
            assert clip["collection"] == "published-manuals"
            read = await call("evidence", {"evidence_id": clip["evidence_id"]})
            assert read.json()["evidence"] == clip
        reverse = await call("sequence", {"first": "blue", "then": "red"})
        assert reverse.json()["pairs"] == []
        assert (await call("sequence", {"first": "red", "then": " Red "})).status_code == 422


@pytest.mark.asyncio
async def test_document_grouping_is_opt_in(bridge):
    class Recorder(_Catalog):
        calls = []

        def search(self, who, **kwargs):
            assert who == self.expected
            self.calls.append(kwargs)
            return [self.record]

    spec = next(tool for tool in _TOOLS if tool["name"] == "omnimind_search")
    field = spec["parameters_schema"]["properties"]["group_by"]
    assert field == {
        "type": "string",
        "enum": ["evidence", "document", "page"],
        "default": "evidence",
    }
    catalog = Recorder()
    ref = {"evidence_id": "clip01", "query": "blue", "modalities": ["video"]}
    async with bridge(catalog) as call:
        for opts in ({}, {"group_by": "evidence"}, {"group_by": "document"}):
            response = await call("search", {**ref, **opts})
            assert response.status_code == 200 and set(response.json()) == {"hits"}
        for invalid in ("video", "", None, True):
            assert (await call("search", {**ref, "group_by": invalid})).status_code == 422
        forbidden = {**ref, "group_by": "document", "collection": "internal"}
        assert (await call("search", forbidden)).status_code == 403
    legacy = {**ref, "collection": None, "limit": 5}
    assert catalog.calls == [legacy, legacy, {**legacy, "group_by": "document"}]


@pytest.mark.asyncio
async def test_lamp_prior_questions_contract(bridge):
    class Questions(_Catalog):
        def search_history(self, who, query, *, prior_questions, collection, limit):
            assert who == self.expected and query == "Where?"
            assert collection is None and limit == 5
            assert prior_questions == ["A", "B", "北" * 2037]
            scores = {"question_rank": 1, "history_rank": None, "private": "omit"}
            return [dict(self.record, scores=scores)] * 7

    spec = next(tool for tool in _TOOLS if tool["name"] == "omnimind_search")
    field = spec["parameters_schema"]["properties"]["prior_questions"]
    assert (field["minItems"], field["maxItems"]) == (1, 3)
    # 6 + 1 + 1 + 2037 code points plus three line separators.
    params = {"query": " Where? ", "prior_questions": [" A ", "B", "北" * 2037]}
    async with bridge(Questions()) as call:
        result = await call("search", params)
        assert result.status_code == 200, result.text
        rows = result.json()["hits"]
        assert len(rows) == 5 and rows[0]["question_rank"] == 1 and rows[0]["history_rank"] is None
        assert rows[0]["evidence_id"] == "clip01" and rows[0]["start_seconds"] == 7.5
        assert len(rows[0]["text"]) == 450 and "scores" not in rows[0]
        assert "omit" not in result.text and "北" not in result.text
        assert (await call("search", {**params, "collection": "internal"})).status_code == 403
        assert (await call("search", {"prior_questions": ["A"]})).status_code == 422
        for bad in (
            {"query": "Where??"},
            {"query": " "},
            {"limit": 0},
            {"limit": 11},
            {"limit": True},
            {"modalities": None},
            {"modalities": ["pdf"]},
            {"group_by": "evidence"},
            {"context_ids": ["manual"]},
            {"context_ids": None},
            {"include_other_sources": False},
            {"evidence_id": None},
            {"evidence_id": "clip01"},
            {"attachment_limit": None},
            {"attachment_limit": 1},
            {"as_of": "2025-01-01"},
            *(
                {"prior_questions": v}
                for v in (None, [], "first", [None], [1], [False], [""], ["a", " "], ["a"] * 4)
            ),
        ):
            denied = await call("search", {**params, **bad})
            assert denied.status_code == 422 and "北" not in denied.text


@pytest.mark.asyncio
async def test_lamp_history_preserves_question_leaders_and_rechecks_grant(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    for name in ("North pavilion", "West pavilion", "Maple ticket office"):
        path = tmp_path / f"{name}.txt"
        path.write_text(name, encoding="utf8")
        kb.ingest(owner, path, "internal")
        kb.ingest(owner, path, "published-manuals")
    query = {"query": "pavilion", "collection": "published-manuals"}
    params = {**query, "prior_questions": ["Maple ticket office"]}
    async with bridge(kb) as call:
        direct = (await call("search", {**query, "limit": 2})).json()["hits"]
        assert len(direct) == 2
        for limit in (1, 2):
            short = (await call("search", {**params, "limit": limit})).json()["hits"]
            assert short == [
                dict(row, question_rank=i, history_rank=None)
                for i, row in enumerate(direct[:limit], 1)
            ]
        found = (await call("search", params)).json()["hits"]
        assert [row["evidence_id"] for row in found[:2]] == [row["evidence_id"] for row in direct]
        assert len({row["evidence_id"] for row in found}) == len(found) == 3
        assert found[2]["text"] == "Maple ticket office" and found[2]["history_rank"] > 0
        assert all(row["collection"] == "published-manuals" for row in found)
        for row in found:
            child = await call("evidence", {"evidence_id": row["evidence_id"]})
            assert child.json()["evidence"]["text"] == row["text"]
        policy = tmp_path / "bridge.json"
        policy.write_text(
            json.dumps({**json.loads(policy.read_bytes()), "grants": []}), encoding="utf8"
        )
        revoked = await call("search", params)
        assert revoked.status_code == 403 and "Maple" not in revoked.text


@pytest.mark.asyncio
async def test_lamp_source_search_contract(bridge):
    class Sources(_Catalog):
        def search_sources(self, who, query, *, context_ids, collection, limit):
            assert who == self.expected and query == "pavilion"
            assert collection is None and limit == 5
            assert context_ids == ["x" * 128, "a", "b", "c", "d", "e"]
            return []

    spec = next(tool for tool in _TOOLS if tool["name"] == "omnimind_search")
    field = spec["parameters_schema"]["properties"]["context_ids"]
    assert spec["parameters_schema"]["properties"]["include_other_sources"] == {"type": "boolean"}
    assert (field["minItems"], field["maxItems"], field["uniqueItems"]) == (1, 6, True)
    assert field["items"]["maxLength"] == 128
    ids = ["x" * 128, "a", "b", "c", "d", "e"]
    params = {"query": "pavilion", "context_ids": ids}
    async with bridge(Sources()) as call:
        assert (await call("search", params)).json() == {"hits": []}
        assert (await call("search", {**params, "include_other_sources": False})).json() == {
            "hits": []
        }
        for value in (None, "true", "false", 0, 1, 1.0, {}, []):
            assert (
                await call("search", {**params, "include_other_sources": value})
            ).status_code == 422
        for value in (False, True):
            invalid = {"query": "pavilion", "include_other_sources": value}
            assert (await call("search", invalid)).status_code == 422
            assert (await call("search", {**invalid, "context_ids": []})).status_code == 422
        for bad in (
            {"query": " "},
            {"limit": 0},
            {"limit": 11},
            {"limit": True},
            {"group_by": "evidence"},
            {"group_by": "document"},
            {"group_by": "page"},
            {"modalities": None},
            {"modalities": ["text"]},
            {"attachment_limit": 1},
            {"evidence_id": "clip01"},
            {"evidence_id": None},
            {"media": "clip.wav"},
            {"as_of": "2025-12-12"},
            *(
                {"context_ids": value}
                for value in (None, [], [""], [" "], ["x" * 129], [1], ["a", "a"], "a", ids + ["f"])
            ),
        ):
            assert (await call("search", {**params, **bad})).status_code == 422
        assert (await call("search", {"context_ids": ids})).status_code == 422
        assert (await call("search", {**params, "collection": "internal"})).status_code == 403


@pytest.mark.asyncio
async def test_lamp_source_search_requires_every_current_revision(bridge, tmp_path):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    manual = tmp_path / "guide.txt"
    manual.write_text("Welcome. " * 125 + "Eastern pavilion", encoding="utf8")
    current = kb.ingest(owner, manual, "published-manuals")
    first, last = kb.segments(owner, current["id"])
    hidden = kb.ingest(owner, manual, "internal")
    restricted = kb.segments(owner, hidden["id"])[0]
    extra = tmp_path / "tickets.txt"
    extra.write_text("Eastern pavilion ticket office", encoding="utf8")
    other = kb.ingest(owner, extra, "published-manuals")
    ticket = kb.segments(owner, other["id"])[0]
    kb.ingest(owner, extra, "internal")
    kb.ingest(Principal("foreign", frozenset({"*"}), True), extra, "published-manuals")
    params = {"query": "Eastern pavilion", "context_ids": [first["id"]], "limit": 10}
    async with bridge(kb) as call:
        result = await call("search", params)
        assert result.status_code == 200 and set(result.json()) == {"hits"}
        hits = result.json()["hits"]
        assert hits[0]["evidence_id"] == last["id"] != first["id"]
        assert {hit["document_id"] for hit in hits} == {current["id"]}
        assert "Eastern pavilion" in hits[0]["text"]
        assert not {"global_rank", "context_rank"}.intersection(hits[0])
        strict = await call("search", {**params, "include_other_sources": False})
        assert strict.json() == result.json()
        wider = {**params, "query": "Eastern pavilion ticket office", "include_other_sources": True}
        expanded = await call("search", wider)
        ranked = expanded.json()["hits"]
        assert {hit["document_id"] for hit in ranked} == {current["id"], other["id"]}
        assert ranked[0]["evidence_id"] == ticket["id"] and ranked[0]["global_rank"] == 1
        assert ranked[0]["context_rank"] is None
        assert ranked[1]["evidence_id"] == last["id"] and ranked[1]["context_rank"] == 1
        assert all("scores" not in hit and "global_rank" in hit for hit in ranked)
        for hit in ranked:
            read = await call("evidence", {"evidence_id": hit["evidence_id"]})
            assert read.json()["evidence"]["text"].startswith(hit["text"])
        pair = {
            "query": "ticket office",
            "collection": "published-manuals",
            "context_ids": [first["id"], ticket["id"]],
        }
        assert (await call("search", pair)).json()["hits"][0]["evidence_id"] == ticket["id"]
        for bad_id in (last["id"], restricted["id"], "unknown"):
            for expand in (False, True):
                denied = await call(
                    "search",
                    {
                        **params,
                        "context_ids": [first["id"], bad_id],
                        "include_other_sources": expand,
                    },
                )
                assert denied.status_code == 422 and "Eastern pavilion" not in denied.text

        # A caller with two readable collections can still narrow both searches.
        policy = tmp_path / "bridge.json"
        rules = json.loads(policy.read_bytes())
        rules["grants"][0]["collections"].append("internal")
        policy.write_text(json.dumps(rules), encoding="utf8")
        narrow = await call("search", {**wider, "collection": "published-manuals"})
        assert narrow.json() == expanded.json()
        wrong_scope = {**wider, "collection": "internal"}
        assert (await call("search", wrong_scope)).status_code == 422

        manual.write_text("Revised Eastern pavilion", encoding="utf8")
        kb.ingest(owner, manual, "published-manuals")
        for expand in (False, True):
            stale = await call("search", {**pair, "include_other_sources": expand})
            assert stale.status_code == 422 and ticket["id"] not in stale.text
        policy.write_text(
            json.dumps({**json.loads(policy.read_bytes()), "grants": []}), encoding="utf8"
        )
        for expand in (False, True):
            revoked = await call(
                "search",
                {
                    "query": "ticket office",
                    "context_ids": [ticket["id"]],
                    "include_other_sources": expand,
                },
            )
            assert revoked.status_code == 403 and ticket["id"] not in revoked.text


@pytest.mark.asyncio
async def test_lamp_page_search_contract(bridge):
    ranks = {"page_ranks": [4, None, 1], "page_views_indexed": 13, "page_count": 13}

    class Catalog(_Catalog):
        def search_pages(self, who, query, **kwargs):
            assert who == self.expected and query == "pavilion"
            assert kwargs == {"collection": None, "limit": 5}
            return [
                dict(
                    self.record,
                    modality="pdf",
                    page=2,
                    start=None,
                    end=None,
                    scores={**ranks, "other": "internal-only"},
                )
            ] * 8

    query = {"query": "pavilion", "group_by": "page"}
    async with bridge(Catalog()) as call:
        result = await call("search", query)
        assert set(result.json()) == {"hits"} and len(result.json()["hits"]) == 5
        hit = result.json()["hits"][0]
        assert {key: hit[key] for key in ranks} == ranks
        assert hit["page"] == 2 and hit["evidence_id"] == _Catalog.record["id"]
        assert len(hit["text"]) == hit["next_offset"] == 450
        assert not {"source", "meta", "scores"}.intersection(hit)
        assert "internal-only" not in result.text
        for bad in (
            {"query": "  "},
            {"limit": 11},
            {"limit": 0},
            {"attachment_limit": 1},
            {"attachment_limit": None},
            {"modalities": ["pdf"]},
            {"modalities": None},
            {"evidence_id": "page"},
            {"evidence_id": None},
            {"as_of": "2025-12-12"},
            {"media": "photo.png"},
        ):
            assert (await call("search", {**query, **bad})).status_code == 422
        assert (
            await call("search", {"group_by": "page", "evidence_id": "clip01"})
        ).status_code == 422
        assert (await call("search", {**query, "collection": "internal"})).status_code == 403


@pytest.mark.asyncio
async def test_lamp_page_search_cites_distinct_pages_and_rechecks_access(bridge, tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    writer = Principal("helpdesk", frozenset({"*"}), True)
    path = tmp_path / "pavilion.pdf"
    pdf = Canvas(str(path))
    # Multiple segments on the first page must yield a single page citation.
    for line in range(48):
        pdf.drawString(60, 750 - line * 14, f"Western pavilion floor plan, gallery section {line}")
    pdf.showPage()
    pdf.drawString(60, 730, "Eastern pavilion floor plan")
    pdf.save()
    doc = kb.ingest(writer, path, "published-manuals")
    kb.ingest(writer, path, "internal")
    assert len(kb.segments(writer, doc["id"])) > 2
    query = {"query": "pavilion floor plan", "group_by": "page", "limit": 10}
    async with bridge(kb) as call:
        response = await call("search", query)
        assert response.status_code == 200, response.text
        hits = response.json()["hits"]
        assert len(hits) == 2 and {hit["page"] for hit in hits} == {1, 2}
        for hit in hits:
            assert hit["document_id"] == doc["id"] and hit["modality"] == "pdf"
            assert hit["page_count"] == 2 and hit["page_views_indexed"] == 0
            assert len(hit["page_ranks"]) == 3 and hit["page_ranks"][2] is None
            read = await call("evidence", {"evidence_id": hit["evidence_id"]})
            evidence = read.json()["evidence"]
            assert evidence["page"] == hit["page"] and evidence["text"].startswith(hit["text"])
        policy = tmp_path / "bridge.json"
        policy.write_text(
            json.dumps({**json.loads(policy.read_bytes()), "grants": []}), encoding="utf8"
        )
        revoked = await call("search", query)
        assert revoked.status_code == 403 and doc["id"] not in revoked.text


@pytest.mark.asyncio
async def test_lamp_attachment_search_contract(bridge):
    class Catalog(_Catalog):
        def search_with_attachments(self, who, query, **kwargs):
            assert who == self.expected and query == "Quartz"
            assert kwargs == {"collection": None, "limit": 20, "attachment_limit": 10}
            return {"hits": [], "attachments": []}

    spec = next(tool for tool in _TOOLS if tool["name"] == "omnimind_search")
    assert spec["parameters_schema"]["properties"]["attachment_limit"] == {
        "type": "integer",
        "minimum": 1,
        "maximum": 10,
    }
    params = {"query": "Quartz", "attachment_limit": 10}
    async with bridge(Catalog()) as call:
        valid = await call("search", {**params, "limit": 20})
        assert valid.json() == {"hits": [], "attachments": []}
        for bad in (
            {"query": "  "},
            {"limit": 21},
            {"group_by": "evidence"},
            {"modalities": ["text"]},
            {"modalities": None},
            {"evidence_id": "note"},
            {"as_of": "2025-12-12"},
            {"media": "photo.png"},
            *({"attachment_limit": v} for v in (None, 0, -1, 11, "1", 1.0, True, False)),
        ):
            assert (await call("search", {**params, **bad})).status_code == 422
        assert (await call("search", {"attachment_limit": 1})).status_code == 422
        assert (await call("search", {"query": "Quartz", "limit": 11})).status_code == 422
        assert (await call("search", {**params, "collection": "internal"})).status_code == 403


@pytest.mark.asyncio
async def test_lamp_attachment_search_resolves_later_passage_and_rechecks_grant(bridge, tmp_path):
    from runpy import run_path

    from PIL import Image

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    writer = Principal("helpdesk", frozenset({"*"}), True)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (64, 64), "blue").save(photo)
    doc = kb.ingest(writer, photo, "published-manuals", source="internal-path")
    image = kb.segments(writer, doc["id"])[0]["id"]
    add_guide = run_path(str(_EXAMPLES / "smoke" / "serve.py"))["add_guide"]
    first, binding = add_guide(kb, writer, tmp_path, image)
    query = {"query": "Quartz exhibition", "collection": "published-manuals", "limit": 1}
    lookup = {**query, "attachment_limit": 1}
    async with bridge(kb) as call:
        ordinary = await call("search", {**query, "group_by": "document"})
        response = await call("search", lookup)
        assert response.status_code == 200 and "internal-path" not in response.text
        assert response.json()["hits"] == ordinary.json()["hits"]
        assert (await call("search", {**lookup, "group_by": "document"})).json() == response.json()
        (seed,) = response.json()["hits"]
        (ref,) = response.json()["attachments"]
        assert ref["seed_id"] == seed["evidence_id"] == first != binding["text_id"]
        assert ref["binding"] == binding and ref["evidence_id"] == image
        assert ref["anchor_pos"] == 1 and ref["anchor_page"] is None
        assert not ref["anchor_truncated"] and ref["anchor_text"] == "北厅"
        assert not {"source", "meta", "scores"}.intersection(ref)
        read = await call(
            "evidence", {"evidence_id": binding["text_id"], "offset": binding["start"]}
        )
        assert read.json()["evidence"]["text"] == ref["anchor_text"]

        # A long quote remains addressable through the complete original range.
        kb.bind_media(writer, binding["text_id"], image, start=0, end=binding["end"])
        (ref,) = (await call("search", lookup)).json()["attachments"]
        assert ref["anchor_truncated"] and len(ref["anchor_text"]) == 256
        assert ref["binding"]["end"] == binding["end"]
        policy = tmp_path / "bridge.json"
        policy.write_text(
            json.dumps({**json.loads(policy.read_bytes()), "grants": []}), encoding="utf8"
        )
        revoked = await call("search", lookup)
        assert revoked.status_code == 403 and image not in revoked.text
        assert (await call("evidence", {"evidence_id": image})).status_code == 403


@pytest.mark.asyncio
async def test_document_grouping_keeps_individual_citations_for_matching_titles(bridge, tmp_path):
    from runpy import run_path
    from uuid import UUID

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    run_path(str(_EXAMPLES / "smoke" / "serve.py"))["add_movie"](kb, owner, tmp_path)
    kb.ingest(owner, tmp_path / "events.avi", "published-manuals", source="second-video")
    visible = {doc["id"] for doc in kb.documents(_Catalog.expected)}
    assert len(visible) == 2
    query = {"query": "events.avi", "modalities": ["video"]}
    async with bridge(kb) as call:
        hits = (await call("search", query)).json()["hits"]
        assert len(hits) == 4
        grouped = await call("search", {**query, "group_by": "document"})
        assert grouped.status_code == 200, grouped.text
        reps = grouped.json()["hits"]
        assert len(reps) == 2 and {h["document_id"] for h in reps} == visible
        for hit in reps:
            assert hit["title"] == "events.avi"
            assert UUID(hit["document_id"]).version == 4
            assert hit == next(h for h in hits if h["document_id"] == hit["document_id"])
            read = await call("evidence", {"evidence_id": hit["evidence_id"]})
            assert read.json()["evidence"] == hit


@pytest.mark.asyncio
async def test_moments_projection_and_continuation(bridge):
    class MomentCatalog(_Catalog):
        def moments(self, who, **kwargs):
            assert who == self.expected
            assert kwargs == {"query": "海浪", "collection": None, "limit": 3, "max_gap": 3}
            return [
                {
                    "document_id": self.record["document_id"],
                    "start": 7.5,
                    "end": 16.0,
                    "score": 0.81,
                    "segments": [self.record],
                    "private": "omit",
                }
            ]

    async with bridge(MomentCatalog()) as call:
        result = await call("moments", {"query": "海浪"})
        assert result.status_code == 200, result.text
        (candidate,) = result.json()["moments"]
        assert set(candidate) == {"document_id", "start", "end", "score", "segments"}
        (clip,) = candidate["segments"]
        assert clip["document_id"] == candidate["document_id"]
        assert clip["start_seconds"] == candidate["start"] == 7.5
        assert clip["end_seconds"] == candidate["end"] == 16.0
        assert clip["is_current"] and "source" not in clip and "meta" not in clip
        assert clip["truncated"] and clip["next_offset"] == len(clip["text"]) == 256
        tail = await call("evidence", {"evidence_id": clip["evidence_id"], "offset": 256})
        assert clip["text"] + tail.json()["evidence"]["text"] == _Catalog.record["text"]


@pytest.mark.asyncio
async def test_moments_policy_and_schema(bridge):
    spec = next(t for t in _TOOLS if t["name"] == "omnimind_moments")
    schema = spec["parameters_schema"]
    assert schema["required"] == ["query"] and schema["additionalProperties"] is False
    assert schema["properties"]["query"]["maxLength"] == 2048
    assert schema["properties"]["min_query_score"] == {"type": "number", "minimum": 0, "maximum": 1}
    assert (
        schema["properties"]["limit"]["default"] == schema["properties"]["max_gap"]["default"] == 3
    )
    async with bridge(_Catalog()) as call:
        query = {"query": "red"}
        assert (await call("moments", query, scopes=["tool:omnimind_sequence"])).status_code == 401
        assert (await call("moments", query, actor_id="colleague")).status_code == 403
        assert (await call("moments", {**query, "collection": "internal"})).status_code == 403
        for invalid in [
            {"query": ""},
            {"query": " "},
            {"query": "字" * 2049},
            {"limit": 0},
            {"limit": 6},
            {"max_gap": -1},
            {"max_gap": 21601},
            {"limit": True},
            {"max_gap": "2"},
            {"min_query_score": -0.001},
            {"min_query_score": 1.001},
            {"min_query_score": None},
            {"min_query_score": False},
            {"min_query_score": True},
            {"min_query_score": "0.5"},
            {"min_query_score": float("inf")},
            {"min_query_score": float("nan")},
            {"as_of": "2026-01-01T00:00:00Z"},
            {"tenant_id": "internal"},
        ]:
            assert (await call("moments", {**query, **invalid})).status_code == 422


@pytest.mark.asyncio
async def test_moments_threshold_checks_whole_query_and_keeps_lower_scoring_segments(
    bridge, tmp_path, monkeypatch
):
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    query = {"query": "red then blue", "collection": "published-manuals"}
    calls = []

    def retrieve(who, prompt, **options):
        assert who == _Catalog.expected
        assert options["collection"] == query["collection"]
        assert options["mode"] == "dense" and options["modalities"] == ["audio", "video"]
        calls.append(prompt)
        score = {"red then blue": 0.8, "red": 0.4, "blue": 0.2}[prompt]
        pos = int(prompt == "blue")
        return [
            {
                **_Catalog.record,
                "pos": pos,
                "id": f"event{pos}",
                "start": pos,
                "end": pos + 1,
                "score": score,
            }
        ]

    monkeypatch.setattr(kb, "search", retrieve)
    async with bridge(kb) as call:
        expected = (await call("moments", query)).json()
        (moment,) = expected["moments"]
        assert moment["score"] < 0.8 and len(moment["segments"]) == 2
        assert calls == ["red", "blue"]
        for cutoff in (0, 0.8):
            calls.clear()
            result = await call("moments", {**query, "min_query_score": cutoff})
            assert result.json() == expected
            if cutoff:
                assert calls == [query["query"], "red", "blue"]
        for cutoff in (0.801, 1):
            calls.clear()
            result = await call("moments", {**query, "min_query_score": cutoff})
            assert result.json() == {"moments": []}
            assert calls == [query["query"]]


@pytest.mark.asyncio
async def test_moments_retain_real_video_evidence(bridge, tmp_path):
    from runpy import run_path

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    owner = Principal("helpdesk", frozenset({"*"}), True)
    run_path(str(_EXAMPLES / "smoke" / "serve.py"))["add_movie"](kb, owner, tmp_path)
    async with bridge(kb) as call:
        result = await call("moments", {"query": "red then blue", "max_gap": 0, "limit": 5})
        assert result.status_code == 200, result.text
        (candidate,) = result.json()["moments"]
        a, b = candidate["segments"]
        assert a["document_id"] == b["document_id"] == candidate["document_id"]
        assert candidate["start"] == a["start_seconds"] == 0
        assert candidate["end"] == b["end_seconds"] == 6
        assert a["end_seconds"] == b["start_seconds"] == 3
        for seg in (a, b):
            assert seg["collection"] == "published-manuals"
            read = await call("evidence", {"evidence_id": seg["evidence_id"]})
            assert read.json()["evidence"] == seg
        single = await call(
            "moments",
            {"query": "blue", "collection": "published-manuals", "limit": 1, "max_gap": 21600},
        )
        assert single.json()["moments"][0]["segments"] == [b]
        reverse = await call("moments", {"query": "blue then red"})
        assert reverse.json() == {"moments": []}

        updated = kb.ingest(owner, tmp_path / "events.avi", "published-manuals", title="Revised")
        current = await call("moments", {"query": "red then blue"})
        (new,) = current.json()["moments"]
        assert new["document_id"] == updated["id"] != candidate["document_id"]
        assert all(seg["is_current"] and seg["version"] == 2 for seg in new["segments"])
        saved = await call("evidence", {"evidence_id": a["evidence_id"]})
        assert saved.json()["evidence"]["is_current"] is False


@pytest.mark.asyncio
async def test_related_is_opt_in_and_range_checked(bridge):
    spec = next(t for t in _TOOLS if t["name"] == "omnimind_evidence")
    schema = spec["parameters_schema"]
    assert schema["required"] == ["evidence_id"]
    assert schema["properties"]["related_limit"] == {
        "type": "integer",
        "minimum": 0,
        "maximum": 10,
        "default": 0,
    }
    # This legacy adapter has no related method. The default must never call it.
    async with bridge(_Catalog()) as call:
        read = {"evidence_id": "clip01"}
        legacy = (await call("evidence", read)).json()
        assert set(legacy) == {"evidence"}
        assert (await call("evidence", {**read, "related_limit": 0})).json() == legacy
        for value in (-1, 11, True, False, 1.5, "2", None):
            response = await call("evidence", {**read, "related_limit": value})
            assert response.status_code == 422


@pytest.mark.asyncio
async def test_related_reuses_one_grant_and_projects_only_citation_fields(bridge):
    class Graph(_Catalog):
        def evidence(self, who, evidence_id):
            self.principal = who
            return super().evidence(who, evidence_id)

        def related(self, who, evidence_id, *, limit):
            assert who is self.principal and evidence_id == "clip01" and limit == 2
            return [
                {
                    **self.record,
                    "id": "note",
                    "modality": "text",
                    "start": None,
                    "end": None,
                    "scores": {
                        "links": ["attachment"],
                        "binding": {
                            "text_id": "note",
                            "media_id": "clip01",
                            "start": 2,
                            "end": 4,
                            "private": "omit",
                        },
                    },
                },
                {
                    **self.record,
                    "id": "clip02",
                    "scores": {"links": [f"label{i}" for i in range(13)]},
                },
            ]

    async with bridge(Graph()) as call:
        response = await call(
            "evidence", {"evidence_id": "clip01", "offset": 700, "related_limit": 2}
        )
        payload = response.json()
        assert payload["evidence"]["text"] == _Catalog.record["text"][700:]
        explicit, inferred = payload["related"]
        assert explicit["binding"] == {
            "text_id": "note",
            "media_id": "clip01",
            "start": 2,
            "end": 4,
        }
        assert explicit["links"] == ["attachment"] and explicit["start_seconds"] is None
        assert "binding" not in inferred and len(inferred["links"]) == 8
        for ref in (explicit, inferred):
            assert ref["truncated"] and ref["next_offset"] == len(ref["text"]) == 256
            assert ref["text"] == _Catalog.record["text"][:256]
            assert not {"source", "meta", "scores"}.intersection(ref)


@pytest.mark.asyncio
async def test_follow_explicit_attachment_in_both_directions_and_recheck_grants(bridge, tmp_path):
    from PIL import Image

    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(tmp_path / "library")
    writer = Principal("helpdesk", frozenset({"*"}), True)
    foreign = Principal("another", frozenset({"*"}), True)
    photo = tmp_path / "photo.png"
    Image.new("RGB", (64, 64), "blue").save(photo)

    def add(path, group="published-manuals", who=writer):
        doc = kb.ingest(who, path, group, tags=["tour"])
        return kb.segments(who, doc["id"])[0]["id"]

    caption = tmp_path / "label.txt"
    caption.write_text("A📷 北厅 blue", encoding="utf8")
    text = add(caption)
    extra = tmp_path / "guide.txt"
    extra.write_text("See you at reception.", encoding="utf8")
    neighbor = add(extra)
    image = add(photo)
    hidden = add(photo, "internal")
    alien = add(photo, who=foreign)
    binding = kb.bind_media(writer, text, image, start=3, end=5)
    policy = tmp_path / "bridge.json"

    async with bridge(kb) as call:

        async def follow(seed, limit=10):
            return await call("evidence", {"evidence_id": seed, "related_limit": limit})

        for seed, dest in [(text, image), (image, text)]:
            payload = (await follow(seed, 1)).json()
            (ref,) = payload["related"]
            assert ref["evidence_id"] == dest and ref["links"] == ["attachment"]
            assert ref["binding"] == binding
            excerpt = payload["evidence"] if seed == text else ref
            assert excerpt["text"][binding["start"] : binding["end"]] == "北厅"
        all_refs = (await follow(text)).json()["related"]
        assert [ref["evidence_id"] for ref in all_refs] == [image, neighbor]
        assert "binding" not in all_refs[1]
        assert (await follow(hidden)).status_code == 422
        assert (await follow(alien)).status_code == 422
        policy_data = json.loads(policy.read_bytes())
        policy_data["grants"][0]["collections"] = ["internal"]
        policy.write_text(json.dumps(policy_data), encoding="utf8")
        assert (await follow(text)).status_code == 422
        assert (await follow(image)).status_code == 422
        assert (await follow(hidden)).json()["related"] == []


# One person can have separate quotas and private traces for different agents.
@pytest.mark.asyncio
async def test_lamp_usage_and_citation_links_are_scoped_by_agent(
    bridge, tmp_path, monkeypatch, capsys
):
    monkeypatch.setenv("OMNIMIND_REQUESTS_PER_MINUTE", "2")
    monkeypatch.setenv("OMNIMIND_AUDIT", "1")
    path = tmp_path / "bridge.json"
    policy = json.loads(path.read_bytes())
    policy["grants"].append({**policy["grants"][0], "agent_id": "backup-desk"})
    path.write_text(json.dumps(policy), encoding="utf8")
    other = dict(
        agent_id="backup-desk",
        act=dict(
            session_id="support-session",
            agent_id="backup-desk",
            agent_version=1,
            run_id="example-run",
            lease_epoch=1,
        ),
    )
    catalog = _Catalog()
    eid = "e6" * 16
    catalog.record = {**catalog.record, "id": eid}
    query = {"query": "操作", "modalities": ["video"], "limit": 1}
    async with bridge(catalog) as call:
        start = await call("search", query)
        assert start.status_code == 200
        read = await call("evidence", {"evidence_id": eid})
        assert read.status_code == 200
        limited = await call("search", query)
        assert limited.status_code == 429 and 1 <= int(limited.headers["Retry-After"]) <= 61
        separate = await call("search", query, **other)
        assert separate.status_code == 200
    audit = [
        json.loads(line)
        for line in capsys.readouterr().err.splitlines()
        if line.startswith('{"event":"omnimind.request"')
    ]
    events = {event["request_id"]: event for event in audit}
    first, second, busy, last = [
        events[r.headers["X-OmniMind-Request-Id"]] for r in (start, read, limited, separate)
    ]
    assert first["scope"] == second["scope"] == busy["scope"] != last["scope"]
    assert first["operation"] == "lamp.search" and second["operation"] == "lamp.evidence"
    assert first["hit"] is True and second["hit"] is True
    assert busy["hit"] is None and not busy["references"]
    assert len(first["references"]) == 1
    assert first["references"] == second["references"] != last["references"]
    raw = json.dumps(audit, ensure_ascii=False)
    for value in (
        "backup-desk",
        "customer-42",
        "操作",
        "演示片段",
        eid,
        "example-run",
        "app.support",
    ):
        assert value not in raw


def test_two_agent_example_declares_matching_endpoints_and_private_collections():
    folder = _EXAMPLES / "agents"
    manifest = yaml.safe_load((folder / "lamp-extension.yaml").read_bytes())
    runtime = yaml.safe_load((folder / "runtime.example.yaml").read_bytes())
    settings = json.loads((folder / "bridge.example.json").read_bytes())
    tools = {"omnimind_lookup", "omnimind_evidence"}
    private = {"manual-expert": "manuals-private", "service-expert": "service-private"}
    assert manifest["tools"] == [tool for tool in _TOOLS if tool["name"] in tools]
    destinations = runtime["remote_tools"]["endpoints"]
    assert len(destinations) == len(manifest["tools"]) == len(settings["grants"]) == 2
    for tool in manifest["tools"]:
        (dest,) = [d for d in destinations if d["url"] == tool["endpoint_url"]]
        assert set(dest["allowed_agent_ids"]) == private.keys()
        assert dest["allowed_app_ids"] == ["support"]
        assert dest["side_effect_class"] == "READ_ONLY" and dest["untrusted_output"] is True
        assert dest["secrets"] == {tool["signing_secret"]: "OMNIMIND_LAMP_HMAC"}
    assert {g["agent_id"] for g in settings["grants"]} == private.keys()
    for grant in settings["grants"]:
        assert grant["tenant_id"] == "app.support" and grant["app_id"] == "support"
        assert grant["actor_type"] == "HUMAN" and grant["kb_tenant"] == "helpdesk"
        assert grant["actor_id"] == grant["user_id"] == "customer-42"
        assert set(grant["collections"]) == {"published-manuals", private[grant["agent_id"]]}
        assert set(grant["tools"]) == tools
