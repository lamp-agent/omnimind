"""Compare complete business receipts across HTTP, embedded MCP and signed LampOS tools."""

import hashlib
import json
from pathlib import Path

import httpx
import pytest
from mcp.shared.memory import create_connected_server_and_client_session
from test_lampos import bridge as bridge
from test_lampos import records as records

from omnimind.mcp_server import create_server
from omnimind.server import create_app
from omnimind.types import Principal

_SHELF = "published-manuals"
_TRAVEL = Path(__file__).parents[1] / "examples" / "policies" / "travel.txt"
_TAGS = ["model:Maple", "v2"]


@pytest.mark.asyncio
async def test_same_business_receipts_across_clients(bridge, records, tmp_path, monkeypatch):
    kb, publish = records
    reader = Principal("helpdesk", frozenset({_SHELF}), subject="customer-42")
    grant = {
        "sha256": hashlib.sha256(b"reader").hexdigest(),
        "tenant": reader.tenant,
        "subject": reader.subject,
        "collections": [_SHELF],
    }
    (tmp_path / "access.json").write_text(json.dumps({"tokens": [grant]}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "reader")

    owner = Principal(reader.tenant, reader.collections, write=True)
    travel = kb.ingest(owner, _TRAVEL, _SHELF)
    (policy,) = kb.segments(reader, travel["id"])
    manual = publish("maple", "故障码: E17\n处理办法: 复位", _TAGS)
    publish("inventory", "仓库盘点时间：周一", ["E17"])

    async with (
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=create_app(kb)),
            base_url="http://test",
            headers={"Authorization": "Bearer reader"},
        ) as http,
        create_connected_server_and_client_session(create_server(kb, reader)) as mcp,
        bridge(kb) as lamp,
    ):

        async def query(action, **args):
            body = {"collection": _SHELF, **args}
            result = (await http.post(f"/api/{action}", json=body)).raise_for_status().json()
            tool = await mcp.call_tool(f"kb_{action}", body)
            assert not tool.isError
            assert tool.structuredContent == result
            assert (await lamp(action, body)).raise_for_status().json() == result
            return result

        await _check_policy(query, policy)
        await _check_ticket(query, manual)


async def _check_policy(query, hit):
    text = hit["text"]
    for day, amount, start, end_key, end in (
        ("2026-10-07", "320 元", "2025-02-01", "expires_on", "2026-10-08"),
        ("2026-10-08", "420 元", "2026-10-08", "effective_through", "2027-01-31"),
    ):
        result = await query("policy", code="TR-7", department="研发部", on=day, field="住宿上限")
        assert result["status"] == "consistent" and result["answer"] == amount
        (row,) = result["citations"]
        assert row["evidence_id"] == hit["id"] and row["quote"] == f"住宿上限：{amount}"
        assert {key: item["value"] for key, item in row["scope"].items()} == {
            "code": "TR-7",
            "department": "研发部",
            "effective_from": start,
            end_key: end,
        }
        # The code and department lines repeat. Both must point into the selected record.
        offset = text.rindex("制度编号", 0, text.index(row["quote"]))
        for item in (row, *row["scope"].values()):
            assert item["quote_start"] == text.index(item["quote"], offset)
            assert text[item["quote_start"] : item["quote_end"]] == item["quote"]


async def _check_ticket(query, hit):
    result = await query("ticket", question="Maple v2 报 E17 怎么处理？")
    assert result["status"] == "consistent" and result["answer"] == "复位"
    assert result["requested"] == {"collection": _SHELF}
    assert result["code"] == "E17" and set(result["required_tags"]) == set(_TAGS)
    (row,) = result["citations"]
    assert row["evidence_id"] == hit["id"]
    assert hit["text"][row["code_start"] : row["code_end"]] == "E17"
    assert hit["text"][row["quote_start"] : row["quote_end"]] == "处理办法: 复位"

    other = await query("ticket", question="Willow v2 报 E17 怎么处理？", required_tags=_TAGS)
    assert other["requested"] == {"collection": _SHELF, "required_tags": _TAGS}
    assert other["status"] == "insufficient" and other["reason"] == "ambiguous_tags"
    assert other["answer"] == "" and other["citations"] == []
