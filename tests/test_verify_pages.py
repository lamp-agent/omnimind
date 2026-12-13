"""Read-only checks of optional PDF vectors, including partially indexed archives."""

import json
import os
import struct

import numpy as np
import pytest
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.page_index import build_page_index
from omnimind.types import Principal
from omnimind.verify import verify

OWNER = Principal("exhibit", frozenset({"*"}), True)
READER = Principal("exhibit", frozenset({"open"}))
OTHER = Principal("elsewhere", frozenset({"*"}), True)


class Encoder:
    name = "fixture-pdf"

    def encode(self, segments):
        return np.array([[1, 0] for _ in segments], dtype="<f4")


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    return KnowledgeBase(tmp_path / "library", encoder=Encoder())


def add_pdf(kb, *pages, who=OWNER, collection="open"):
    path = kb.root.parent / "sheet.pdf"
    canvas = Canvas(str(path), pagesize=(620, 840))
    for page in pages:
        canvas.setFont("Helvetica", 10)
        for i, line in enumerate(page.splitlines()):
            canvas.drawString(30, 800 - 12 * i, line)
        canvas.showPage()
    canvas.save()
    doc = kb.ingest(who, path, collection)
    build_page_index(kb, who, collection)
    return doc["id"]


def test_optional_page_index_never_writes_or_requires_complete_backfill(library, monkeypatch):
    kb = library
    add_pdf(kb, "Printed", "", "Pending")
    monkeypatch.setenv("OMNIMIND_ENCODER", "must-not-load")
    with kb.connection(write=True) as db:
        db.execute("DELETE FROM page_vectors WHERE seq=(SELECT max(seq) FROM page_vectors)")
        assert db.execute("SELECT count(*) FROM page_vectors WHERE body IS NULL").fetchone()[0] == 1
    catalog = kb.root / "catalog.sqlite3"
    for expected in (2, 0):
        if expected == 0:
            with kb.connection(write=True) as db:
                db.execute("DROP TABLE page_vectors")
        before = catalog.read_bytes()
        for quick in (True, False):
            result = verify(kb.root, READER, quick=quick)
            assert result["ok"] and result["page_indexed"] == expected
            assert result["segments"] == 3
        assert catalog.read_bytes() == before


def test_page_scope_includes_visible_history_only(library):
    kb = library
    old = add_pdf(kb, "Earlier")
    current = add_pdf(kb, "Now")
    private = add_pdf(kb, "Restricted", collection="restricted")
    foreign = add_pdf(kb, "Elsewhere", who=OTHER)
    with kb.connection(write=True) as db:
        db.execute(
            """UPDATE page_vectors SET encoder='other'
               WHERE seq IN (SELECT seq FROM chunks WHERE doc!=?)""",
            (current,),
        )
    result = verify(kb.root, READER)
    assert result["page_indexed"] == 2 and result["issues"] == {"page_encoder": 1}
    assert result["examples"] == [{"document_id": old, "issue": "page_encoder"}]
    assert private not in json.dumps(result) and foreign not in json.dumps(result)
    assert verify(kb.root, OWNER, "open") == result
    assert verify(kb.root, OWNER)["issues"] == {"page_encoder": 2}
    assert verify(kb.root, OTHER)["examples"] == [{"document_id": foreign, "issue": "page_encoder"}]
    with pytest.raises(PermissionError):
        verify(kb.root, READER, "restricted")


def test_only_first_pdf_chunk_can_anchor_a_page(library):
    kb = library
    text = "\n".join(f"Row {i} contains a full line of searchable words." for i in range(56))
    doc = add_pdf(kb, text, "Page two")
    assert len(kb.segments(OWNER, doc)) > 2
    assert verify(kb.root, READER)["ok"]
    note = kb.root.parent / "note.txt"
    note.write_text("Unrelated")
    other = kb.ingest(OWNER, note, "open")
    with kb.connection(write=True) as db:
        db.execute(
            """INSERT INTO page_vectors SELECT c.seq,p.encoder,p.image,NULL
               FROM chunks c CROSS JOIN page_vectors p
               WHERE (c.doc=? AND c.pos=1) OR c.doc=? GROUP BY c.seq""",
            (doc, other["id"]),
        )
    for quick in (True, False):
        result = verify(kb.root, READER, quick=quick)
        assert result["issues"] == {"invalid_page_reference": 2}
        assert {item["document_id"] for item in result["examples"]} == {doc, other["id"]}


@pytest.mark.parametrize(
    ("column", "value", "issue"),
    [
        ("image", "12345678", "invalid_page_image_vector"),
        ("image", b"", "invalid_page_image_vector"),
        ("body", b"bad", "invalid_page_body_vector"),
        ("image", struct.pack("<f", 1), "page_image_dimension"),
        ("body", struct.pack("<fff", 0, 1, 0), "page_body_dimension"),
        ("encoder", "", "page_encoder"),
    ],
)
def test_quick_checks_page_types_dimensions_and_encoder(library, column, value, issue):
    add_pdf(library, "Text")
    with library.connection(write=True) as db:
        db.execute(f"UPDATE page_vectors SET {column}=?", (value,))
    for quick in (True, False):
        assert verify(library.root, READER, quick=quick)["issues"] == {issue: 1}


@pytest.mark.parametrize("number", [0, 2, float("nan"), float("inf"), 3.4e38])
def test_full_verification_checks_both_finite_unit_norms(library, number):
    add_pdf(library, "Text")
    vector = struct.pack("<ff", number, 0)
    with library.connection(write=True) as db:
        db.execute("UPDATE page_vectors SET image=?, body=?", (vector, vector))
    assert verify(library.root, READER, quick=True)["ok"]
    assert verify(library.root, READER)["issues"] == {
        "page_image_vector_norm": 1,
        "page_body_vector_norm": 1,
    }


def test_full_checks_page_body_presence_using_every_chunk(library):
    kb = library
    long_page = "\n".join(
        f"Line {i} contains several searchable words on the page." for i in range(48)
    )
    doc = add_pdf(kb, long_page, "", "", "")
    assert len(kb.segments(OWNER, doc)) > 4
    with kb.connection(write=True) as db:
        # First chunk has no native words but its later chunks still require a body.
        db.execute("UPDATE chunks SET text='',meta='{}' WHERE pos=0")
        # A caption on its own is not native text. OCR counts as page text.
        for page, meta in ((2, {"caption": "art"}), (3, {"ocr": "title"})):
            db.execute(
                "UPDATE chunks SET text=?,meta=? WHERE page=?",
                (next(iter(meta.values())), json.dumps(meta), page),
            )
        db.execute(
            "UPDATE page_vectors SET body=NULL WHERE seq=(SELECT min(seq) FROM page_vectors)"
        )
        db.execute(
            "UPDATE page_vectors SET body=image WHERE seq=(SELECT max(seq) FROM page_vectors)"
        )
    assert verify(kb.root, READER, quick=True)["ok"]
    assert verify(kb.root, READER)["issues"] == {
        "missing_page_body": 2,
        "unexpected_page_body": 1,
    }
    assert build_page_index(kb, OWNER)["indexed"] == 3
    assert verify(kb.root, READER)["ok"]


def test_corrupt_page_metadata_does_not_hide_other_issues(library):
    kb = library
    doc = add_pdf(kb, "one", "two", "three", "four", "five")
    with kb.connection(write=True) as db:
        for page, meta in enumerate(("{private", "[]", '{"ocr":77}'), 1):
            db.execute("UPDATE chunks SET meta=? WHERE page=?", (meta, page))
        db.execute("UPDATE chunks SET meta=CAST(x'ff' AS TEXT) WHERE page=4")
        db.execute(
            "UPDATE page_vectors SET body=NULL WHERE seq=(SELECT max(seq) FROM page_vectors)"
        )
    assert verify(kb.root, READER, quick=True)["ok"]
    result = verify(kb.root, READER)
    assert result["issues"] == {"invalid_page_metadata": 4, "missing_page_body": 1}
    assert {row["document_id"] for row in result["examples"]} == {doc}
    assert "private" not in json.dumps(result)
