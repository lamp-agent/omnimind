"""Keep the placement fixtures, negative controls and metric independent of the locator."""

from collections import Counter
from contextlib import closing

import pytest

from benchmarks import regions


def test_protocol_and_overlap():
    data = regions._manifest()
    assert regions._digest(data) == regions.DIGEST
    assert Counter(c["kind"] for c in data["cases"]) == {
        "native_pdf": 16,
        "scanned_pdf": 4,
        "screenshot": 4,
    }
    assert {c["rotation"] for c in data["cases"]} == {0, 90, 180, 270}
    assert all(len(c["rows"]) == 3 for c in data["cases"])
    assert regions._iou((0, 0, 1, 1), (0, 0, 1, 1)) == 1
    assert regions._iou((0, 0, 1, 1), (1, 1, 2, 2)) == 0
    assert regions._iou((0, 0, 2, 2), (1, 1, 3, 3)) == pytest.approx(1 / 7)


def test_checksum_runs_before_ocr(monkeypatch):
    monkeypatch.setattr(regions, "DIGEST", "stale")
    with pytest.raises(ValueError, match="checksum"):
        regions.evaluate(ocr=True)


def test_scoring_real_native_page(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    data = regions._manifest()
    case = data["cases"][0]
    path = tmp_path / "sample.pdf"
    regions._draw(path, case)
    with closing(regions.KnowledgeBase(tmp_path / "library")) as kb:
        doc = kb.ingest(regions.WRITER, path, "manuals")
        [hit] = kb.segments(regions.READER, doc["id"])
        counts = Counter()
        regions._score(kb, hit, case, data, counts)
        assert counts["targets"] == counts["iou50_hits"] == 3
        assert counts["controls"] == 3 and counts["false_locations"] == 0
        assert counts["iou"] > counts["whole_preview_iou"]
