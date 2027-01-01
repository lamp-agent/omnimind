"""Exercise live PDF extraction, the field reader and the public ticket workflow."""

from __future__ import annotations

import io
from contextlib import closing

import httpx
import pytest
from PIL import Image
from reportlab.pdfbase import cidfonts, pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from benchmarks import pdf_tables as benchmark
from omnimind import pdf_tables
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
from omnimind.regions import RegionRequest, locate_regions
from omnimind.server import create_app
from omnimind.ticket import TicketRequest, resolve_ticket
from omnimind.types import Principal

EDITOR = Principal("local", frozenset({"*"}), True)
READER = Principal("local", frozenset({"manuals"}))
TAGS = ["Model-X", "v2"]


@pytest.fixture
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "library"))
    with closing(KnowledgeBase(tmp_path / "library")) as library:
        yield library


def _publish(kb, case, filename="manual.pdf", tags=None, collection="manuals"):
    case = benchmark.embedded_cjk(case)
    path = kb.root.parent / filename
    benchmark._draw(path, case)
    doc = kb.ingest(EDITOR, path, collection, tags=tags or TAGS)
    [hit] = kb.segments(EDITOR, doc["id"])
    return hit


def _ticket(kb, code="E17", field="Remedy"):
    return resolve_ticket(
        kb, READER, TicketRequest(question=f"Model-X v2 {code} 怎么处理？", field=field)
    )


def _check(kb, hit, code="E17", field="Remedy", **kwargs):
    return review_evidence(
        kb,
        READER,
        ReviewRequest(
            evidence_ids=[hit["id"]], code=code, field=field, required_tags=TAGS, **kwargs
        ),
    )


def test_receipt_has_three_exact_slices_and_same_preview_quads(kb):
    case = benchmark._case("en", "column", (3, 1, 2, 0))
    hit = _publish(kb, case)
    assert "E17\nE170\nE17-2" in hit["text"]
    result = _check(kb, hit, code="e17-2", expected="Restart")
    assert result["status"] == "mismatch"
    [citation] = result["citations"]
    assert citation["value"] == "Check cable" and citation["code"] == "E17-2"
    assert citation["version"] == 1 and citation["page"] == 1
    assert benchmark._cited(hit, case["queries"][2], "Remedy", citation)
    table = citation["table"]
    for start, expected, quad in (
        (citation["quote_start"], "Check cable", table["value_quad"]),
        (citation["code_start"], "E17-2", table["code_quad"]),
        (table["header"]["quote_start"], "Remedy", table["header"]["quad"]),
    ):
        request = RegionRequest(quote=expected, quote_start=start, quote_end=start + len(expected))
        [region] = locate_regions(kb, READER, hit["id"], request)["regions"]
        assert region["source"] == "native" and region["quad"] == quad


@pytest.mark.parametrize("order", ["row", "column"])
def test_chinese_native_table_with_compact_cjk_cells(kb, order):
    _publish(kb, benchmark._case("zh", order, (0, 1, 2)))
    answer = _ticket(kb, field=None)
    assert answer["answer"] == "复位" and answer["status"] == "consistent"
    assert answer["citations"][0]["table"]["header"]["quote"] == "处理办法"
    assert _ticket(kb, code="E170", field=None)["answer"] == "重启"

    key = answer["citations"][0]["evidence_id"]
    for ids in (None, [key]):
        chat = kb.answer(READER, "Model-X v2 报 E17，怎么处理？", context_ids=ids)
        assert chat["grounded"] and chat["answer"] == "复位 [1]"
        [page] = chat["citations"]
        assert page["id"] == key and page["page"] == 1
        assert [s["quote"] for s in chat["supports"]] == ["E17", "复位"]
        for span in chat["supports"]:
            assert page["text"][span["start"] : span["end"]] == span["quote"]


def test_unembedded_font_never_confirms_a_blank_field(kb):
    # PDFium can still extract Unicode codes when the host cannot render any CJK.
    pdfmetrics.registerFont(cidfonts.UnicodeCIDFont("STSong-Light"))
    path = kb.root.parent / "unembedded.pdf"
    benchmark._draw(path, benchmark._case("zh", "row", (0, 1, 2)))
    doc = kb.ingest(EDITOR, path, "manuals", tags=TAGS)
    [hit] = kb.segments(EDITOR, doc["id"])
    result = _ticket(kb, field=None)
    with Image.open(io.BytesIO(kb.preview(READER, hit["id"]))) as image:
        # Only the two CJK characters of the expected remedy, excluding the ASCII code.
        box = (180, 74, 238, 106)
        bounds = tuple(
            int(x * image.size[i % 2] / benchmark.SIZE[i % 2]) for i, x in enumerate(box)
        )
        low, high = image.crop(bounds).convert("L").getextrema()
    if low == high:
        assert result["status"] == "insufficient" and not result["answer"]
    elif result["answer"]:
        assert result["answer"] == "复位" and result["status"] == "consistent"


@pytest.mark.parametrize("control", benchmark._NEGATIVES)
def test_uncertain_layout_never_supplies_a_neighbor(kb, control):
    hit = _publish(kb, benchmark._case("en", "row", (0, 1, 2), control))
    result = _check(kb, hit)
    assert result["status"] == "insufficient"
    assert not result["citations"] and result["missing_ids"] == [hit["id"]]


def test_conflicts_and_empty_fields_stop_ticket_answer(kb):
    first = _publish(kb, benchmark._case("en", "row", (0, 1, 2)))
    assert _ticket(kb)["answer"] == "Reset"
    other = benchmark._case("en", "column", (1, 0))
    other["cells"] = [
        (x, y, "Wait" if value == "Reset" else value) for x, y, value in other["cells"]
    ]
    second = _publish(kb, other, filename="quick.pdf")
    result = _ticket(kb)
    assert result["answer"] == "" and result["status"] == "conflict"
    assert {c["evidence_id"] for c in result["citations"]} == {first["id"], second["id"]}
    empty = _publish(
        kb, benchmark._case("en", "row", (0, 1, 2), "empty_cell"), filename="quick.pdf"
    )
    result = _ticket(kb)
    assert result["answer"] == "" and result["status"] == "insufficient"
    assert result["missing_ids"] == [empty["id"]]
    with pytest.raises(KeyError):
        _check(kb, second)
    assert pdf_tables.pdf_table_field(kb, READER, second, code="E17", field="Remedy") is None


def test_no_silent_seek_into_a_second_page_or_a_cut_page(kb, tmp_path):
    path = tmp_path / "split.pdf"
    canvas = Canvas(str(path), pagesize=(720, 800), invariant=1)
    canvas.drawString(20, 760, "Code")
    canvas.drawString(300, 760, "Remedy")
    canvas.showPage()
    canvas.drawString(20, 716, "E17")
    canvas.drawString(300, 716, "Reset")
    canvas.showPage()
    canvas.drawString(20, 760, "Code")
    canvas.drawString(300, 760, "Remedy")
    canvas.drawString(20, 716, "E17")
    canvas.drawString(300, 716, "Reset")
    canvas.setFont("Helvetica", 8)
    for i in range(32):
        canvas.drawString(20, 660 - i * 18, "Additional instructions " * 4)
    canvas.showPage()
    canvas.save()
    doc = kb.ingest(EDITOR, path, "manuals", tags=TAGS)
    hits = kb.segments(READER, doc["id"])
    assert len(hits) > 3 and {h["page"] for h in hits} == {1, 2, 3}
    for hit in hits:
        assert _check(kb, hit)["status"] == "insufficient"


def test_aligned_numeric_identifier_and_centered_field(kb, tmp_path):
    path = tmp_path / "centered.pdf"
    canvas = Canvas(str(path), pagesize=(540, 290), invariant=1)
    canvas.setFont("Helvetica", 15)
    for index, (key, text) in enumerate(
        [("Error code", "Next step"), ("0217", "Open case"), ("217", "Close")]
    ):
        y = 250 - index * 32
        canvas.drawRightString(154, y, key)
        canvas.drawCentredString(360, y, text)
    canvas.showPage()
    canvas.save()
    doc = kb.ingest(EDITOR, path, "manuals", tags=TAGS)
    [hit] = kb.segments(READER, doc["id"])
    result = _check(kb, hit, code="0217", field="Next step")
    [citation] = result["citations"]
    assert citation["code"] == "0217" and citation["value"] == "Open case"
    assert citation["table"]["header"]["quote"] == "Next step"


@pytest.mark.parametrize(
    ("old", "new"), [("Reset", "N/A"), ("E170", "e17-2"), ("Remedy", "Remedy details")]
)
def test_placeholders_duplicate_other_keys_and_substring_headers_rejected(kb, old, new):
    case = benchmark._case("en", "row", (0, 1, 2))
    case["cells"] = [(x, y, new if text == old else text) for x, y, text in case["cells"]]
    result = _check(kb, _publish(kb, case))
    assert result["status"] == "insufficient" and not result["citations"]


def test_inconsistent_stored_page_dimensions_rejected(kb, monkeypatch):
    hit = _publish(kb, benchmark._case("en", "row", (0, 1, 2)))
    hit["meta"]["width_pt"] *= 2
    monkeypatch.setattr(kb, "evidence", lambda *args: hit)
    assert pdf_tables.pdf_table_field(kb, READER, hit, code="E17", field="Remedy") is None


def test_rotation_of_individual_text_run_rejected(kb, tmp_path):
    path = tmp_path / "tilted.pdf"
    canvas = Canvas(str(path), pagesize=(400, 250), invariant=1)
    canvas.drawString(20, 150, "Code")
    canvas.drawString(210, 150, "Remedy")
    canvas.drawString(20, 125, "E17")
    canvas.translate(210, 125)
    canvas.rotate(0.5)
    canvas.drawString(0, 0, "Reset")
    canvas.showPage()
    canvas.save()
    doc = kb.ingest(EDITOR, path, "manuals", tags=TAGS)
    [hit] = kb.segments(READER, doc["id"])
    assert _check(kb, hit)["status"] == "insufficient"


def test_strict_cap_and_scoping_applied_before_opening_original(kb, monkeypatch):
    hit = _publish(kb, benchmark._case("en", "row", (0, 1)))
    monkeypatch.setattr(kb, "content", lambda *args: pytest.fail("Unnecessary content read"))
    assert _check(kb, hit, field="remedy")["status"] == "insufficient"
    assert _check(kb, hit, code="E1")["status"] == "insufficient"
    assert _check(kb, hit, code=None)["status"] == "insufficient"
    for denied in [
        Principal("other", frozenset({"*"})),
        Principal("local", frozenset({"internal"})),
    ]:
        with pytest.raises(KeyError):
            pdf_tables.pdf_table_field(kb, denied, hit, code="E17", field="Remedy")
    monkeypatch.setattr(pdf_tables, "_MAX_BYTES", 64)
    assert _check(kb, hit)["status"] == "insufficient"


@pytest.mark.parametrize("event", ["deleted", "changed", "during"])
def test_changed_source_cannot_authorize_an_answer(kb, monkeypatch, event):
    hit = _publish(kb, benchmark._case("en", "row", (0, 1, 2)))
    original = kb.content(READER, hit["document_id"])
    if event == "deleted":
        original.unlink()
    elif event == "changed":
        # Identical length and visible page. Only the object digest changes.
        data = original.read_bytes()
        original.write_bytes(data[:-1] + b" ")
    else:
        original_regions = pdf_tables._pdf_regions

        def change(*args, **kwargs):
            value = original_regions(*args, **kwargs)
            original.write_bytes(b"Retired")
            return value

        monkeypatch.setattr(pdf_tables, "_pdf_regions", change)
    result = _ticket(kb)
    assert result["answer"] == "" and result["reason"] == "missing_field"
    assert not result["citations"]


@pytest.mark.asyncio
async def test_http_lookup_review_and_ticket_reach_same_revision(kb):
    visible = _publish(kb, benchmark._case("en", "column", (0, 1, 2)))
    _publish(kb, benchmark._case("en", "row", (0, 1)), filename="old.pdf", tags=["Model-X", "v1"])
    _publish(kb, benchmark._case("en", "row", (0, 1)), filename="hidden.pdf", collection="internal")
    filters = dict(collection="manuals", required_tags=TAGS)
    exact = lookup(kb, READER, LookupRequest(code="E17", **filters))
    [found] = exact["hits"]
    assert found["evidence_id"] == visible["id"]
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 5271))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        request = dict(code="E17", field="Remedy", expected="Reset", **filters)
        review = await client.post(
            "/api/review", json=dict(evidence_ids=[found["evidence_id"]], **request)
        )
        assert review.status_code == 200 and review.json()["status"] == "matched"
        ticket = await client.post(
            "/api/ticket", json=dict(question="What should I do?", **request)
        )
        assert ticket.status_code == 200 and ticket.json()["answer"] == "Reset"
        [citation] = ticket.json()["citations"]
        assert citation["evidence_id"] == visible["id"]
        header = citation["table"]["header"]
        assert header["quote"] == "Remedy"
        result = await client.post(
            "/api/evidence/" + visible["id"] + "/regions",
            json={k: header[k] for k in ("quote", "quote_start", "quote_end")},
        )
        assert result.status_code == 200
        assert result.json()["regions"][0]["quad"] == header["quad"]


def _scoped_page(kb, tags, headings, rows, *, lang="en", order="row"):
    case = benchmark._case(lang, order, (0, 1))
    cells = [
        (22 + j * 165, 255 - i * 33, text)
        for i, row in enumerate([headings, *rows])
        for j, text in enumerate(row)
    ]
    if order == "column":
        cells.sort(key=lambda cell: cell[0])
    hit = _publish(kb, {**case, "cells": cells}, tags=tags)
    return hit


def _scoped_review(kb, hit, tags, field="Remedy"):
    return review_evidence(
        kb,
        READER,
        ReviewRequest(evidence_ids=[hit["id"]], code="XR9", field=field, required_tags=tags),
    )


def _scoped_ticket(kb, tags, field="Remedy"):
    return resolve_ticket(
        kb,
        READER,
        TicketRequest(question="XR9?", code="XR9", required_tags=tags, field=field),
    )


@pytest.mark.parametrize(
    ("headings", "values"),
    [
        (["Model", "Firmware"], ["Kestrel", "v3"]),
        (["Model", "Firmware"], ["Perch", "v3"]),
        (["Model", "Firmware"], ["Kestrel", "v4"]),
        (["Model"], ["Kestrel"]),
        (["Firmware version"], ["v3"]),
        (["Firmware range"], ["v3-v5"]),
        (["FW", "Version"], ["v4", "v4"]),
        (["Model", "Product"], ["Perch", "Perch"]),
    ],
)
def test_page_tags_do_not_override_inapplicable_or_ambiguous_rows(kb, headings, values):
    hit = _scoped_page(
        kb,
        ["Perch", "Kestrel", "v4"],
        [*headings, "Code", "Remedy"],
        [[*values, "XR9", "Reset"]],
    )
    tags = ["Perch", "v4"]
    check = _scoped_review(kb, hit, tags)
    assert check["status"] == "insufficient" and not check["citations"]
    assert _scoped_ticket(kb, tags)["answer"] == ""


@pytest.mark.parametrize(("lang", "order"), [("en", "row"), ("en", "column"), ("zh", "column")])
def test_scope_selects_exactly_one_printed_row_with_citable_evidence(kb, lang, order):
    en = lang == "en"
    headers = (
        ["Model", "Firmware", "Code", "Remedy"]
        if en
        else ["型号", "固件版本", "故障码", "处理办法"]
    )
    rows = [
        ["Perch", "v3", "XR9", "Reset" if en else "复位"],
        ["Kestrel", "v4", "XR9", "Wait" if en else "等待"],
        ["Perch", "v4", "xr9", "Close" if en else "关闭"],
    ]
    hit = _scoped_page(kb, ["Perch", "Kestrel", "v3", "v4"], headers, rows, lang=lang, order=order)
    tags = ["Perch", "v4"]
    result = _scoped_review(kb, hit, tags, headers[-1])
    assert result["status"] == "consistent"
    [citation] = result["citations"]
    assert citation["code"] == "xr9" and citation["value"] == rows[-1][-1]
    assert _scoped_ticket(kb, tags, headers[-1])["answer"] == rows[-1][-1]
    for col, kind in enumerate(("model", "version")):
        record = citation["scope"][kind]
        assert record["value"] == record["quote"] == tags[col]
        assert record["header"]["quote"] == headers[col]
        assert abs(record["quad"][0][1] - citation["table"]["code_quad"][0][1]) < 0.025
        for part in [record, record["header"]]:
            request = RegionRequest(**{k: part[k] for k in ("quote", "quote_start", "quote_end")})
            [region] = locate_regions(kb, READER, hit["id"], request)["regions"]
            assert region["quad"] == part["quad"]
    assert _scoped_review(kb, hit, ["Kestrel", "v3"], headers[-1])["status"] == "insufficient"


@pytest.mark.parametrize(
    ("column", "other", "current", "kind"),
    [("Model", "Kestrel", "Perch", "model"), ("Firmware", "v3", "v4", "version")],
)
def test_one_scope_column_can_disambiguate_a_code(kb, column, other, current, kind):
    tags = ["Perch", "v4"]
    hit = _scoped_page(
        kb,
        [*tags, other],
        [column, "Code", "Remedy"],
        [[other, "XR9", "Wait"], [current, "XR9", "Stop"]],
    )
    result = _scoped_review(kb, hit, tags)
    [citation] = result["citations"]
    assert citation["value"] == "Stop" and set(citation["scope"]) == {kind}
    assert _scoped_ticket(kb, tags)["answer"] == "Stop"


@pytest.mark.parametrize("value", ["Wait", "Stop"])
def test_two_matching_scoped_rows_never_count_as_one(kb, value):
    tags = ["Perch", "v4"]
    hit = _scoped_page(
        kb,
        tags,
        ["Model", "Firmware", "Code", "Remedy"],
        [["Perch", "v4", "XR9", "Stop"], ["Perch", "v4", "xr9", value]],
    )
    assert _scoped_review(kb, hit, tags)["status"] == "insufficient"


def test_multiple_document_versions_require_printed_version(kb):
    tags = ["Perch", "v4"]
    hit = _scoped_page(kb, [*tags, "v3"], ["Model", "Code", "Remedy"], [["Perch", "XR9", "Wait"]])
    assert _scoped_review(kb, hit, tags)["status"] == "insufficient"
    assert _scoped_ticket(kb, tags)["answer"] == ""
    assert pdf_tables.pdf_table_field(kb, READER, hit, code="XR9", field="Remedy") is None


def test_unreported_model_cannot_override_catalog_tags(kb):
    hit = _scoped_page(
        kb, ["Perch", "v4"], ["Model", "Code", "Remedy"], [["Kestrel", "XR9", "Wait"]]
    )
    assert _scoped_review(kb, hit, None)["status"] == "insufficient"
    assert (
        pdf_tables.pdf_table_field(
            kb, READER, hit, code="XR9", field="Remedy", required_tags=["Kestrel", "v4"]
        )
        is None
    )


def test_request_with_only_a_version_cannot_choose_between_printed_models(kb):
    hit = _scoped_page(
        kb,
        ["Perch", "Kestrel", "v4"],
        ["Model", "Code", "Remedy"],
        [["Perch", "XR9", "Reset"], ["Kestrel", "XR8", "Wait"]],
    )
    assert _scoped_review(kb, hit, ["v4"])["status"] == "insufficient"
    assert _scoped_review(kb, hit, ["Perch", "v4"])["status"] == "consistent"


@pytest.mark.parametrize(("column", "entry"), [("Firmware", "v3-v5"), ("Model", "Perch/Kestrel")])
def test_a_list_or_range_is_not_a_single_scope_even_when_tagged(kb, column, entry):
    tags = [entry]
    hit = _scoped_page(kb, tags, [column, "Code", "Remedy"], [[entry, "XR9", "Reset"]])
    assert _scoped_review(kb, hit, tags)["status"] == "insufficient"


def test_matching_scoped_key_repeated_in_a_note_is_ambiguous(kb):
    tags = ["Perch", "v4"]
    hit = _scoped_page(
        kb,
        tags,
        ["Model", "Code", "Remedy", "Notes"],
        [["Perch", "XR9", "Reset", "See XR9"]],
    )
    assert _scoped_review(kb, hit, tags)["status"] == "insufficient"


@pytest.mark.asyncio
async def test_http_review_and_ticket_preserve_the_scoped_row(kb):
    hit = _scoped_page(
        kb,
        ["Perch", "v3", "v4"],
        ["Firmware", "Remedy", "Code", "Model"],
        [["v3", "Reset", "XR9", "Perch"], ["v4", "Wait", "XR9", "Perch"]],
        order="column",
    )
    body = dict(code="XR9", field="Remedy", required_tags=["Perch", "v4"])
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 5271))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        check = await client.post(
            "/api/review", json={**body, "evidence_ids": [hit["id"]], "expected": "Wait"}
        )
        ticket = await client.post("/api/ticket", json={**body, "question": "What should I do?"})
        assert check.status_code == ticket.status_code == 200
        assert check.json()["status"] == "matched" and ticket.json()["answer"] == "Wait"
        [citation] = check.json()["citations"]
        assert ticket.json()["citations"][0]["scope"] == citation["scope"]
        version = citation["scope"]["version"]
        assert version["value"] == "v4" and version["header"]["quote"] == "Firmware"
        assert version["quote_start"] == hit["text"].index("v4")
        assert citation["code_start"] == hit["text"].rindex("XR9")


def test_frozen_table_tasks_and_token_baseline(monkeypatch):
    data = benchmark._manifest()
    assert benchmark._digest(data) == benchmark.DIGEST
    assert sum(1 for c in data["cases"] if c["control"]) == 48
    assert sum(len(c["queries"]) for c in data["cases"] if not c["control"]) == 48
    assert benchmark._tokens("Code Remedy\nE17 Reset", "e17", "Remedy") == "Reset"
    assert benchmark._tokens("Code Remedy\nE17 Reset\nE17 Check", "E17", "Remedy") is None
    assert benchmark._lines("Code: E17\nRemedy: Reset", "E17", "Remedy") == "Reset"
    monkeypatch.setattr(benchmark, "DIGEST", "stale")
    with pytest.raises(ValueError, match="checksum"):
        benchmark.evaluate()
