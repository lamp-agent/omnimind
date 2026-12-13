"""Exercise PDF indexing with real documents and a deterministic, tiny encoder."""

import json
import struct

import numpy as np
import pytest
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.page_index import build_page_index, join_page
from omnimind.types import Principal

OWNER = Principal("gallery", frozenset({"*"}), True)
WRITER = Principal("gallery", frozenset({"hall"}), True)
VIEWER = Principal("gallery", frozenset({"hall"}))
OTHER = Principal("other", frozenset({"hall"}), True)


class Encoder:
    name = "page-fixture"

    def __init__(self):
        self.calls = []

    def encode(self, segments):
        self.calls.extend(segments)
        return np.array(
            [[1, 0] if s.modality == "image" else [0, 1] for s in segments],
            dtype=">f8",
        )


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for key in ("ASR_MODEL", "OCR", "VLM_URL", "VLM_MODEL", "RERANK_MODEL", "ANN"):
        monkeypatch.delenv("OMNIMIND_" + key, raising=False)
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    return KnowledgeBase(tmp_path / "store", encoder=Encoder())


def pdf(kb, tmp_path, *pages, who=OWNER, collection="hall"):
    path = tmp_path / "guide.pdf"
    doc = Canvas(str(path))
    for page in pages:
        doc.setFont("Helvetica", 9)
        for i, line in enumerate(page.splitlines()):
            doc.drawString(40, 790 - i * 12, line)
        doc.showPage()
    doc.save()
    return kb.ingest(who, path, collection)["id"]


def entries(kb):
    with kb.connection() as db:
        return db.execute(
            """SELECT c.id,c.doc,c.page,p.encoder,p.image,p.body
            FROM page_vectors p JOIN chunks c ON p.seq=c.seq ORDER BY c.seq"""
        ).fetchall()


def test_join_keeps_native_repetition_and_uses_ocr_only_without_native_text():
    def part(text, **meta):
        return {"text": text, "meta": json.dumps(meta)}

    parts = [
        part("A📷 展厅\nOCR", char_start=0, char_end=5, ocr="OCR"),
        part("展厅", char_start=3, char_end=5),
        part("展厅图\nCaption", char_start=3, char_end=6, caption="Caption"),
        part("图", char_start=6, char_end=7),
        part("end", char_start=12, char_end=15),
    ]
    assert join_page(iter(parts)) == "A📷 展厅图图\nend"
    assert join_page([part("scan\ncaption", ocr="scan", caption="caption")]) == "scan"
    assert join_page([part("caption", caption="caption")]) == ""
    assert (
        join_page([part("abc", char_start=0, char_end=3), part("XYZ", char_start=1, char_end=4)])
        == "abc\nXYZ"
    )
    assert join_page([part("same"), part("same")]) == "same\nsame"
    assert join_page([part("  ")]) == join_page([]) == ""


def test_one_image_and_one_native_text_per_page(kb, tmp_path):
    text = "\n".join(
        f"Row {i:02d} under the glass roof has sea stars and fossils." for i in range(52)
    )
    doc = pdf(kb, tmp_path, text, "")
    chunks = kb.segments(OWNER, doc)
    assert len(chunks) > 2 and chunks[1]["page"] == 1
    assert entries(kb) == []
    kb.encoder.calls.clear()
    assert build_page_index(kb, WRITER, "hall") == dict(
        encoder=kb.encoder.name, total=2, indexed=2, reused=0, concurrent_changes=0
    )
    image, body, blank = kb.encoder.calls
    assert [s.modality for s in kb.encoder.calls] == ["image", "text", "image"]
    assert image.image == kb.preview(VIEWER, chunks[0]["id"]) and not image.text
    assert blank.image == kb.preview(VIEWER, chunks[-1]["id"]) and not blank.text
    assert body.text == text and body.image is None
    a, b = entries(kb)
    assert [r["id"] for r in (a, b)] == [chunks[0]["id"], chunks[-1]["id"]]
    assert a["image"] == b["image"] == struct.pack("<ff", 1, 0)
    assert a["body"] == struct.pack("<ff", 0, 1) and b["body"] is None
    kb.encoder.calls.clear()
    assert build_page_index(kb, WRITER)["reused"] == 2
    assert not kb.encoder.calls
    kb.delete(WRITER, doc)
    assert not entries(kb)


def test_acl_and_current_pdf_only(kb, tmp_path):
    pdf(kb, tmp_path, "foreign", who=OTHER)
    pdf(kb, tmp_path, "private", collection="private")
    pdf(kb, tmp_path, "old")
    active = pdf(kb, tmp_path, "current")
    other = tmp_path / "text.txt"
    other.write_text("unrelated")
    kb.ingest(OWNER, other, "hall")
    kb.encoder.calls.clear()
    for who, collection in [(VIEWER, None), (WRITER, "private")]:
        with pytest.raises(PermissionError):
            build_page_index(kb, who, collection)
    assert not kb.encoder.calls
    assert build_page_index(kb, WRITER)["total"] == 1
    assert [s.text for s in kb.encoder.calls] == ["", "current"]
    assert [row["doc"] for row in entries(kb)] == [active]
    assert build_page_index(kb, OWNER, "hall")["total"] == 1
    assert build_page_index(kb, OWNER)["indexed"] == 1


def test_resume_and_repair(kb, tmp_path, monkeypatch):
    pdf(kb, tmp_path, "first", "second")
    original = kb.encode

    def fail(segments):
        if segments[0].text == "second":
            raise RuntimeError("cancelled")
        return original(segments)

    monkeypatch.setattr(kb, "encode", fail)
    with pytest.raises(RuntimeError, match="cancelled"):
        build_page_index(kb, WRITER)
    assert [r["page"] for r in entries(kb)] == [1]
    monkeypatch.setattr(kb, "encode", original)
    kb.encoder.calls.clear()
    result = build_page_index(kb, WRITER)
    assert result["reused"] == result["indexed"] == 1
    assert [s.text for s in kb.encoder.calls] == ["", "second"]
    with kb.connection(write=True) as db:
        db.execute(
            "UPDATE page_vectors SET encoder='other' WHERE seq=(SELECT min(seq) FROM page_vectors)"
        )
        db.execute(
            "UPDATE page_vectors SET body=? WHERE seq=(SELECT max(seq) FROM page_vectors)",
            (struct.pack("<ff", float("nan"), 0),),
        )
    assert build_page_index(kb, WRITER)["indexed"] == 2
    assert build_page_index(kb, WRITER)["reused"] == 2


@pytest.mark.parametrize("action", ["delete", "replace", "publish"])
def test_recheck_after_inference(kb, tmp_path, monkeypatch, action):
    old = pdf(kb, tmp_path, "old")
    other = KnowledgeBase(kb.root, encoder=Encoder())
    original = kb.encode

    def change(segments):
        # The competing writer needs the catalog lock while this model is running.
        assert not kb._writer.is_locked
        if segments[0].modality == "image":
            if action == "delete":
                other.delete(WRITER, old)
            elif action == "replace":
                pdf(other, tmp_path, "new")
            else:
                assert build_page_index(other, WRITER)["indexed"] == 1
                return np.array([[0, 1]])
        return original(segments)

    monkeypatch.setattr(kb, "encode", change)
    report = build_page_index(kb, WRITER)
    assert report["concurrent_changes"] == 1 and report["indexed"] == 0
    if action == "publish":
        assert entries(kb)[0]["image"] == struct.pack("<ff", 1, 0)
    else:
        assert not entries(kb)
    if action == "replace":
        assert build_page_index(other, WRITER)["indexed"] == 1
        assert entries(kb)[0]["doc"] != old


@pytest.mark.parametrize(
    "matrix", [[[0, 0]], [[float("nan"), 1]], [[2, 0]], [[1, 0, 0]], [[1, 0], [0, 1]]]
)
def test_bad_embedding_is_never_published(kb, tmp_path, monkeypatch, matrix):
    pdf(kb, tmp_path, "shelf")
    monkeypatch.setattr(kb, "encode", lambda segments: matrix)
    with pytest.raises(RuntimeError, match="embedding"):
        build_page_index(kb, WRITER)
    assert not entries(kb)
