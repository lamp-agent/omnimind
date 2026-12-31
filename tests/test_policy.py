"""Business dates, revision visibility and cited text through the real catalog."""

import hashlib
import json
from contextlib import closing

import httpx
import pytest
from pydantic import ValidationError
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.policy import PolicyRequest, resolve_policy
from omnimind.server import create_app
from omnimind.types import Principal

_OWNER = Principal("demo", frozenset({"*"}), True)
_READER = Principal("demo", frozenset({"travel"}), subject="agent")
_PAYLOAD = dict(
    code="TR-7", department="研发部", on="2026-10-08", field="住宿上限", collection="travel"
)
_TEXT = """制度编号：TR-7
适用部门：研发部
生效日期：2024-02-29
失效日期：2026-10-08
住宿上限：360 元

制度编号：TR-7
适用部门：研发部
生效日期：2026-10-08
有效期至：长期有效
住宿上限：420 元"""


@pytest.fixture
def library(monkeypatch, tmp_path):
    for key in ("OMNIMIND_LAMP_CONFIG", "OMNIMIND_ACCESS_FILE", "OMNIMIND_TOKEN"):
        monkeypatch.delenv(key, raising=False)
    root = tmp_path / "catalog"
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    monkeypatch.setenv("OMNIMIND_TENANT", "demo")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(root)) as kb:

        def add(source="rules.txt", text=_TEXT, *, who=_OWNER, shelf="travel", tag="public"):
            file = tmp_path / source
            file.write_bytes(text.encode("utf8"))
            return kb.ingest(who, file, shelf, tags=[tag])

        yield kb, add


def check(kb, **changes):
    return resolve_policy(kb, _READER, PolicyRequest(**{**_PAYLOAD, **changes}))


def test_business_time_is_independent_of_ingest_time_and_reopens_each_line(library):
    kb, add = library
    add(text=_TEXT.replace("\n", "\r\n"))
    for day, value in (
        ("2024-02-29", "360 元"),
        ("2026-10-07", "360 元"),
        ("2026-10-08", "420 元"),
    ):
        result = check(kb, code="tr-7", on=day)
        assert result["status"] == "consistent" and result["answer"] == value
        [citation] = result["citations"]
        hit = kb.evidence(_READER, citation["evidence_id"])
        assert hit["created_at"] == citation["created_at"]
        assert citation["quote"] == f"住宿上限：{value}"
        for entry in (citation, *citation["scope"].values()):
            assert hit["text"][entry["quote_start"] : entry["quote_end"]] == entry["quote"]
        assert ("expires_on" in citation["scope"]) == (value == "360 元")
    for change in (dict(on="2024-02-28"), dict(department="人事部")):
        result = check(kb, **change)
        assert result["reason"] == "not_applicable" and result["answer"] == ""
    assert check(kb, code="TR-70")["reason"] == "not_found"


def test_replacement_and_overlapping_current_editions(library):
    kb, add = library
    add()
    old = check(kb)["citations"][0]["evidence_id"]
    revised = _TEXT.replace("420", "430")
    add(text=revised)
    assert check(kb)["answer"] == "430 元"
    assert not kb.evidence(_READER, old)["is_current"]
    add("notice.txt", _TEXT, tag="notice")
    conflict = check(kb)
    assert conflict["status"] == "conflict" and not conflict["answer"]
    assert {q["value"] for q in conflict["citations"]} == {"420 元", "430 元"}
    assert {q["version"] for q in conflict["citations"]} == {1, 2}
    assert old not in {q["evidence_id"] for q in conflict["citations"]}
    assert check(kb, required_tags=["notice"])["answer"] == "420 元"
    add("notice.txt", revised)
    ambiguous = check(kb)
    assert not ambiguous["answer"] and ambiguous["reason"] == "ambiguous"


def test_two_different_values_in_one_segment_remain_distinct(library):
    kb, add = library
    add(text=_TEXT.replace("失效日期", "有效期至"))
    result = check(kb)
    assert result["status"] == "conflict" and result["answer"] == ""
    a, b = result["citations"]
    assert a["evidence_id"] == b["evidence_id"]
    assert a["quote_start"] < b["quote_start"]


@pytest.mark.parametrize(
    ("file", "text"),
    [
        ("date.txt", _TEXT.replace("失效日期：2026-10-08", "附加条件：未知")),
        ("value.txt", _TEXT.replace("住宿上限：420 元", "餐补：150 元")),
        ("large.txt", _TEXT + "\n" + ("备注: 说明\n" * 190)),
        ("excerpt.html", "<p>TR-7</p>"),
    ],
)
def test_partial_or_unsupported_records_block_an_unqualified_answer(library, file, text):
    kb, add = library
    add()
    add(file, text)
    result = check(kb)
    assert result["reason"] == "invalid_record"
    assert result["status"] == "insufficient" and not result["answer"]
    assert result["candidates"] and not result["citations"]


@pytest.mark.parametrize("combined", [True, False])
def test_candidate_limits_never_turn_a_prefix_into_a_decision(library, combined):
    kb, add = library
    if combined:
        add(text="\n\n".join([_TEXT.split("\n\n")[1]] * 7))
    else:
        for i in range(7):
            add(f"rule{i}.txt")
    result = check(kb)
    assert result["reason"] == "truncated" and not result["answer"]
    assert not result["citations"] and 1 <= len(result["candidates"]) <= 6


@pytest.mark.parametrize(
    "change",
    [
        dict(on="2026-02-29"),
        dict(on="20261008"),
        dict(on="2026-10-08Z"),
        dict(on="2026-10-08T01:00:00Z"),
        dict(department=" 研发部"),
        dict(code="TR.*"),
        dict(field="有效期至"),
        dict(field="Policy ID"),
        dict(field="A:B"),
        dict(field=" "),
        dict(tenant="other"),
        dict(as_of="2026-10-08"),
        dict(on=None),
    ],
)
def test_never_infer_or_widen_requested_scope(change):
    with pytest.raises(ValidationError):
        PolicyRequest(**{**_PAYLOAD, **change})


@pytest.mark.asyncio
async def test_http_cli_and_grant_revocation(library, tmp_path, monkeypatch):
    kb, add = library
    add()
    add("draft.txt", _TEXT.replace("420", "123"), shelf="drafts")
    add("other.txt", _TEXT.replace("420", "789"), who=Principal("other", frozenset({"*"}), True))
    access = tmp_path / "acl.json"
    grants = [
        dict(
            tenant="demo",
            subject="agent",
            collections=["travel"],
            sha256=hashlib.sha256(b"read").hexdigest(),
        )
    ]
    access.write_text(json.dumps({"tokens": grants}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_TOKEN", "read")
    result = CliRunner().invoke(
        app,
        [
            "policy",
            "TR-7",
            "--department",
            "研发部",
            "--on",
            "2026-10-08",
            "--field",
            "住宿上限",
            "-c",
            "travel",
        ],
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.output)["answer"] == "420 元"
    transport = httpx.ASGITransport(app=create_app(kb))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        assert (await client.post("/api/policy", json=_PAYLOAD)).status_code == 401
        client.headers["authorization"] = "Bearer read"
        result = (await client.post("/api/policy", json=_PAYLOAD)).raise_for_status().json()
        assert result == check(kb)
        [q] = result["citations"]
        excerpt = (await client.get("/api/evidence/" + q["evidence_id"])).raise_for_status().json()
        assert excerpt["text"][q["quote_start"] : q["quote_end"]] == q["quote"]
        other = await client.post("/api/policy", json={**_PAYLOAD, "collection": "drafts"})
        assert other.status_code == 403 and "123 元" not in other.text
        missing = dict(_PAYLOAD)
        del missing["on"]
        assert (await client.post("/api/policy", json=missing)).status_code == 422
        access.write_text('{"tokens":[]}', encoding="utf8")
        assert (await client.post("/api/policy", json=_PAYLOAD)).status_code == 401


def test_reference_to_another_policy_is_not_an_identifier(library):
    kb, add = library
    add(text=_TEXT.replace("TR-7", "TR-8").replace("住宿上限：420 元", "参照：TR-7"))
    result = check(kb)
    assert result["reason"] == "not_found"
    assert not result["answer"] and not result["candidates"] and not result["citations"]


@pytest.mark.parametrize(
    "extra",
    [
        "适用地区：沪",
        "例外条款：仅适用于管理岗位",
        "备注：改为 180 元 失效日期=2026-10-05",
        "字段.餐补：50 元",
    ],
)
def test_undeclared_conditions_block_a_single_answer(library, extra):
    kb, add = library
    add(text=_TEXT + "\n" + extra)
    result = check(kb)
    assert result["reason"] == "invalid_record" and result["answer"] == ""
