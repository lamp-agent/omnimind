"""Real SQLite snapshots, media and historical evidence in owner-only temporary directories."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from PIL import Image

from omnimind import recovery
from omnimind.core import KnowledgeBase
from omnimind.folder_sync import sync_folder
from omnimind.recovery import backup, restore
from omnimind.types import Principal
from omnimind.verify import verify

OWNER = Principal("alpha", frozenset({"*"}), True)
OTHER = Principal("beta", frozenset({"*"}), True)


@pytest.fixture
def kb(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    with closing(KnowledgeBase(tmp_path / "source")) as store:
        yield store


def _ingest(kb, text="Maple support", *, who=OWNER, source="faq"):
    file = kb.root.parent / "input.txt"
    file.write_text(text, encoding="utf8")
    doc = kb.ingest(who, file, "help", source=source)
    return kb.segments(who, doc["id"])[0]


def _identity(kb):
    with kb.connection() as db:
        row = db.execute("SELECT value FROM settings WHERE key='catalog_id'").fetchone()
        return row and row[0]


def _files(path):
    return {p.relative_to(path): p.read_bytes() for p in path.rglob("*") if p.is_file()}


def _roots(kb):
    return kb.root.parent / "快照 & #", kb.root.parent / "copy"


def test_immutable_snapshot_uses_wal_and_preserves_history_and_bindings(kb, monkeypatch):
    snap, output = _roots(kb)
    old = _ingest(kb, "以前的手册")
    live = _ingest(kb)
    foreign = _ingest(kb, who=OTHER)
    picture = kb.root.parent / "manual.png"
    Image.new("RGB", (48, 60), "orange").save(picture)
    doc = kb.ingest(OWNER, picture, "help")
    image = kb.segments(OWNER, doc["id"])[0]
    # Keep the last transaction in the WAL across the snapshot.
    with closing(sqlite3.connect(kb.root / "catalog.sqlite3")) as keep:
        keep.execute("BEGIN")
        assert keep.execute("SELECT count(*) FROM media_bindings").fetchone()[0] == 0
        kb.bind_media(OWNER, live["id"], image["id"], start=0, end=5)
        assert (kb.root / "catalog.sqlite3-wal").stat().st_size > 0
        monkeypatch.setenv("OMNIMIND_ENCODER", "not-installed")
        report = backup(kb.root, snap)
        assert keep.execute("SELECT count(*) FROM media_bindings").fetchone()[0] == 0
    assert (report["tenants"], report["revisions"], report["segments"], report["objects"]) == (
        2,
        4,
        4,
        3,
    )
    assert str(kb.root) not in json.dumps(report) and "alpha" not in json.dumps(report)
    assert (
        report["catalog_sha256"]
        == hashlib.sha256((snap / "snapshot.sqlite3").read_bytes()).hexdigest()
    )
    assert {p.name for p in snap.iterdir()} == {"snapshot.sqlite3", "objects", "manifest.json"}
    exact = _files(snap)
    original_id = _identity(kb)
    attached = kb.attachments(OWNER, live["id"])
    assert attached[0]["id"] == image["id"]
    current = _ingest(kb, "revised after the snapshot")
    assert kb.attachments(OWNER, live["id"]) == []
    assert restore(snap, output) == report
    assert _files(snap) == exact
    monkeypatch.delenv("OMNIMIND_ENCODER")
    with closing(KnowledgeBase(output)) as restored:
        assert _identity(restored) and _identity(restored) != original_id == _identity(kb)
        assert restored.evidence(OWNER, live["id"]) == live
        assert not restored.evidence(OWNER, old["id"])["is_current"]
        assert restored.evidence(OTHER, foreign["id"]) == foreign
        with pytest.raises(KeyError):
            restored.evidence(OWNER, foreign["id"])
        with pytest.raises(KeyError):
            restored.evidence(OWNER, current["id"])
        assert restored.preview(OWNER, image["id"]) == kb.preview(OWNER, image["id"])
        assert restored.content(OWNER, old["document_id"]).read_text(encoding="utf8") == old["text"]
        assert restored.search(OWNER, "Maple", mode="lexical")[0]["id"] == live["id"]
        assert restored.search(OWNER, "Maple", mode="dense")[0]["id"] == live["id"]
        assert verify(output, OWNER)["media_bindings"] == 1
        assert restored.attachments(OWNER, live["id"]) == attached
        with restored.connection() as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"


def test_only_catalog_references_are_copied_and_deleted_postings_disappear(kb, monkeypatch):
    snap, output = _roots(kb)
    marker = "retiredprivateunreferencedonly"
    _ingest(kb, "lead", source="lead")
    ghost = _ingest(kb, marker, source="ghost")
    keep = _ingest(kb, "aftergap", source="keep")
    with kb.connection(write=True) as db:
        db.execute("ANALYZE")
    kb.delete(OWNER, ghost["document_id"])
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", marker)
    monkeypatch.setenv("OMNIMIND_WEMM_TOKEN", marker)
    for entry in (
        "access.json",
        "stage-123/input.txt",
        "ann-v1/a/index.usearch",
        "objects/unrelated.txt",
        ".env",
    ):
        file = kb.root / entry
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(marker)
    before = _files(kb.root)
    assert backup(kb.root, snap)["objects"] == 2
    assert all(marker.encode() not in data for data in _files(snap).values())
    assert set(before) <= set(_files(kb.root))
    restore(snap, output)
    with closing(KnowledgeBase(output)) as restored:
        assert restored.search(OWNER, "aftergap", mode="lexical")[0]["id"] == keep["id"]
        assert restored.search(OWNER, marker, mode="lexical") == []
        with restored.connection() as db:
            assert [r[0] for r in db.execute("SELECT rowid FROM words ORDER BY rowid")] == [1, 3]


def test_folder_ownership_survives_withdrawal_and_restore(kb):
    snap, output = _roots(kb)
    root = kb.root.parent / "shared"
    root.mkdir()
    file = root / "guide.txt"
    file.write_text("first")
    assert sync_folder(kb, OWNER, root, "help")["counts"]["added"] == 1
    [old] = kb.documents(OWNER)
    file.unlink()
    assert (
        sync_folder(kb, OWNER, root, "help", retire_missing=True, allow_empty=True)["counts"][
            "retired"
        ]
        == 1
    )
    assert backup(kb.root, snap)["folder_revisions"] == 1
    restore(snap, output)
    file.write_text("second")
    with closing(KnowledgeBase(output)) as restored:
        assert restored.documents(OWNER) == []
        assert sync_folder(restored, OWNER, root, "help")["ok"]
        [new] = restored.documents(OWNER)
        assert new["version"] == 2
        assert restored.versions(OWNER, new["id"])[1]["id"] == old["id"]


@pytest.mark.parametrize("populated", [False, True])
def test_older_catalog_without_optional_indexes(kb, populated):
    snap, output = _roots(kb)
    previous = _ingest(kb) if populated else None
    with kb.connection(write=True) as db:
        db.execute("DELETE FROM settings WHERE key='catalog_id'")
        for table in ("media_bindings", "audio_vectors", "page_vectors"):
            db.execute(f"DROP TABLE {table}")
    report = backup(kb.root, snap)
    assert report["tenants"] == report["segments"] == report["objects"] == int(populated)
    assert restore(snap, output) == report and _identity(kb) is None
    with closing(KnowledgeBase(output)) as restored:
        assert _identity(restored)
        if populated:
            assert restored.evidence(OWNER, previous["id"]) == previous
            assert restored.search(OWNER, "Maple", mode="lexical")[0]["id"] == previous["id"]
        assert _ingest(restored, "updated")["version"] == 1 + int(populated)


def test_concurrent_delete_waits_only_while_referenced_bytes_are_copied(kb, monkeypatch):
    snap, output = _roots(kb)
    hit = _ingest(kb)
    copying = Event()
    resume = Event()
    complete = Event()
    original_copy = recovery._copy
    inspect = recovery._inspect

    def pause(*args, **kwargs):
        copying.set()
        assert resume.wait(15)
        original_copy(*args, **kwargs)

    def wait_after_copy(stage):
        assert complete.wait(15)
        return inspect(stage)

    def delete():
        kb.delete(OWNER, hit["document_id"])
        complete.set()

    monkeypatch.setattr(recovery, "_copy", pause)
    monkeypatch.setattr(recovery, "_inspect", wait_after_copy)
    with ThreadPoolExecutor(max_workers=2) as pool:
        export = pool.submit(backup, kb.root, snap)
        try:
            assert copying.wait(15)
            deletion = pool.submit(delete)
            assert not complete.wait(0.15)
            assert kb.evidence(OWNER, hit["id"])["id"] == hit["id"]
        finally:
            resume.set()
        deletion.result(timeout=15)
        assert export.result(timeout=15)["ok"]
    assert kb.documents(OWNER) == []
    restore(snap, output)
    with closing(KnowledgeBase(output)) as restored:
        assert restored.evidence(OWNER, hit["id"]) == hit


@pytest.mark.parametrize("name", ["OMNIMIND_ACCESS_FILE", "OMNIMIND_TOKEN", "OMNIMIND_MCP_TOKEN"])
def test_grant_environment_cannot_export_or_restore_the_library(kb, monkeypatch, name):
    snap, output = _roots(kb)
    backup(kb.root, snap)
    monkeypatch.setenv(name, "configured")
    with pytest.raises(PermissionError):
        backup(kb.root, output)
    with pytest.raises(PermissionError):
        restore(snap, output)
    assert not output.exists()


def test_private_separate_new_targets_and_absent_sources(kb):
    snap, output = _roots(kb)
    with pytest.raises(FileNotFoundError):
        backup(output, snap)
    assert not output.exists()
    with pytest.raises(ValueError):
        backup(kb.root, kb.root / "nested")
    backup(kb.root, snap)
    with pytest.raises(ValueError):
        restore(snap, snap / "nested")
    output.mkdir()
    with pytest.raises(FileExistsError):
        backup(kb.root, output)
    file = output / "keep"
    file.write_text("present")
    with pytest.raises(FileExistsError):
        restore(snap, output)
    assert file.read_text() == "present"


@pytest.mark.parametrize(
    "corruption",
    [
        "digest",
        "catalog",
        "extra",
        "missing",
        "manifest",
        "sidecar",
        "object_count",
        "catalog_size",
    ],
)
def test_bad_snapshot_never_publishes_incomplete_restore(kb, corruption):
    snap, output = _roots(kb)
    _ingest(kb)
    backup(kb.root, snap)
    [original] = (snap / "objects").iterdir()
    manifest = snap / "manifest.json"
    if corruption == "digest":
        original.write_bytes(b"z" * original.stat().st_size)
    elif corruption == "catalog":
        path = snap / "snapshot.sqlite3"
        path.write_bytes(path.read_bytes()[:-1] + b"!")
    elif corruption == "extra":
        (snap / "objects" / "other").write_text("ignored")
    elif corruption == "missing":
        original.unlink()
    elif corruption == "manifest":
        manifest.write_text("{}")
    elif corruption == "sidecar":
        (snap / "snapshot.sqlite3-wal").write_text("uncommitted")
    else:
        data = json.loads(manifest.read_text())
        data["objects" if corruption == "object_count" else "catalog_bytes"] += 1
        manifest.write_text(json.dumps(data))
    with pytest.raises((ValueError, OSError)):
        restore(snap, output)
    assert not output.exists()
    assert not list(kb.root.parent.glob(".recovery-*"))


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM vectors",
        "DELETE FROM words",
        "DELETE FROM settings WHERE key='encoder'",
        "UPDATE vectors SET vec=zeroblob(length(vec))",
        "UPDATE documents SET digest='../unknown'",
        "CREATE TABLE extra(v TEXT)",
        "CREATE VIEW extra_view AS SELECT 'private metadata' AS marker",
        "INSERT INTO settings VALUES('api_key','example')",
        "PRAGMA user_version=2",
    ],
)
def test_invalid_source_is_refused_for_any_tenant(kb, change):
    snap, _ = _roots(kb)
    _ingest(kb, who=OTHER)
    with kb.connection(write=True) as db:
        db.execute(change)
    with pytest.raises((ValueError, RuntimeError)):
        backup(kb.root, snap)
    assert not snap.exists()


def test_every_tenant_must_use_the_same_vector_space(kb):
    snap, _ = _roots(kb)
    _ingest(kb)
    _ingest(kb, who=OTHER)
    with kb.connection(write=True) as db:
        # A unit scalar passes a single tenant's vector checks in isolation.
        db.execute("UPDATE vectors SET vec=x'0000803F' WHERE seq=(SELECT max(seq) FROM vectors)")
    assert verify(kb.root, OWNER)["ok"] and verify(kb.root, OTHER)["ok"]
    with pytest.raises(ValueError, match="dimensions"):
        backup(kb.root, snap)
    assert not snap.exists()


@pytest.mark.parametrize("value", [True, None, -1, 1.0, [], "1"])
def test_manifest_totals_have_strict_types(kb, value):
    snap, output = _roots(kb)
    _ingest(kb)
    backup(kb.root, snap)
    manifest = snap / "manifest.json"
    data = json.loads(manifest.read_bytes())
    data["objects"] = value
    manifest.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="Invalid snapshot manifest"):
        restore(snap, output)
    assert not output.exists()


def test_failure_during_copy_does_not_publish_a_destination(kb, monkeypatch):
    snap, output = _roots(kb)
    _ingest(kb)
    backup(kb.root, snap)
    before = _files(snap)

    def interrupted(source, destination, *args):
        destination.write_bytes(b"partial")
        raise OSError("out of space")

    monkeypatch.setattr(recovery, "_copy", interrupted)
    with pytest.raises(OSError, match="out of space"):
        restore(snap, output)
    assert _files(snap) == before
    assert not output.exists()
    with pytest.raises(OSError, match="out of space"):
        backup(kb.root, output)
    assert verify(kb.root, OWNER)["ok"]
    assert not output.exists()
    assert not list(kb.root.parent.glob(".recovery-*"))


def test_unexpectedly_created_target_stays_untouched(kb, monkeypatch):
    snap, output = _roots(kb)
    _ingest(kb)
    backup(kb.root, snap)
    check = recovery._inspect

    def occupied(stage):
        output.mkdir()
        (output / "keep").write_text("unrelated")
        return check(stage)

    monkeypatch.setattr(recovery, "_inspect", occupied)
    with pytest.raises(FileExistsError):
        restore(snap, output)
    assert {p.name for p in output.iterdir()} == {"keep"}


def test_symbolic_links_to_other_paths_are_refused(kb):
    snap, output = _roots(kb)
    _ingest(kb)
    backup(kb.root, snap)
    [live] = kb.objects.iterdir()
    [saved] = (snap / "objects").iterdir()
    other = kb.root.parent / "other.txt"
    other.write_bytes(saved.read_bytes())
    for item in (live, saved):
        item.unlink()
        try:
            item.symlink_to(other)
        except OSError:
            pytest.skip("Symbolic links unavailable")
    with pytest.raises(ValueError):
        backup(kb.root, output)
    with pytest.raises(ValueError):
        restore(snap, output)
    assert not output.exists()


def test_linked_objects_never_followed(kb):
    snap, output = _roots(kb)
    _ingest(kb)
    [original] = kb.objects.iterdir()
    sibling = kb.root.parent / "sibling.txt"
    try:
        sibling.hardlink_to(original)
    except OSError:
        pytest.skip("Hard links unavailable")
    with pytest.raises(ValueError):
        backup(kb.root, snap)
    sibling.unlink()
    backup(kb.root, snap)
    [obj] = (snap / "objects").iterdir()
    sibling.hardlink_to(obj)
    with pytest.raises(ValueError):
        restore(snap, output)
    assert not output.exists()


@pytest.mark.parametrize("mode", ["backup", "restore"])
def test_late_empty_directory_keeps_its_identity(kb, monkeypatch, mode):
    snap, output = _roots(kb)
    _ingest(kb)
    if mode == "restore":
        backup(kb.root, snap)
    operation, source = (restore, snap) if mode == "restore" else (backup, kb.root)
    publish = recovery._publish
    newcomer = []

    def race(stage, target):
        # The destination appears after the last existence check.
        target.mkdir()
        newcomer.append(target.stat())
        publish(stage, target)

    monkeypatch.setattr(recovery, "_publish", race)
    with pytest.raises(FileExistsError):
        operation(source, output)
    assert os.path.samestat(newcomer[0], output.stat())
    assert list(output.iterdir()) == []
    assert not list(output.parent.glob(".recovery-*"))
