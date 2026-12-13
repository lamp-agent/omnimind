"""Exercise desk chat, MCP HTTP and signed LampOS tools against one temporary index."""

import hashlib
import io
import json

import httpx
import pytest
from reportlab.pdfgen.canvas import Canvas
from test_lampos import bridge as bridge
from test_mcp import live_service as live_service

from omnimind.core import KnowledgeBase
from omnimind.mcp_remote import Remote
from omnimind.mcp_server import _Evidence, _Search
from omnimind.types import Principal

PUBLIC = "published-manuals"


def _grant(subject, collections, *, write=False):
    return {
        "sha256": hashlib.sha256(subject.encode()).hexdigest(),
        "subject": subject,
        "tenant": "helpdesk",
        "collections": collections,
        "write": write,
    }


async def _upload(desk, collection, hour):
    stream = io.BytesIO()
    pdf = Canvas(stream)
    pdf.drawString(60, 720, f"Maple gallery opens at {hour}.")
    pdf.save()
    response = await desk.post(
        "/api/documents",
        data={"collection": collection, "source": "gallery-hours"},
        files={"file": ("hours.pdf", stream.getvalue(), "application/pdf")},
    )
    return response.raise_for_status().json()


@pytest.mark.asyncio
async def test_shared_pdf_revisions_and_independent_revocation(
    tmp_path, monkeypatch, bridge, live_service, request
):
    for key in ("VLM_URL", "ASR_MODEL", "ANSWER_URL", "ANSWER_READER", "RERANK_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "reader")
    editor = _grant("editor", [PUBLIC, "internal"], write=True)
    access = tmp_path / "access.json"
    access.write_text(json.dumps({"tokens": [editor, _grant("reader", [PUBLIC])]}), encoding="utf8")
    home = tmp_path / "library"
    origin = live_service(home, access)
    who = Principal("helpdesk", frozenset({PUBLIC}))
    question = "When does Maple gallery open?"
    query = {"query": question, "group_by": "page"}
    mcp = Remote(origin)
    request.addfinalizer(mcp.close)
    # Both real app instances open the same catalog before the first upload.
    async with (
        httpx.AsyncClient(
            base_url=origin, headers={"Authorization": "Bearer editor"}, trust_env=False
        ) as desk,
        bridge(KnowledgeBase(home)) as lamp,
    ):
        private = await _upload(desk, "internal", "08:00")
        segments = await desk.get(f"/api/documents/{private['id']}/segments")
        hidden = {"evidence_id": segments.raise_for_status().json()[0]["id"]}
        with pytest.raises(PermissionError):
            mcp.invoke(who, "kb_evidence", _Evidence(**hidden))
        assert (await lamp("evidence", hidden)).status_code == 422
        assert (await lamp("search", query, actor_id="colleague")).status_code == 403

        ids = []
        for version, hour in enumerate(("10:00", "11:00"), start=1):
            doc = await _upload(desk, PUBLIC, hour)
            reply = await desk.post("/api/answer", json={"query": question, "collection": PUBLIC})
            answer = reply.raise_for_status().json()
            assert answer["grounded"] and hour in answer["answer"]
            (citation,) = answer["citations"]
            (reader,) = mcp.invoke(who, "kb_search", _Search(**query))[1]["hits"]
            (agent,) = (await lamp("search", query)).raise_for_status().json()["hits"]
            assert citation["id"] == reader["id"] == agent["evidence_id"]
            for hit in (citation, reader, agent):
                assert hit["document_id"] == doc["id"] and hit["collection"] == PUBLIC
                assert hit["version"] == version and hit["page"] == 1 and hit["is_current"]
                assert hour in hit["text"]
            ids.append(citation["id"])

        previous, current = ids
        assert previous != current
        old = {"evidence_id": previous}
        for hit in (
            (await desk.get(f"/api/evidence/{previous}")).raise_for_status().json(),
            mcp.invoke(who, "kb_evidence", _Evidence(**old))[1],
            (await lamp("evidence", old)).raise_for_status().json()["evidence"],
        ):
            assert hit["version"] == 1 and "10:00" in hit["text"]
            assert hit["is_current"] is False and hit["retired_at"]

        # The same clients retry saved citations without reopening their sessions.
        access.write_text(json.dumps({"tokens": [editor]}), encoding="utf8")
        with pytest.raises(PermissionError):
            mcp.invoke(who, "kb_search", _Search(**query))
        for eid in ids:
            with pytest.raises(PermissionError):
                mcp.invoke(who, "kb_evidence", _Evidence(evidence_id=eid))
            assert (await lamp("evidence", {"evidence_id": eid})).status_code == 200

        policy = tmp_path / "bridge.json"
        grants = json.loads(policy.read_bytes())
        grants["grants"] = []
        policy.write_text(json.dumps(grants), encoding="utf8")
        assert (await lamp("search", query)).status_code == 403
        for eid in ids:
            assert (await lamp("evidence", {"evidence_id": eid})).status_code == 403
            assert (await desk.get(f"/api/evidence/{eid}")).status_code == 200
