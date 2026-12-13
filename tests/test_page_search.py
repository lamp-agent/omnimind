"""Page search returns an actual, scoped passage under the normal evidence contract."""

import json
import os

import httpx
import numpy as np
import pytest
from reportlab.pdfgen.canvas import Canvas
from typer.testing import CliRunner

from omnimind import media
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.page_index import build_page_index
from omnimind.page_search import _PageWords
from omnimind.server import create_app
from omnimind.types import Principal, Segment

WRITER = Principal("local", frozenset({"*"}), True)
READER = Principal("local", frozenset({"public"}))
OTHER = Principal("foreign", frozenset({"*"}))


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for v in ("ACCESS_FILE", "TENANT", "RERANK_MODEL", "ANN", "OCR", "ENRICH", "AUDIO_MODE"):
        monkeypatch.delenv("OMNIMIND_" + v, raising=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "lib"))
    return KnowledgeBase(tmp_path / "lib")


def catalog(kb, path, lines, collection="public"):
    pdf = Canvas(str(path))
    for line in lines:
        pdf.drawString(45, 650, line)
        pdf.showPage()
    pdf.save()
    return kb.ingest(WRITER, path, collection)


def test_current_scoped_and_optional_vector_coverage(kb, tmp_path):
    p = tmp_path / "guide.pdf"
    doc = catalog(kb, p, ["Welcome", "Northern hall sapphire", "Sapphire pricing table"])
    catalog(kb, p, ["Private sapphire"], "private")
    txt = tmp_path / "plain.txt"
    txt.write_text("sapphire sapphire")
    kb.ingest(WRITER, txt, "public")
    assert kb.search_pages(OTHER, "sapphire") == []
    with pytest.raises(PermissionError):
        kb.search_pages(READER, "sapphire", collection="private")
    first = kb.search_pages(READER, "sapphire", limit=2)
    assert {row["page"] for row in first} == {2, 3}
    assert {row["document_id"] for row in first} == {doc["id"]}
    assert all(row["scores"]["page_ranks"][2] is None for row in first)
    assert all(row["scores"]["page_count"] == 3 for row in first)
    for hit in first:
        assert hit["text"] == kb.evidence(READER, hit["id"])["text"]
        assert hit["modality"] == "pdf"
    build_page_index(kb, WRITER, "public")
    result = kb.search_pages(READER, "sapphire")
    assert result[0]["scores"]["page_views_indexed"] == 3
    assert any(h["scores"]["page_ranks"][2] for h in result)
    with kb.connection(write=True) as db:
        db.execute("DELETE FROM page_vectors WHERE seq=(SELECT min(seq) FROM page_vectors)")
    incomplete = kb.search_pages(READER, "sapphire", limit=2)
    assert incomplete[0]["scores"]["page_views_indexed"] == 2
    assert all(h["scores"]["page_ranks"][2] is None for h in incomplete)
    assert [h["id"] for h in incomplete] == [h["id"] for h in first]
    fresh = catalog(kb, p, ["Updated sapphire"])
    revised = kb.search_pages(READER, "sapphire")
    assert len(revised) == 1 and revised[0]["document_id"] == fresh["id"]
    assert revised[0]["scores"]["page_views_indexed"] == 0
    assert revised[0]["scores"]["page_count"] == 1
    assert kb.search_pages(WRITER, "Private", collection="private")[0]["collection"] == "private"
    assert not any(h["collection"] == "private" for h in kb.search_pages(READER, "Private"))
    kb.delete(WRITER, fresh["id"])
    assert not kb.search_pages(READER, "sapphire")


def test_deep_page_does_not_swallow_an_entire_book(tmp_path, monkeypatch, kb):
    class Encoder:
        name = "test-links"

        def encode(self, batch):
            return np.array(
                [[0.6, 0.8] if "second" in s.text else [1, 0] for s in batch], dtype="<f4"
            )

    def extract(_):
        for i in range(405):
            yield Segment(text=f"Tide tide echo {i}", page=1, modality="pdf")
        yield Segment(text="Tide marks second page", page=2, modality="pdf")

    monkeypatch.setattr(media, "extract", extract)
    lib = KnowledgeBase(tmp_path / "deep", encoder=Encoder())
    path = tmp_path / "huge.pdf"
    path.write_bytes(b"stub")
    lib.ingest(WRITER, path, "public")
    rows = lib.search_pages(READER, "Tide", limit=2)
    assert [h["page"] for h in rows] == [1, 2]
    assert rows[1]["scores"]["page_ranks"][0] == 2
    assert 0 < rows[1]["score"] <= rows[0]["score"]


def test_inconsistent_vector_boundaries_are_not_merged(kb, tmp_path):
    catalog(kb, tmp_path / "broken.pdf", ["West gallery", "East gallery"])
    build_page_index(kb, WRITER)
    with kb.connection(write=True) as db:
        a, b = db.execute("SELECT seq,image FROM page_vectors ORDER BY seq").fetchall()
        left, right = a["image"], b["image"]
        db.execute("UPDATE page_vectors SET image=? WHERE seq=?", (left[:-4], a["seq"]))
        db.execute("UPDATE page_vectors SET image=? WHERE seq=?", (left[-4:] + right, b["seq"]))
    with pytest.raises(RuntimeError, match="dimensions"):
        kb.search_pages(READER, "gallery")
    with kb.connection(write=True) as db:
        db.execute("UPDATE page_vectors SET image=zeroblob(?)", (len(left),))
    with pytest.raises(RuntimeError, match="norms"):
        kb.search_pages(READER, "gallery")


def test_missing_page_text_is_not_treated_as_a_scan(kb, tmp_path):
    catalog(kb, tmp_path / "damaged.pdf", ["Gallery statement", ""])
    build_page_index(kb, WRITER)
    with kb.connection(write=True) as db:
        db.execute("UPDATE page_vectors SET body=NULL")
    with pytest.raises(RuntimeError, match="text coverage"):
        kb.search_pages(READER, "gallery")
    assert build_page_index(kb, WRITER)["indexed"] == 1
    assert kb.search_pages(READER, "gallery")[0]["page"] == 1


def test_streaming_word_path_and_overlap():
    docs = [
        dict(doc="z", page=1, seq=4, text="north tide", meta={"char_start": 0, "char_end": 10}),
        dict(doc="z", page=1, seq=5, text="tide tower", meta={"char_start": 6, "char_end": 16}),
        dict(doc="z", page=2, seq=6, text="south tide", meta={}),
    ]
    for budget in (0, 1, 2**20):
        words = _PageWords(docs, {"tide", "tower"}, budget)
        assert words.lengths == [3, 2]
        assert words.rank({"tide", "tower"}) == [("z", 1), ("z", 2)]
        assert words.cacheable == (budget == 2**20)


@pytest.mark.skipif(not os.getenv("OMNIMIND_GEMMA_TEST_PATH"), reason="No Gemma snapshot selected")
def test_real_page_channels(tmp_path, monkeypatch):
    snapshot = os.environ["OMNIMIND_GEMMA_TEST_PATH"]
    for name in list(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OMNIMIND_ENCODER", "gemma+signal")
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", snapshot)
    monkeypatch.setenv("OMNIMIND_GEMMA_DEVICE", "cpu")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    lib = KnowledgeBase(tmp_path / "native")
    doc = catalog(
        lib,
        tmp_path / "inventory.pdf",
        [
            "The arctic tern migrates each year.",
            "Orchid group uses beacon J447 in the north gallery.",
            "",
        ],
    )
    assert build_page_index(lib, WRITER, "public")["indexed"] == 3
    rows = lib.search_pages(READER, "Orchid beacon J447", limit=3)
    first = rows[0]
    assert first["document_id"] == doc["id"] and first["page"] == 2
    assert first["scores"]["page_ranks"][1] == 1
    assert first["scores"]["page_ranks"][2] is not None
    assert first["scores"]["page_views_indexed"] == 3
    assert "J447" in lib.evidence(READER, first["id"])["text"]
    with lib.connection() as db:
        assert db.execute("SELECT count(*) FROM page_vectors WHERE body IS NULL").fetchone()[0] == 1


def test_invalid_query_or_limit(kb):
    for value in ("", " ", "a" * 4097, False):
        with pytest.raises(ValueError):
            kb.search_pages(READER, value)
    for value in (True, 0, -1, 1.0, 101):
        with pytest.raises(ValueError):
            kb.search_pages(READER, "q", limit=value)


@pytest.mark.asyncio
async def test_cli_and_api_return_the_same_immutable_hit(kb, tmp_path):
    catalog(kb, tmp_path / "handbook.pdf", ["Exhibit hours", "Sapphire hours"])
    runner = CliRunner()
    index = runner.invoke(app, ["page-index", "-c", "public"])
    assert index.exit_code == 0, index.exception
    assert json.loads(index.stdout)["total"] == 2
    result = runner.invoke(app, ["search-pages", "sapphire", "-n", "1", "-c", "public"])
    assert result.exit_code == 0, result.exception
    expected = json.loads(result.stdout)
    assert len(expected) == 1 and expected[0]["page"] == 2
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 4131))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        payload = {"query": "sapphire", "collection": "public", "limit": 1}
        resp = await api.post("search/pages", json=payload)
        assert resp.raise_for_status().json() == expected
        for extra in (dict(limit=True), dict(limit=0), dict(query=" "), dict(as_of="x")):
            assert (await api.post("search/pages", json={**payload, **extra})).status_code == 422
