"""Verify geometry against stored previews and the literal in a specific revision."""

from __future__ import annotations

import io
from contextlib import closing

import pytest
from PIL import Image
from pydantic import ValidationError
from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase import cidfonts, pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.enrich import Enricher
from omnimind.regions import RegionRequest, locate_regions
from omnimind.types import Principal

EDITOR = Principal("a", frozenset({"*"}), True)
READER = Principal("a", frozenset({"manuals"}))


@pytest.fixture
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    with closing(KnowledgeBase(tmp_path / "catalog")) as library:
        yield library


def _publish(kb, path):
    record = kb.ingest(EDITOR, path, "manuals")
    return kb.segments(READER, record["id"])


def _pdf(path, x=80):
    canvas = Canvas(str(path), pagesize=(320, 200), invariant=1)
    canvas.drawString(x, 95, "Replace filter")
    canvas.showPage()
    canvas.save()


def _table(path, rotation):
    content = io.BytesIO()
    canvas = Canvas(content, pagesize=(420, 280), invariant=1)
    canvas.setFont("Helvetica", 16)
    for index, y in enumerate((204, 102), 1):
        canvas.drawString(54, y, f"Model {index}")
        canvas.drawString(220, y, "E17")
    canvas.showPage()
    canvas.save()
    page = PdfReader(content).pages[0]
    page.cropbox.lower_left = (20, 15)
    page.cropbox.upper_right = (390, 255)
    page.rotate(rotation)
    writer = PdfWriter()
    writer.add_page(page)
    writer.write(path)


def _find(kb, hit, quote, offset=None):
    args = {} if offset is None else {"quote_start": offset, "quote_end": offset + len(quote)}
    response = locate_regions(kb, READER, hit["id"], RegionRequest(quote=quote, **args))
    assert {
        "evidence_id",
        "document_id",
        "version",
        "page",
        "is_current",
        "status",
        "regions",
    } == response.keys()
    assert response["evidence_id"] == hit["id"]
    for r in response["regions"]:
        assert r["quote"] == hit["text"][r["quote_start"] : r["quote_end"]]
        assert len(r["quad"]) == 4 and all(0 <= v <= 1 for xy in r["quad"] for v in xy)
    return response


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_duplicate_table_cells_with_offsets_and_page_rotation(kb, tmp_path, rotation):
    path = tmp_path / "report.pdf"
    _table(path, rotation)
    [hit] = _publish(kb, path)
    assert _find(kb, hit, "E17")["status"] == "ambiguous"
    line = next(line for line in hit["text"].splitlines() if "Model 2" in line)
    offset = hit["text"].index(line) + line.index("E17")
    result = _find(kb, hit, "E17", offset)
    [cell] = result["regions"]
    assert result["status"] == "located" and result["page"] == 1
    assert cell["source"] == "native" and cell["quote_start"] == offset
    (x0, y0), _, (x1, y1), _ = cell["quad"]
    x, y = (234 - 20) / 370, 1 - (108 - 15) / 240
    for _ in range(rotation // 90):
        x, y = 1 - y, x
    assert x0 < x < x1 and y0 < y < y1
    assert (x1 - x0) * (y1 - y0) < 0.01
    with Image.open(io.BytesIO(kb.preview(READER, hit["id"]))) as im:
        crop = im.crop((x0 * im.width, y0 * im.height, x1 * im.width, y1 * im.height))
        assert crop.convert("L").getextrema()[0] < 80
    cells = _find(kb, hit, line)["regions"]
    assert len(cells) == 2 and {c["quote"] for c in cells} == {"Model 2", "E17"}


def test_literal_in_later_segment_across_lines(kb, tmp_path):
    path = tmp_path / "pages.pdf"
    canvas = Canvas(str(path), pagesize=(630, 850), invariant=1)
    canvas.drawString(40, 300, "Previous page")
    canvas.showPage()
    canvas.setFont("Courier", 9)
    for i in range(54):
        canvas.drawString(40, 800 - 14 * i, f"Line {i:02d}" + " matched value" * 5)
    canvas.showPage()
    canvas.save()
    hits = _publish(kb, path)
    hit = hits[-2]
    assert hit["page"] == 2 and hit["meta"]["char_start"] > 0
    excerpt = hit["text"][93:605]
    assert len(excerpt) == 512
    result = _find(kb, hit, excerpt, 93)
    regions = result["regions"]
    assert len(regions) > 5
    assert "".join(r["quote"].replace(" ", "") for r in regions) == "".join(excerpt.split())
    assert 0.25 < regions[0]["quad"][0][1] < 0.65
    assert regions[0]["quad"][0][1] < regions[-1]["quad"][0][1]


def test_chinese_and_rotated_label(kb, tmp_path):
    pdfmetrics.registerFont(cidfonts.UnicodeCIDFont("STSong-Light"))
    path = tmp_path / "labels.pdf"
    canvas = Canvas(str(path), pagesize=(330, 240), invariant=1)
    canvas.setFont("STSong-Light", 18)
    canvas.drawString(44, 170, "故障码：高温警告")
    canvas.setFont("Helvetica", 16)
    canvas.translate(288, 58)
    canvas.rotate(90)
    canvas.drawString(0, 0, "Reset")
    canvas.showPage()
    canvas.save()
    [hit] = _publish(kb, path)
    with Image.open(io.BytesIO(kb.preview(READER, hit["id"]))) as im:
        row = im.crop((0, 0, int(im.width * 0.75), int(im.height * 0.4)))
        if row.convert("L").getextrema()[0] == 255:
            pytest.skip("The system PDF renderer has no CJK fallback font")
    [label] = _find(kb, hit, "高温警告")["regions"]
    assert 0.29 < label["quad"][0][0] < 0.40
    [label] = _find(kb, hit, "Reset")["regions"]
    (a, b), _, (c, d), _ = label["quad"]
    assert a > 0.80 and (d - b) > 2 * (c - a)


@pytest.mark.parametrize("visibility", ["invisible", "white", "occluded"])
def test_unprinted_text_has_no_precise_overlay(kb, tmp_path, visibility):
    path = tmp_path / "hidden.pdf"
    canvas = Canvas(str(path), pagesize=(300, 200), invariant=1)
    canvas.drawString(20, 120, "Visible")
    text = canvas.beginText(20, 60)
    if visibility == "invisible":
        text.setTextRenderMode(3)
    if visibility == "white":
        text.setFillColorRGB(1, 1, 1)
    text.textOut("Hidden")
    canvas.drawText(text)
    if visibility == "occluded":
        canvas.setFillColorRGB(1, 1, 1)
        canvas.rect(0, 0, 300, 95, fill=1, stroke=0)
    canvas.showPage()
    canvas.save()
    [hit] = _publish(kb, path)
    assert _find(kb, hit, "Visible")["status"] == "located"
    assert "Hidden" in hit["text"]
    assert _find(kb, hit, "Hidden")["status"] == "unavailable"
    assert _find(kb, hit, hit["text"])["regions"] == []


def test_plain_document_has_no_image_region(kb, tmp_path):
    path = tmp_path / "plain.txt"
    path.write_text("Example", encoding="utf8")
    [hit] = _publish(kb, path)
    assert _find(kb, hit, "Example")["status"] == "unavailable"


def test_wrong_offset_wrong_case_and_out_of_range_have_no_box(kb, tmp_path):
    path = tmp_path / "doc.pdf"
    _pdf(path)
    [hit] = _publish(kb, path)
    for quote, offset in (("filter", 0), ("FILTER", None), ("filter", 1 << 62), ("other", None)):
        result = _find(kb, hit, quote, offset)
        assert result["status"] == "unavailable" and result["regions"] == []


def test_historical_pdf_grant_and_preview_integrity(kb, tmp_path, monkeypatch):
    path = tmp_path / "doc.pdf"
    _pdf(path)
    [old] = _publish(kb, path)
    _pdf(path, x=190)
    [new] = _publish(kb, path)
    first = _find(kb, old, "filter")
    second = _find(kb, new, "filter")
    assert not first["is_current"] and second["is_current"]
    assert first["version"] == 1 and second["version"] == 2
    assert first["regions"][0]["quad"][0][0] < second["regions"][0]["quad"][0][0]
    # A modified original can have identical words in a different position.
    kb.content(READER, old["document_id"]).write_bytes(path.read_bytes())
    assert _find(kb, old, "filter")["status"] == "unavailable"
    monkeypatch.setattr(kb, "content", lambda *args: pytest.fail("Unauthorized file access"))
    for denied in (Principal("b", frozenset({"*"})), Principal("a", frozenset({"private"}))):
        with pytest.raises(KeyError):
            locate_regions(kb, denied, new["id"], RegionRequest(quote="filter"))


def _ocr(kb, monkeypatch, rows):
    monkeypatch.setenv("OMNIMIND_OCR", "1")
    enricher = Enricher()
    monkeypatch.setattr(enricher, "_read", lambda image: rows)
    enricher.url = "fixture"
    monkeypatch.setattr(enricher, "_describe", lambda image: "Generated caption: warning")
    kb.enricher = enricher


def _row(text, y):
    return {
        "text": text,
        "score": 0.95,
        "quad": [[0.1, y], [0.6, y + 0.01], [0.6, y + 0.08], [0.1, y + 0.07]],
    }


@pytest.mark.parametrize("mode", ["screenshot", "scan", "hybrid"])
def test_ocr_aligned_to_real_ingestion_offsets_and_not_caption(kb, tmp_path, monkeypatch, mode):
    rows = [_row("⚠️ 设备编号🟢E17", 0.2), _row("检查显示屏", 0.6)]
    if mode == "screenshot":
        path = tmp_path / "panel.png"
        Image.new("RGB", (300, 200), "white").save(path)
    else:
        path = tmp_path / "panel.pdf"
        canvas = Canvas(str(path), pagesize=(300, 200), invariant=1)
        if mode == "hybrid":
            canvas.drawString(44, 150, "Native label")
            rows.insert(0, _row("Native label", 0.1))
        canvas.rect(20, 20, 60, 60)
        canvas.showPage()
        canvas.save()
    _ocr(kb, monkeypatch, rows)
    [hit] = _publish(kb, path)
    result = _find(kb, hit, "E17\n检查", hit["text"].index("E17"))
    assert result["status"] == "located"
    assert [r["source"] for r in result["regions"]] == ["ocr", "ocr"]
    assert [r["quote"] for r in result["regions"]] == ["E17", "检查"]
    assert [r["quad"] for r in result["regions"]] == [row["quad"] for row in rows[-2:]]
    assert _find(kb, hit, "warning")["status"] == "unavailable"
    assert _find(kb, hit, "检查显示屏\nGenerated")["regions"] == []
    if mode == "hybrid":
        [native] = _find(kb, hit, "Native label")["regions"]
        assert native["source"] == "native"


def test_canonicalized_ocr_duplicates_remain_ambiguous(kb, tmp_path, monkeypatch):
    path = tmp_path / "panel.png"
    Image.new("RGB", (120, 80), "white").save(path)
    _ocr(kb, monkeypatch, [_row("Fault E17", 0.2), _row("Fault  e17", 0.6)])
    [hit] = _publish(kb, path)
    assert "e17" not in hit["text"]
    assert _find(kb, hit, "E17", 6)["status"] == "ambiguous"


def test_shorter_ocr_line_removed_at_ingestion_needs_explicit_anchor(kb, tmp_path, monkeypatch):
    path = tmp_path / "box.png"
    Image.new("RGB", (120, 80), "white").save(path)
    rows = [_row("Device: G210", 0.2), _row("G210", 0.6)]
    _ocr(kb, monkeypatch, rows)
    [hit] = _publish(kb, path)
    assert hit["text"].count("G210") == 1
    assert _find(kb, hit, "G210")["status"] == "ambiguous"
    [region] = _find(kb, hit, "G210", 8)["regions"]
    assert region["quad"] == rows[0]["quad"]


def test_duplicate_ocr_text_at_distinct_positions_is_ambiguous(kb, tmp_path, monkeypatch):
    path = tmp_path / "image.png"
    Image.new("RGB", (120, 80), "white").save(path)
    _ocr(kb, monkeypatch, [_row("E17", 0.2), _row("E17", 0.6)])
    [hit] = _publish(kb, path)
    assert hit["text"].count("E17") == 1
    result = _find(kb, hit, "E17", 0)
    assert result["status"] == "ambiguous" and not result["regions"]


@pytest.mark.parametrize(
    "change",
    [
        {"score": 0.42},
        {"quad": [[0, 0], [2, 0], [1, 1], [0, 1]]},
        {"quad": [[0, 0], [1, 1], [1, 0], [0, 1]]},
        {"quad": [[0, 0], [1, 0], [1, 0], [0, 0]]},
    ],
)
def test_invalid_ocr_metadata_yields_no_partial_highlight(kb, tmp_path, monkeypatch, change):
    path = tmp_path / "label.png"
    Image.new("RGB", (80, 60), "white").save(path)
    _ocr(kb, monkeypatch, [_row("Panel", 0.2), {**_row("Needs help", 0.5), **change}])
    [hit] = _publish(kb, path)
    assert _find(kb, hit, "Panel\nNeeds")["regions"] == []


@pytest.mark.parametrize(
    "args",
    [
        {"quote": ""},
        {"quote": "\n  "},
        {"quote": "x" * 513},
        {"quote": "x", "quote_start": 0},
        {"quote": "x", "quote_end": 1},
        {"quote": "x", "quote_start": -1, "quote_end": 1},
        {"quote": "图", "quote_start": 0, "quote_end": 3},
        {"quote": "x", "quote_start": False, "quote_end": 1},
        {"quote": "label", "page": 2},
        {"quote": "x", "tenant": "a"},
    ],
)
def test_invalid_request(args):
    with pytest.raises(ValidationError):
        RegionRequest(**args)
