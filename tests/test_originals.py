"""Local-only regression checks for reusing originals during ingestion and verification."""

import os
from contextlib import closing

import pytest
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.folder_sync import sync_folder
from omnimind.recovery import backup, restore
from omnimind.types import Principal
from omnimind.verify import verify

OWNER = Principal("local", frozenset({"*"}), write=True)
BODY = b"E17 BLUE"


@pytest.fixture
def library(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    root = tmp_path / "library"
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "-1")
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    source = tmp_path / "source" / "manual.txt"
    source.parent.mkdir()
    source.write_bytes(BODY)
    with closing(KnowledgeBase(root)) as kb:
        yield kb, source


def _state(kb):
    # Include history and the publication counter, even if the same current ID is returned.
    with kb.connection() as db:
        epoch = db.execute("SELECT value FROM settings WHERE key='epoch'").fetchone()[0]
        docs = [tuple(r) for r in db.execute("SELECT * FROM documents ORDER BY id")]
        evidence = [tuple(r) for r in db.execute("SELECT id,doc,text FROM chunks ORDER BY id")]
    return epoch, docs, evidence


@pytest.mark.parametrize("damage", ["missing", "short", "same_size"])
@pytest.mark.parametrize("operation", ["repeat", "revise_tags", "new_source"])
def test_bad_original_prevents_success_and_preserves_history(library, operation, damage):
    kb, source = library
    initial = kb.ingest(OWNER, source, "inbox")
    (citation,) = kb.segments(OWNER, initial["id"])
    obj = kb.content(OWNER, initial["id"])
    if damage == "missing":
        obj.rename(obj.with_suffix(".unavailable"))
        damaged = None
    else:
        damaged = b"!" if damage == "short" else b"E17 PINK"
        obj.write_bytes(damaged)
    assert not verify(kb.root, OWNER)["ok"]
    before = _state(kb)
    changes = {
        "repeat": {},
        "revise_tags": {"tags": ["handbook"]},
        "new_source": {"source": "second.txt"},
    }
    # These are the exception types handled by the owner CLI.
    with pytest.raises((ValueError, RuntimeError, OSError)):
        kb.ingest(OWNER, source, "inbox", **changes[operation])
    assert _state(kb) == before
    assert kb.documents(OWNER) == [initial]
    assert kb.evidence(OWNER, citation["id"]) == citation
    assert (obj.read_bytes() if obj.exists() else None) == damaged
    assert source.read_bytes() == BODY


def test_old_revision_with_no_current_reference_still_owns_its_original(library):
    kb, source = library
    old = kb.ingest(OWNER, source, "inbox")
    source.write_bytes(b"E18 GREY")
    current = kb.ingest(OWNER, source, "inbox")
    obj = kb.content(OWNER, old["id"])
    obj.rename(obj.with_suffix(".unavailable"))
    source.write_bytes(BODY)
    before = _state(kb)
    with pytest.raises((ValueError, RuntimeError, OSError)):
        kb.ingest(OWNER, source, "manuals", source="another.txt")
    assert _state(kb) == before and not obj.exists()
    assert kb.documents(OWNER) == [current]


def test_owner_cli_does_not_report_a_missing_original_as_an_indexed_file(library):
    kb, source = library
    doc = kb.ingest(OWNER, source, "inbox")
    obj = kb.content(OWNER, doc["id"])
    obj.rename(obj.with_suffix(".unavailable"))
    before = _state(kb)
    result = CliRunner().invoke(app, ["ingest", str(source)])
    assert result.exit_code == 1 and isinstance(result.exception, SystemExit)
    assert doc["id"] not in result.stdout
    assert _state(kb) == before and not obj.exists()


def test_good_original_reused_across_revisions_sources_and_round_trip(library, tmp_path):
    kb, source = library
    first = kb.ingest(OWNER, source, "inbox")
    obj = kb.content(OWNER, first["id"])
    original = obj.stat()
    (citation,) = kb.segments(OWNER, first["id"])
    before = _state(kb)
    assert kb.ingest(OWNER, source, "inbox") == first
    assert _state(kb) == before
    changed = kb.ingest(OWNER, source, "inbox", tags=["approved"])
    other = kb.ingest(OWNER, source, "manuals", source="second.txt")
    assert changed["version"] == 2 and other["version"] == 1
    assert {kb.content(OWNER, d["id"]) for d in (first, changed, other)} == {obj}
    assert os.path.samestat(original, obj.stat()) and obj.read_bytes() == BODY
    snapshot, copy = tmp_path / "snapshot", tmp_path / "restored"
    manifest = backup(kb.root, snapshot)
    assert manifest["objects"] == 1 and manifest["revisions"] == 3
    assert restore(snapshot, copy) == manifest and verify(copy, OWNER)["ok"]
    with closing(KnowledgeBase(copy)) as reopened:
        historical = reopened.evidence(OWNER, citation["id"])
        assert not historical["is_current"] and historical["text"] == citation["text"]
        for item in (first, changed, other):
            assert reopened.content(OWNER, item["id"]).read_bytes() == BODY


@pytest.mark.parametrize("quick", [False, True])
def test_verify_agrees_with_folder_sync_and_backup_on_linked_original(library, tmp_path, quick):
    kb, source = library
    assert sync_folder(kb, OWNER, source.parent, "inbox")["ok"]
    (doc,) = kb.documents(OWNER)
    obj = kb.content(OWNER, doc["id"])
    try:
        os.link(obj, tmp_path / "extra-copy.txt")
    except (OSError, NotImplementedError) as exc:
        pytest.skip(f"Hard links unavailable on this filesystem: {exc}")
    assert obj.stat().st_nlink > 1
    sync = sync_folder(kb, OWNER, source.parent, "inbox")
    assert not sync["ok"] and sync["items"][0]["reason"] == "invalid_original"
    with pytest.raises(ValueError):
        backup(kb.root, tmp_path / "snapshot")
    report = verify(kb.root, OWNER, quick=quick)
    assert not report["ok"] and report["issues"]
    assert report["examples"][0]["document_id"] == doc["id"]


@pytest.mark.parametrize("operation", ["missing", "damaged", "replaced"])
def test_original_changed_during_extraction_never_commits_a_new_revision(
    library, monkeypatch, operation
):
    kb, source = library
    first = kb.ingest(OWNER, source, "inbox")
    obj = kb.content(OWNER, first["id"])
    before = _state(kb)
    extract = kb._stage

    def replace_during_stage(*args):
        count = extract(*args)
        if operation == "missing":
            obj.rename(obj.with_suffix(".out"))
        elif operation == "damaged":
            obj.write_bytes(b"truncated")
        else:
            alternate = obj.with_suffix(".new")
            alternate.write_bytes(b"E17 PINK")
            alternate.replace(obj)
        return count

    monkeypatch.setattr(kb, "_stage", replace_during_stage)
    with pytest.raises(ValueError, match="Archived original"):
        kb.ingest(OWNER, source, "inbox", tags=["manual"])
    assert _state(kb) == before
    assert kb.documents(OWNER) == [first]
    assert not verify(kb.root, OWNER)["ok"]


def test_arrival_of_another_matching_source_during_ingest_is_checked(library, monkeypatch):
    kb, source = library
    extract = kb._stage

    def ingest_another_source(*args):
        count = extract(*args)
        with closing(KnowledgeBase(kb.root)) as writer:
            first = writer.ingest(OWNER, source, "manuals")
            writer.content(OWNER, first["id"]).write_bytes(b"E17 PINK")
        return count

    monkeypatch.setattr(kb, "_stage", ingest_another_source)
    with pytest.raises(ValueError, match="Archived original"):
        kb.ingest(OWNER, source, "inbox")
    assert not kb.documents(OWNER, "inbox")
    [existing] = kb.documents(OWNER, "manuals")
    assert kb.content(OWNER, existing["id"]).read_bytes() == b"E17 PINK"
