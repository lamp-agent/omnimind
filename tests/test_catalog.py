"""End-to-end invariants for publication, authorization, and evidence lineage."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

owner = Principal("field", frozenset({"*"}), True)
reader = Principal("field", frozenset({"public"}))
other = Principal("other", frozenset({"*"}), True)


@pytest.fixture()
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    return KnowledgeBase(tmp_path / "test-kb")


def _file(root: Path, name: str, content: str):
    path = root / name
    path.write_text(content, encoding="utf-8")
    return path


def test_revision_switch_history_stable_refs_and_purge(kb, tmp_path):
    p = _file(tmp_path, "schedule.md", "Starling window closes Tuesday.")
    first = kb.ingest(owner, p, "public")
    old = kb.search(reader, "Tuesday", mode="lexical")[0]
    assert kb.ingest(owner, p, "public") == first
    p.write_text("Starling window closes Friday.", encoding="utf-8")
    second = kb.ingest(owner, p, "public")
    assert second["version"] == 2
    assert len(kb.documents(reader)) == 1
    assert [d["version"] for d in kb.versions(reader, second["id"])] == [2, 1]
    assert not kb.search(reader, "Tuesday", mode="lexical")
    assert kb.search(reader, "Tuesday", as_of=first["created_at"])[0]["id"] == old["id"]
    assert kb.search(reader, "Friday", as_of=second["created_at"])[0]["version"] == 2
    previous = kb.evidence(reader, old["id"])
    assert previous["version"] == 1 and not previous["is_current"]
    assert previous["retired_at"] == second["created_at"]
    assert kb.segments(reader, second["id"])[0]["is_current"]
    assert not kb.segments(reader, second["id"], offset=1)
    with pytest.raises(KeyError):
        kb.segments(other, second["id"])
    kb.delete(owner, second["id"])
    assert not kb.documents(reader)
    with pytest.raises(KeyError):
        kb.evidence(reader, old["id"])
    assert not list(kb.objects.glob("*"))
    with kb.connection() as db:
        for table in ("chunks", "vectors", "words", "previews", "links"):
            assert db.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_no_cross_scope_or_cross_tenant_edges(kb, tmp_path):
    for who, collection in [(owner, "public"), (owner, "private"), (other, "public")]:
        p = _file(tmp_path, "route.txt", f"Project [[Blue Moon]] : {who.tenant} {collection}.")
        kb.ingest(who, p, collection, tags=["atlas"])
    shared = kb.search(reader, "Blue Moon")[0]
    hidden = kb.search(owner, "Blue Moon", collection="private")[0]
    assert not kb.related(reader, shared["id"])
    assert kb.related(owner, shared["id"])[0]["id"] == hidden["id"]
    for caller in (reader, other):
        with pytest.raises(KeyError):
            kb.evidence(caller, hidden["id"])
        with pytest.raises(KeyError):
            kb.search(caller, evidence_id=hidden["id"])
        with pytest.raises(KeyError):
            kb.content(caller, hidden["document_id"])
    with pytest.raises(PermissionError):
        kb.ingest(reader, p, "public")
    with pytest.raises(PermissionError):
        kb.delete(reader, shared["document_id"])
    with pytest.raises(PermissionError):
        kb.search(reader, "atlas", collection="private")
    assert [x["id"] for x in kb.search(reader, "Blue Moon")] == [shared["id"]]


def test_shared_blob_references_survive_other_tenant_deletion(kb, tmp_path):
    p = _file(tmp_path, "same.txt", "A public domain phrase")
    a = kb.ingest(owner, p, "public")
    b = kb.ingest(other, p, "public")
    assert a["sha256"] == b["sha256"] and a["id"] != b["id"]
    kb.delete(owner, a["id"])
    assert kb.content(other, b["id"]).read_bytes() == p.read_bytes()


def test_failed_replacement_does_not_retire_old(kb, tmp_path, monkeypatch):
    p = _file(tmp_path, "same.txt", "Original information")
    previous = kb.ingest(owner, p, "public")
    p.write_text("Changed content")

    def failure(_):
        raise RuntimeError("model failed")

    monkeypatch.setattr(kb.encoder, "encode", failure)
    with pytest.raises(RuntimeError):
        kb.ingest(owner, p, "public")
    assert kb.documents(reader) == [previous]
    assert not list(kb.root.glob("stage-*"))


def test_concurrent_publication_deduplicates_and_invalidates_cache(kb, tmp_path):
    p = _file(tmp_path, "shared.txt", "Meridian one")
    another = KnowledgeBase(kb.root)
    with ThreadPoolExecutor(4) as pool:
        ids = list(
            pool.map(
                lambda i: (kb if i % 2 else another).ingest(owner, p, "public")["id"], range(8)
            )
        )
    assert len(set(ids)) == 1
    assert kb.search(reader, "Meridian", mode="dense")[0]["version"] == 1
    p.write_text("Meridian two")
    another.ingest(owner, p, "public")
    assert kb.search(reader, "Meridian", mode="dense")[0]["version"] == 2
    with kb.connection() as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_mixed_language_sparse_matching(kb, tmp_path):
    kb.ingest(owner, _file(tmp_path, "manual.txt", "圖像索引與知識庫支援 AC12 檔案。"), "public")
    hit = kb.search(reader, "AC12知识库", mode="lexical")[0]
    assert "知識庫" in hit["text"]
    assert not kb.search(reader, "missing", mode="lexical")
    with pytest.raises(ValueError):
        kb.search(reader, "x", as_of="2024-12-31")
    with pytest.raises(ValueError):
        kb.search(reader, "x", mode="typo")


def test_fail_loudly_when_model_changes(kb):
    class Different:
        name = "different"

    with pytest.raises(ValueError, match="Encoder mismatch"):
        KnowledgeBase(kb.root, encoder=Different())


@pytest.mark.parametrize("invalid", ["", " ", "*", "..\\dir", "a/b", "a\nb", "a" * 81])
def test_collection_names(kb, tmp_path, invalid):
    p = _file(tmp_path, "doc.txt", "Native speech")
    with pytest.raises(ValueError):
        kb.ingest(owner, p, invalid)
