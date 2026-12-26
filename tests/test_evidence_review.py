"""Public lookup and review contracts with real document boundaries and access scopes."""

from __future__ import annotations

import json
from contextlib import closing

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError
from typer.testing import CliRunner

from benchmarks.synthetic import _pdf
from omnimind import cli, perception
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
from omnimind.server import create_app
from omnimind.types import Principal

EDITOR = Principal("local", frozenset({"*"}), True)
READER = Principal("local", frozenset({"manuals"}))
OTHER = Principal("other", frozenset({"*"}), True)


@pytest.fixture
def library(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "library"))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.delenv("OMNIMIND_AGENT_MEDIA_REVIEW", raising=False)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        yield kb


def publish(kb, name, text, *, who=EDITOR, collection="manuals", version="v2"):
    path = kb.root.parent / (name + ".txt")
    path.write_text(text, encoding="utf8", newline="\n")
    doc = kb.ingest(who, path, collection, tags=["Model-X", version])
    return kb.segments(who, doc["id"])[0]["id"]


def check(kb, *ids, **options):
    return review_evidence(
        kb, READER, ReviewRequest(evidence_ids=list(ids), field="处理", **options)
    )


def test_literal_code_and_scope(library):
    kb = library
    other = publish(kb, "elsewhere", "E17", who=OTHER)
    private = publish(kb, "private", "E17", collection="internal")
    new = publish(kb, "new", "E17", version="v3")
    main = publish(kb, "main", "手册" * 240 + "编号e17警告\n处理: 打开帮助页")
    publish(kb, "near", "E170 AE17 E17-2 X/E17 E17.0 ABC_E17 E17/A")
    item = LookupRequest(code="E17", required_tags=["Model-X", "v2"])
    result = lookup(kb, READER, item)
    [hit] = result["hits"]
    assert not result["truncated"]
    assert hit["evidence_id"] == main
    assert hit["match_source"] == "native"
    assert "e17" in hit["quote"] and len(hit["quote"]) == 320
    assert not {"source", "meta", "tags"} & set(hit)
    assert kb.evidence(READER, main)["text"][hit["quote_start"] : hit["quote_end"]] == hit["quote"]
    assert lookup(kb, READER, LookupRequest(code="E17", limit=1))["truncated"]
    assert not lookup(kb, READER, LookupRequest(code="E17", required_tags=["V2"]))["hits"]
    with pytest.raises(PermissionError):
        lookup(kb, READER, LookupRequest(code="E17", collection="internal"))
    for unknown in (private, other, new, "missing"):
        with pytest.raises(KeyError):
            check(kb, main, unknown, required_tags=["v2"])
    publish(kb, "main", "E170\n处理: 复位")
    assert not kb.evidence(READER, main)["is_current"]
    assert lookup(kb, READER, item) == {"hits": [], "truncated": False}
    with pytest.raises(KeyError):
        check(kb, main)


def test_separators_candidate_budget_and_overlaps(library, monkeypatch):
    kb = library
    main = publish(kb, "label", "SKU-7_a.3/X。")
    assert lookup(kb, READER, LookupRequest(code="sku-7_A.3/x"))["hits"][0]["evidence_id"] == main
    publish(kb, "partial", "SKU.7_a.3/X")
    monkeypatch.setattr("omnimind.evidence_review._CANDIDATES", 1)
    assert lookup(kb, READER, LookupRequest(code="SKU-7_a.3/X")) == {"hits": [], "truncated": True}
    publish(kb, "right", "文" * 997 + "E170继续")
    publish(kb, "left", "文" * 878 + "X-E17继续" + "文" * 200)
    monkeypatch.setattr("omnimind.evidence_review._CANDIDATES", 20)
    assert not lookup(kb, READER, LookupRequest(code="E17"))["hits"]


def test_derived_text_can_locate_but_not_confirm_a_field(library):
    kb = library

    class Describer:
        def enrich(self, segments):
            for s in segments:
                s.text += "\nCaption E17\n处理: 取消"
            return segments

    kb.enricher = Describer()
    path = kb.root.parent / "guide.pdf"
    _pdf(path, ["Instructions"])
    kb.ingest(EDITOR, path, "manuals")
    [hit] = lookup(kb, READER, LookupRequest(code="E17"))["hits"]
    assert hit["match_source"] == "derived"
    assert check(kb, hit["evidence_id"], expected="取消")["status"] == "insufficient"


def test_line_values_and_incomplete_fields(library):
    kb = library
    a = publish(kb, "a", "E17\n处理： 打开帮助页\n处理=打开帮助页")
    b = publish(kb, "b", "处理 : 打开帮助页")
    c = publish(kb, "c", "处理: 复位")
    prop = {"expected": "打开帮助页"}
    matched = check(kb, a, b, **prop)
    assert matched["status"] == "matched"
    assert [h["quote"] for h in matched["citations"]] == ["处理： 打开帮助页", "处理 : 打开帮助页"]
    assert check(kb, a, b)["status"] == "consistent"
    assert check(kb, c, **prop)["status"] == "mismatch"
    assert check(kb, a, c, **prop)["status"] == "conflict"
    assert check(kb, publish(kb, "multi", "处理: 取消\n处理=继续"))["status"] == "conflict"
    for n, body in enumerate(
        ("请处理: 继续", "处理:", "处理==继续", "处理: " + "长" * 161, "处理: 打开帮助页\n处理:")
    ):
        bad = publish(kb, "bad" + str(n), body)
        report = check(kb, a, bad, **prop)
        assert report["status"] == "insufficient" and report["missing_ids"] == [bad]


def test_pdf_pages_and_subtitles_have_independent_last_lines(library):
    kb = library
    pdf = kb.root.parent / "service.pdf"
    _pdf(pdf, ["Remedy: Reset", "Remedy: Cancel"])
    doc = kb.ingest(EDITOR, pdf, "manuals")
    ids = [h["id"] for h in kb.segments(READER, doc["id"])]
    result = review_evidence(kb, READER, ReviewRequest(evidence_ids=ids, field="Remedy"))
    assert result["status"] == "conflict"
    assert [c["page"] for c in result["citations"]] == [1, 2]
    sub = kb.root.parent / "guide.srt"
    sub.write_text(
        "1\n00:00:01,000 --> 00:00:02,000\n处理: 重置\n\n2\n00:00:04,000 --> 00:00:06,000\n处理: 取消",
        encoding="utf8",
    )
    doc = kb.ingest(EDITOR, sub, "manuals")
    ids = [h["id"] for h in kb.segments(READER, doc["id"])]
    assert check(kb, *ids)["status"] == "conflict"


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"field": " "},
        {"field": "处理:"},
        {"field": "处理", "expected": "x\n"},
        {"field": "x", "question": "q"},
        {"question": "q", "expected": "blue"},
        {"field": "x", "required_tags": ["v2", "v2"]},
        {"field": "x", "agent": False},
        {"field": "x", "evidence_ids": ["a", "a"]},
        {"field": "x", "evidence_ids": []},
    ],
)
def test_bad_selections(params):
    with pytest.raises(ValidationError):
        ReviewRequest(**{"evidence_ids": ["a"], **params})


@pytest.mark.asyncio
async def test_http_and_cli(library, monkeypatch):
    kb = library
    code = publish(kb, "support", "E17\n处理: 取消")
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 5010))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        for bad in ("E17 ", "E", "..", "XY OR X", "*", "X--7"):
            assert (await client.post("/api/lookup", json={"code": bad})).status_code == 422
        got = await client.post(
            "/api/lookup", json={"code": "E17", "required_tags": ["Model-X", "v2"]}
        )
        assert got.json()["hits"][0]["evidence_id"] == code
        body = {"field": "处理", "evidence_ids": [code]}
        assert (await client.post("/api/review", json=body)).json()["status"] == "consistent"
        missing = await client.post("/api/review", json={**body, "required_tags": ["v3"]})
        assert missing.status_code == 404 and code not in missing.text
    monkeypatch.setattr(cli, "_kb", lambda: pytest.fail("unnecessary model initialization"))
    runner = CliRunner()
    found = runner.invoke(
        cli.app, ["lookup", "E17", "-c", "manuals", "--tag", "v2", "--tag", "Model-X"]
    )
    assert found.exit_code == 0, found.output
    assert json.loads(found.stdout) == got.json()
    result = runner.invoke(cli.app, ["review", code, "--field", "处理", "--expected", "取消"])
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["status"] == "matched"


def test_review_requires_actual_current_media_and_valid_references(library, monkeypatch):
    kb = library
    image = kb.root.parent / "display.png"

    def replace(color):
        Image.new("RGB", (36, 28), color).save(image)
        doc = kb.ingest(EDITOR, image, "manuals")
        return kb.segments(READER, doc["id"])[0]["id"]

    eid = replace("blue")
    assert check(kb, eid)["status"] == "insufficient"
    request = ReviewRequest(evidence_ids=[eid], question="面板颜色？")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "fixture")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "http://127.0.0.1:17800/v1/chat/completions")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
    calls = []

    def review():
        return review_evidence(kb, READER, request, agent=True)

    def provider(cfg, content, **options):
        assert any(p["type"] == "image_url" for p in content)
        calls.append(1)
        if len(calls) == 3:
            replace("red")
        return json.dumps(
            {"claims": [{"text": "蓝色", "refs": ["m9" if len(calls) == 1 else "m1"]}]}
        )

    monkeypatch.setattr(perception, "_post", provider)
    with pytest.raises(PermissionError):
        review()
    assert calls == []
    monkeypatch.setenv("OMNIMIND_AGENT_MEDIA_REVIEW", "1")
    assert review()["status"] == "insufficient"
    response = review()
    assert response["status"] == "observed" and "蓝色" in response["answer"]
    [citation] = response["citations"]
    assert citation["evidence_id"] == eid and citation["reviewed"]
    with pytest.raises(KeyError):
        review()
    with pytest.raises(KeyError):
        review()
    assert len(calls) == 3
