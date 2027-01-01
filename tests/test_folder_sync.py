"""Local folder ingestion, grants, publication races and reversible retirements."""

import json
import os
from contextlib import closing

import pytest

from omnimind import cli, folder_sync, originals, storage
from omnimind.core import KnowledgeBase
from omnimind.folder_sync import files, sync_folder, watch_folder
from omnimind.types import Principal
from omnimind.verify import verify

OWNER = Principal("team", frozenset({"manuals"}), write=True, subject="editor")
READER = Principal("team", frozenset({"manuals"}), subject="agent")


@pytest.fixture
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    with closing(KnowledgeBase(tmp_path / "catalog")) as catalog:
        yield catalog


@pytest.fixture
def folder(tmp_path):
    root = tmp_path / "Local only"
    root.mkdir()
    return root


def put(root, name="one.txt", value="violet"):
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value, encoding="utf8")
    return path


def run(kb, root, **kwargs):
    return sync_folder(kb, OWNER, root, "manuals", **kwargs)


def epoch(kb):
    with kb.connection() as db:
        return int(db.execute("SELECT value FROM settings WHERE key='epoch'").fetchone()[0])


def _tick(n):
    return f"2025-06-01T00:00:00.{n:06d}+00:00"


def test_caption_upgrade_is_incremental_and_retains_previous_citations(kb, folder, monkeypatch):
    from omnimind._media import text
    from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes

    put(
        folder,
        "session.VTT",
        "WEBVTT\n\n00:02.000 --> 00:04.000\n<v Ren>Is the desk open?</v>\n"
        "<v Lin>The desk opens at nine.</v>\n",
    )
    put(folder, "plain.srt", "1\n00:00:02,000 --> 00:00:04,000\nThe desk opens at nine.\n")
    put(folder, "memo.txt", "unchanged memo")
    # Older parsers removed voice tags and kept the two lines in a single cue.
    with monkeypatch.context() as old:
        old.setattr(text, "voice_turns", lambda raw, limit: [(raw, None)])
        old.setattr(kb, "_extractor_for", lambda *args: kb._extractor)
        assert run(kb, folder)["counts"]["added"] == 3
    docs = {doc["title"]: doc for doc in kb.documents(READER)}
    previous = docs["session.VTT"]
    [cue] = kb.segments(READER, previous["id"])
    request = MomentQuoteRequest(phrase="opens at nine", voice="Lin")
    assert locate_quotes(kb, READER, request)["hits"] == []
    before = epoch(kb)
    preview = run(kb, folder, dry_run=True, resume=True)
    assert preview["ok"] and preview["counts"]["updated"] == 1
    assert preview["counts"]["unchanged"] == 2 and epoch(kb) == before
    change = run(kb, folder, resume=True)
    assert change["ok"] and change["counts"]["updated"] == 1
    assert change["counts"]["unchanged"] == 2
    [hit] = locate_quotes(kb, READER, request)["hits"]
    assert hit["version"] == 2 and hit["voice"] == "Lin"
    assert hit["start"] == 2 and hit["end"] == 4
    old_cue = kb.evidence(READER, cue["id"])
    assert not old_cue["is_current"] and old_cue["text"] == cue["text"]
    assert kb.document(READER, hit["document_id"])["sha256"] == previous["sha256"]
    new_epoch = epoch(kb)
    assert run(kb, folder, resume=True)["counts"]["unchanged"] == 3
    assert epoch(kb) == new_epoch
    assert kb.evidence(READER, hit["evidence_id"])["is_current"]


def test_repeated_and_reversed_ticks_never_overlap_revision_intervals(kb, folder, monkeypatch):
    ticks = iter(map(_tick, (2, 2, 1, 3, 2, 4, 4, 5)))
    waits = []
    monkeypatch.setattr(storage, "_utc_now", lambda: next(ticks))
    monkeypatch.setattr(storage, "sleep", waits.append)
    path = put(folder)
    assert run(kb, folder)["ok"]
    [original] = kb.search(READER, "violet", mode="lexical")
    put(folder, value="indigo")
    assert run(kb, folder)["ok"]
    path.unlink()
    assert run(kb, folder, retire_missing=True, allow_empty=True)["ok"]
    put(folder, value="orchid")
    assert run(kb, folder)["ok"]
    assert len(waits) == 4
    revisions = kb.versions(READER, original["document_id"])
    assert [(d["created_at"], d["retired_at"]) for d in revisions] == [
        (_tick(5), None),
        (_tick(3), _tick(4)),
        (_tick(2), _tick(3)),
    ]
    assert kb.evidence(READER, original["id"])["retired_at"] == _tick(3)
    for moment, term in [(2, "violet"), (3, "indigo"), (4, None), (5, "orchid")]:
        hits = kb.search(READER, "violet indigo orchid", mode="lexical", as_of=_tick(moment))
        assert [h["text"] for h in hits] == ([] if term is None else [term])
    assert verify(kb.root, READER)["ok"]


def test_rename_retirement_cannot_predate_its_replacement_even_on_retry(kb, folder, monkeypatch):
    waits = []
    monkeypatch.setattr(storage, "monotonic", lambda: sum(waits))
    monkeypatch.setattr(storage, "sleep", waits.append)
    now = iter([_tick(10), _tick(30)])
    monkeypatch.setattr(storage, "_utc_now", lambda: next(now, _tick(20)))
    first = put(folder, "old.txt")
    assert run(kb, folder)["ok"]
    first.rename(folder / "new.txt")
    for added in (1, 0):
        report = run(kb, folder, retire_missing=True, resume=True)
        assert not report["ok"] and report["counts"]["retired"] == 0
        assert report["counts"]["added"] == added
        assert any(item.get("reason") == "clock_not_advanced" for item in report["items"])
        assert {d["title"] for d in kb.documents(READER)} == {"old.txt", "new.txt"}
    monkeypatch.setattr(storage, "_utc_now", lambda: _tick(31))
    assert run(kb, folder, retire_missing=True, resume=True)["counts"]["retired"] == 1
    for point, names in [
        (10, {"old.txt"}),
        (20, {"old.txt"}),
        (29, {"old.txt"}),
        (30, {"new.txt", "old.txt"}),
        (31, {"new.txt"}),
    ]:
        hits = kb.search(READER, "violet", mode="lexical", as_of=_tick(point))
        assert {hit["title"] for hit in hits} == names
    assert verify(kb.root, READER)["ok"]


def test_clock_stall_preserves_old_publications_and_entire_retirement_set(kb, folder, monkeypatch):
    # Simulate elapsed time without relying on a particular VM clock resolution.
    waits = []
    monkeypatch.setattr(storage, "monotonic", lambda: sum(waits))
    monkeypatch.setattr(storage, "sleep", waits.append)
    ticks = iter(map(_tick, (1, 3)))
    monkeypatch.setattr(storage, "_utc_now", lambda: next(ticks))
    first = put(folder)
    second = put(folder, "two.txt", "indigo")
    assert run(kb, folder)["ok"]
    original = kb.documents(READER)
    before = epoch(kb)
    monkeypatch.setattr(storage, "_utc_now", lambda: _tick(1))
    put(folder, value="orchid")
    report = run(kb, folder)
    assert not report["ok"] and report["items"][0]["reason"] == "clock_not_advanced"
    assert sum(waits) == pytest.approx(0.5)
    assert epoch(kb) == before and kb.documents(READER) == original
    first.unlink()
    second.unlink()
    waits.clear()
    monkeypatch.setattr(storage, "_utc_now", lambda: _tick(2))
    options = {"retire_missing": True, "allow_empty": True}
    report = run(kb, folder, **options)
    assert not report["ok"] and report["items"][0]["reason"] == "clock_not_advanced"
    assert report["counts"]["retired"] == 0 and sum(waits) == pytest.approx(0.5)
    assert epoch(kb) == before and kb.documents(READER) == original
    monkeypatch.setattr(storage, "_utc_now", lambda: _tick(4))
    assert run(kb, folder, **options)["counts"]["retired"] == 2
    assert verify(kb.root, READER)["ok"]


@pytest.mark.parametrize("existing_directory", [False, True])
def test_cli_first_preview_creates_no_library_or_encoder(
    folder, tmp_path, monkeypatch, capsys, existing_directory
):
    data = tmp_path / "data"
    if existing_directory:
        data.mkdir()
    put(folder, "sub/first.txt")
    put(folder, ".hidden/second.txt")
    put(folder, "ignored.unknown")
    monkeypatch.setenv("OMNIMIND_HOME", str(data))
    monkeypatch.setattr(cli, "_who", lambda: OWNER)

    def fail(*args, **kwargs):
        pytest.fail("First preview must not initialize a library")

    monkeypatch.setattr(KnowledgeBase, "__init__", fail)
    cli.sync_directory(folder, "manuals", dry_run=True, retire_missing=True)
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and report["dry_run"] and report["counts"]["skipped"] == 2
    assert report["items"] == [{"path": "sub/first.txt", "action": "added"}]
    assert (
        report["folder_id"]
        == folder_sync.CatalogView.for_folder(None, OWNER, "manuals", folder).folder
    )
    assert data.exists() == existing_directory
    if existing_directory:
        assert not list(data.iterdir())


def test_empty_catalog_preview_still_checks_grants_and_paths(folder, tmp_path, monkeypatch):
    put(folder)
    data = tmp_path / "new"
    monkeypatch.setenv("OMNIMIND_HOME", str(data))
    grants = iter([OWNER, OWNER, READER])
    monkeypatch.setattr(cli, "_who", lambda: next(grants))
    with pytest.raises(PermissionError):
        cli.sync_directory(folder, "manuals", dry_run=True)
    with pytest.raises(ValueError):
        run(data, folder)
    with pytest.raises(ValueError):
        run(folder / "nested", folder, dry_run=True)
    assert not data.exists() and not (folder / "nested").exists()


def test_initial_preview_cannot_ignore_an_existing_or_racing_catalog(folder, tmp_path, monkeypatch):
    put(folder)
    data = tmp_path / "new"
    read = files.Snapshot.read

    def create_after_read(tree, key, output=None):
        digest = read(tree, key, output)
        data.mkdir()
        (data / "catalog.sqlite3").write_bytes(b"another writer")
        return digest

    monkeypatch.setattr(files.Snapshot, "read", create_after_read)
    result = run(data, folder, dry_run=True)
    assert not result["ok"] and result["items"][-1]["reason"] == "catalog_changed"
    with pytest.raises(ValueError):
        run(data, folder, dry_run=True)
    assert (data / "catalog.sqlite3").read_bytes() == b"another writer"


def test_dry_run_stable_ids_revisions_and_hashes(kb, folder, monkeypatch):
    path = put(folder, "Manual/指引.TXT")
    put(folder, ".hidden/secret.md")
    put(folder, ".settings.txt")
    put(folder, "~$lock.docx")
    put(folder, "ignore.data")
    with monkeypatch.context() as local:
        local.setattr(kb, "_stage", lambda *_: pytest.fail("dry runs must not index"))
        preview = run(kb, folder, dry_run=True)
    assert preview["counts"]["added"] == 1 and preview["counts"]["skipped"] == 4
    assert preview["items"] == [{"action": "added", "path": "Manual/指引.TXT"}]
    assert not kb.documents(READER)
    with kb.connection() as db:
        assert not db.execute(
            "SELECT 1 FROM sqlite_schema WHERE name='folder_revisions'"
        ).fetchone()

    first = run(kb, folder, tags=["v2", " Model-X ", "v2"])
    assert preview["folder_id"] == first["folder_id"]
    assert first["ok"] and not first["dry_run"] and first["counts"]["added"] == 1
    [doc] = kb.documents(READER)
    assert doc["tags"] == ["Model-X", "v2"] and doc["title"] == "指引.TXT"
    assert folder.name not in doc["source"] and folder.name not in json.dumps(first)
    assert "violet" not in json.dumps(first) and "secret" not in json.dumps(first)
    [old] = kb.search(READER, "violet", mode="lexical")

    with monkeypatch.context() as local:
        local.setattr(kb, "ingest", lambda *_a, **_k: pytest.fail("unchanged data must not stage"))
        assert run(kb, folder, tags=["Model-X", "v2"])["counts"]["unchanged"] == 1
    assert epoch(kb) == 1
    before = path.stat()
    put(path.parent, path.name, "orange")
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert run(kb, folder, tags=doc["tags"], dry_run=True)["counts"]["updated"] == 1
    assert kb.documents(READER) == [doc]
    assert run(kb, folder, tags=doc["tags"])["counts"]["updated"] == 1
    assert not kb.evidence(READER, old["id"])["is_current"]
    assert run(kb, folder, tags=["v3"])["counts"]["updated"] == 1
    assert kb.documents(READER)[0]["tags"] == ["v3"]
    monkeypatch.setattr(kb, "_extractor", kb._extractor + "/updated")
    assert run(kb, folder, tags=["v3"])["counts"]["updated"] == 1
    assert epoch(kb) == 4 and verify(kb.root, READER)["ok"]


def test_other_source_hint_is_current_scoped_and_never_exposes_the_folder(kb, folder):
    path = put(folder, "Manual/指引.TXT")
    label = folder.name + "/Manual/指引.TXT"
    for tenant, collection in (("elsewhere", "manuals"), ("team", "hidden")):
        other = Principal(tenant, frozenset({collection}), write=True)
        kb.ingest(other, path, collection, source=label)
    assert "other_source_document_id" not in run(kb, folder, dry_run=True)["items"][0]
    first = kb.ingest(OWNER, path, "manuals", source=label)
    path.write_text("another violet", encoding="utf8")
    second = kb.ingest(OWNER, path, "manuals", source=label)
    assert first["id"] != second["id"]
    report = run(kb, folder, dry_run=True)
    assert report["items"][0]["other_source_document_id"] == second["id"]
    assert folder.name not in json.dumps(report)
    kb.delete(OWNER, second["id"])
    assert "other_source_document_id" not in run(kb, folder, dry_run=True)["items"][0]


def test_delete_while_file_is_present_starts_a_new_history(kb, folder):
    path = put(folder)
    first = run(kb, folder)["items"][0]
    path.write_text("revised", encoding="utf8")
    second = run(kb, folder)["items"][0]
    assert second["version"] == 2
    kb.delete(OWNER, second["document_id"])
    assert not kb.documents(READER)
    next_pass = run(kb, folder)["items"][0]
    assert next_pass["version"] == 1 and next_pass["action"] == "added"
    assert next_pass["document_id"] not in {first["document_id"], second["document_id"]}


def test_default_missing_retirement_gap_restoration_and_manual_cleanup(kb, folder):
    path = put(folder)
    [item] = run(kb, folder)["items"]
    [first] = kb.documents(READER)
    [hit] = kb.search(READER, "violet", mode="lexical")
    path.unlink()
    assert run(kb, folder)["counts"]["missing"] == 1
    assert kb.evidence(READER, hit["id"])["is_current"]
    empty = run(kb, folder, retire_missing=True)
    assert not empty["ok"] and empty["counts"]["retired"] == 0
    assert empty["items"][0]["reason"] == "empty_folder"
    options = {"retire_missing": True, "allow_empty": True}
    assert run(kb, folder, dry_run=True, **options)["counts"]["retired"] == 1
    assert kb.documents(READER) == [first]
    assert run(kb, folder, **options)["counts"]["retired"] == 1
    assert epoch(kb) == 2
    assert not kb.search(READER, "violet", mode="lexical")
    previous = kb.evidence(READER, hit["id"])
    assert not previous["is_current"]
    assert kb.content(READER, item["document_id"]).read_text(encoding="utf8") == "violet"
    assert run(kb, folder, **options)["counts"]["retired"] == 0
    put(folder)
    [again] = run(kb, folder)["items"]
    assert again["version"] == 2 and again["document_id"] != item["document_id"]
    assert kb.search(READER, "violet", as_of=first["created_at"])[0]["id"] == hit["id"]
    assert kb.search(READER, "violet", as_of=previous["retired_at"]) == []
    assert kb.search(READER, "violet")[0]["version"] == 2
    assert [d["version"] for d in kb.versions(READER, item["document_id"])] == [2, 1]
    assert verify(kb.root, READER)["ok"]
    kb.delete(OWNER, again["document_id"])
    with kb.connection() as db:
        assert not db.execute("SELECT 1 FROM folder_revisions").fetchone()


def test_renames_subfolders_and_tenant_collection_boundaries(kb, folder, tmp_path):
    old = put(folder, "old.txt")
    peer = Principal("other", frozenset({"manuals"}), True)
    wider = Principal("team", frozenset({"*"}), True)
    other_root = tmp_path / "another" / folder.name
    put(other_root, "old.txt", "anemone")
    manual = kb.ingest(OWNER, old, "manuals", source="old.txt")
    a = run(kb, folder)
    b = sync_folder(kb, peer, folder, "manuals")
    c = sync_folder(kb, wider, folder, "internal")
    d = run(kb, other_root)
    assert len({r["folder_id"] for r in (a, b, c, d)}) == 4
    nested = folder / "sub"
    nested.mkdir()
    old.rename(nested / "new.txt")
    result = run(kb, folder, retire_missing=True)
    assert result["ok"] and result["counts"]["added"] == result["counts"]["retired"] == 1
    assert {r["path"] for r in result["items"]} == {"old.txt", "sub/new.txt"}
    assert kb.document(READER, manual["id"])["retired_at"] is None
    assert len(kb.documents(peer)) == len(kb.documents(wider, "internal")) == 1
    assert len(kb.documents(READER)) == 3 and run(kb, other_root)["counts"]["unchanged"] == 1


def test_manual_publication_never_adopted_even_when_source_name_matches(kb, folder, tmp_path):
    put(folder)
    run(kb, folder)
    [original] = kb.documents(READER)
    p = put(tmp_path, "manual.txt", "manual override")
    manual = kb.ingest(OWNER, p, "manuals", source=original["source"])
    conflict = run(kb, folder, retire_missing=True)
    assert not conflict["ok"] and conflict["items"][0]["reason"] == "source_conflict"
    (folder / "one.txt").unlink()
    assert not run(kb, folder, retire_missing=True, allow_empty=True)["counts"]["retired"]
    assert kb.documents(READER) == [manual]


def test_racing_manual_publication_is_preserved(kb, folder, tmp_path, monkeypatch):
    put(folder)
    run(kb, folder)
    [original] = kb.documents(READER)
    manual = put(tmp_path, "manual.txt", "manual override")
    put(folder, value="updated")
    stage = kb._stage

    def publish_while_encoding(*args):
        result = stage(*args)
        with closing(KnowledgeBase(kb.root)) as other:
            other.ingest(OWNER, manual, "manuals", source=original["source"])
        return result

    monkeypatch.setattr(kb, "_stage", publish_while_encoding)
    result = run(kb, folder)
    assert not result["ok"] and result["items"][0]["reason"] == "source_conflict"
    [latest] = kb.documents(READER)
    assert (
        latest["version"] == 2
        and kb.content(READER, latest["id"]).read_bytes() == manual.read_bytes()
    )
    assert epoch(kb) == 2 and verify(kb.root, READER)["ok"]


def test_callback_failure_rolls_back_publication_and_side_effects(kb, folder):
    path = put(folder)
    first = kb.ingest(OWNER, path, "manuals")
    old_files = set(kb.objects.iterdir())
    put(folder, value="new content")

    def fail(db, old, doc):
        assert old["id"] == first["id"] and old["version"] == 1
        assert db.execute("SELECT 1 FROM documents WHERE id=?", (doc,)).fetchone()
        db.execute("INSERT INTO settings VALUES('test-rollback','1')")
        raise RuntimeError("abort callback")

    with pytest.raises(RuntimeError, match="abort callback"):
        kb.ingest(OWNER, path, "manuals", _before_publish=fail)
    assert kb.documents(READER) == [first] and kb.versions(READER, first["id"]) == [first]
    assert epoch(kb) == 1 and set(kb.objects.iterdir()) == old_files
    with kb.connection() as db:
        assert not db.execute("SELECT value FROM settings WHERE key='test-rollback'").fetchone()
    assert not list(kb.root.glob("stage-*"))


def test_changed_during_inference_retries_without_exposing_old_snapshot(kb, folder, monkeypatch):
    put(folder)
    run(kb, folder)
    [original] = kb.documents(READER)
    put(folder, value="first update")
    stage = kb._stage

    def changed(*args):
        result = stage(*args)
        put(folder, value="second update arrives")
        return result

    with monkeypatch.context() as local:
        local.setattr(kb, "_stage", changed)
        out = run(kb, folder)
    assert not out["ok"] and out["items"][0]["reason"] == "file_changed"
    assert kb.documents(READER) == [original]
    assert not list(kb.root.glob("folder-*"))
    assert run(kb, folder)["counts"]["updated"] == 1
    [current] = kb.documents(READER)
    assert (
        current["version"] == 2
        and kb.content(READER, current["id"]).read_bytes() == b"second update arrives"
    )


def test_bad_upload_suppresses_retirement_then_recovers(kb, folder):
    gone = put(folder)
    run(kb, folder)
    gone.unlink()
    bad = put(folder, "scan.png", "not an image")
    put(folder, "another.md", "safe")
    report = run(kb, folder, retire_missing=True)
    assert not report["ok"] and report["counts"]["errors"] == 1
    assert report["counts"]["added"] == report["counts"]["missing"] == 1
    assert report["counts"]["retired"] == 0 and len(kb.documents(READER)) == 2
    bad.unlink()
    retry = run(kb, folder, retire_missing=True)
    assert retry["ok"] and retry["counts"]["retired"] == 1 and retry["counts"]["unchanged"] == 1


def test_missing_or_replaced_root_never_retires(kb, folder):
    put(folder)
    run(kb, folder)
    [current] = kb.documents(READER)
    moved = folder.with_name("moved")
    folder.rename(moved)
    opts = {"retire_missing": True, "allow_empty": True}
    assert not run(kb, folder, **opts)["ok"]
    put(folder, value="new mount")
    assert not run(kb, folder, **opts)["ok"]
    assert kb.documents(READER) == [current] and epoch(kb) == 1
    folder.rename(folder.with_name("new"))
    moved.rename(folder)
    assert run(kb, folder, **opts)["counts"]["unchanged"] == 1


def test_incomplete_scan_never_permits_retirement(kb, folder, monkeypatch):
    gone = put(folder)
    put(folder, "sub/other.txt")
    run(kb, folder)
    gone.unlink()
    children = files._children

    def block(path, expected):
        if path.name == "sub":
            raise PermissionError("private details")
        return children(path, expected)

    monkeypatch.setattr(files, "_children", block)
    report = run(kb, folder, retire_missing=True, allow_empty=True)
    assert not report["ok"] and "private details" not in json.dumps(report)
    assert report["counts"]["retired"] == 0 and len(kb.documents(READER)) == 2


def test_failed_entry_keeps_other_files_and_blocks_retirement(kb, folder, monkeypatch):
    old = put(folder)
    run(kb, folder)
    old.unlink()
    for i in range(3):
        put(folder, f"fresh-{i}.md")
    original = files._entry_stat
    seen = []

    def fail_first(child, item):
        seen.append(child)
        if len(seen) == 1:
            raise PermissionError("private")
        return original(child, item)

    monkeypatch.setattr(files, "_entry_stat", fail_first)
    report = run(kb, folder, retire_missing=True)
    assert not report["ok"] and len(seen) == 3
    assert report["counts"]["added"] == 2 and report["counts"]["missing"] == 1
    assert report["items"][0]["reason"] == "unreadable_entry"
    assert len(kb.documents(READER)) == 3


def test_ambiguous_names_never_choose_one_file_arbitrarily(kb, folder, monkeypatch):
    for name in ("first.txt", "second.txt", "third.txt"):
        put(folder, name, name)
    monkeypatch.setattr(files, "relative_key", lambda _name: "same.txt")
    report = run(kb, folder)
    assert not report["ok"] and not kb.documents(READER)
    assert all(item["reason"] == "ambiguous_path" for item in report["items"])


def test_atomic_retirement_rechecks_missing_paths(kb, folder, monkeypatch):
    for name in ("a.txt", "b.txt", "c.txt"):
        put(folder, name)
    run(kb, folder)
    for name in ("a.txt", "b.txt"):
        (folder / name).unlink()
    check = files.Snapshot.check_missing
    seen = []

    def reappears(tree, key):
        seen.append(key)
        if len(seen) == 2:
            put(folder, key)
        check(tree, key)

    monkeypatch.setattr(files.Snapshot, "check_missing", reappears)
    report = run(kb, folder, retire_missing=True)
    assert len(seen) == 2 and not report["ok"] and report["counts"]["retired"] == 0
    assert report["counts"]["missing"] == 2 and len(kb.documents(READER)) == 3
    assert epoch(kb) == 3


def test_early_missing_file_reappears_during_later_checks(kb, folder, monkeypatch):
    for name in ("a.txt", "b.txt", "present.txt"):
        put(folder, name)
    run(kb, folder)
    for name in ("a.txt", "b.txt"):
        (folder / name).unlink()
    check = files.Snapshot.check_missing
    read = files.Snapshot.read
    checked, reads = [], []

    def reappears(tree, key):
        check(tree, key)
        if checked:
            put(folder, checked[0])
        checked.append(key)

    def count_reads(tree, key, output=None):
        reads.append(key)
        return read(tree, key, output)

    monkeypatch.setattr(files.Snapshot, "check_missing", reappears)
    monkeypatch.setattr(files.Snapshot, "read", count_reads)
    report = run(kb, folder, retire_missing=True)
    assert len(checked) == 2 and reads == ["present.txt"]
    assert not report["ok"] and report["counts"]["retired"] == 0
    assert report["counts"]["missing"] == 2 and epoch(kb) == 3
    assert any(item.get("reason") == "retirement_cancelled" for item in report["items"])
    assert len(kb.documents(READER)) == 3


@pytest.mark.parametrize("change", ["republish", "delete"])
def test_unchanged_head_superseded_cancels_other_retirements(
    kb, folder, tmp_path, monkeypatch, change
):
    put(folder, "present.txt")
    gone = put(folder, "gone.txt")
    run(kb, folder)
    docs = {row["title"]: row for row in kb.documents(READER)}
    head = docs["present.txt"]
    gone.unlink()
    manual = put(tmp_path, "manual.txt", "revised elsewhere")
    read = files.Snapshot.read

    def change_head(tree, key, output=None):
        value = read(tree, key, output)
        assert key == "present.txt" and output is None
        with closing(KnowledgeBase(kb.root)) as other:
            if change == "republish":
                other.ingest(OWNER, manual, "manuals", source=head["source"])
            else:
                other.delete(OWNER, head["id"])
        return value

    monkeypatch.setattr(files.Snapshot, "read", change_head)
    report = run(kb, folder, retire_missing=True)
    assert not report["ok"] and report["counts"]["retired"] == 0
    assert report["counts"]["unchanged"] == 0 and report["counts"]["missing"] == 1
    assert report["items"][0] == {
        "path": "present.txt",
        "action": "errors",
        "reason": "source_conflict",
    }
    current = kb.documents(READER)
    assert docs["gone.txt"] in current and epoch(kb) == 3
    assert len(current) == (2 if change == "republish" else 1)
    assert head not in current


def test_present_check_handles_large_batches_and_non_ascii_sources(kb, folder):
    put(folder, "指引.txt")
    run(kb, folder)
    [doc] = kb.documents(READER)
    view = folder_sync.CatalogView.for_folder(kb, OWNER, "manuals", folder)
    identity = files.scan(folder).identity
    # Thousands of hypothetical changes only need one real file and one SQLite statement.
    stale = {f"notes/{i}.txt": doc["id"] for i in range(1200)}
    with kb.connection(write=True) as db:
        view._check_present(db, {"指引.txt": doc["id"]}, identity)
        with pytest.raises(folder_sync.Conflict) as failure:
            view._check_present(db, {**stale, "指引.txt": doc["id"]}, identity)
        assert failure.value.keys == set(stale)


@pytest.mark.parametrize("damage", ["missing", "short", "directory", "hardlink"])
def test_bad_archived_original_blocks_retirement_and_revision(kb, folder, tmp_path, damage):
    live = put(folder, "first.txt", "violet")
    removed = put(folder, "second.txt", "orange")
    assert run(kb, folder)["ok"]
    docs = kb.documents(READER)
    original = kb.content(READER, next(doc["id"] for doc in docs if doc["title"] == live.name))
    removed.unlink()
    if damage == "hardlink":
        os.link(original, tmp_path / "alias")
    else:
        original.unlink()
        if damage == "short":
            original.write_bytes(b"x")
        elif damage == "directory":
            original.mkdir()

    for options in ({}, {"dry_run": True, "retire_missing": True}, {"retire_missing": True}):
        report = run(kb, folder, **options)
        assert not report["ok"] and report["counts"]["missing"] == 1
        assert report["items"][0] == {
            "path": "first.txt",
            "action": "errors",
            "reason": "invalid_original",
        }
        assert original.name not in json.dumps(report)
        assert report["counts"]["unchanged"] == report["counts"]["retired"] == 0
    live.write_text("changed", encoding="utf8")
    assert not run(kb, folder, retire_missing=True)["ok"]
    assert kb.documents(READER) == docs and epoch(kb) == 2


@pytest.mark.parametrize("damaged", ["live.txt", "gone.txt"])
def test_withdrawal_checks_same_size_corruption_on_both_sides(kb, folder, damaged):
    put(folder, "live.txt", "violet")
    gone = put(folder, "gone.txt", "orange")
    assert run(kb, folder)["ok"]
    docs = {doc["title"]: doc for doc in kb.documents(READER)}
    original = kb.content(READER, docs[damaged]["id"])
    saved = original.read_bytes()
    original.write_bytes(b"x" * len(saved))
    gone.unlink()
    assert run(kb, folder)["ok"]  # No expensive archive hashing in an ordinary pass.
    for preview in (True, False):
        report = run(kb, folder, retire_missing=True, dry_run=preview)
        assert not report["ok"] and report["counts"]["retired"] == 0
        [error] = [item for item in report["items"] if item["action"] == "errors"]
        assert error == {"path": damaged, "action": "errors", "reason": "invalid_original"}
        assert epoch(kb) == 2 and len(kb.documents(READER)) == 2
    original.write_bytes(saved)
    assert run(kb, folder, retire_missing=True)["counts"]["retired"] == 1


def test_reused_original_checked_before_publication(kb, folder):
    put(folder, "first.txt", "violet")
    assert run(kb, folder)["ok"]
    [doc] = kb.documents(READER)
    kb.content(READER, doc["id"]).write_bytes(b"x")
    put(folder, "another.txt", "violet")
    report = run(kb, folder)
    assert report["counts"]["errors"] == 2 and kb.documents(READER) == [doc]
    assert all(item["reason"] == "invalid_original" for item in report["items"])


def test_rename_does_not_hide_a_missing_original(kb, folder):
    old = put(folder, "old.txt")
    assert run(kb, folder)["ok"]
    [doc] = kb.documents(READER)
    original = kb.content(READER, doc["id"])
    original.unlink()
    old.rename(folder / "new.txt")
    report = run(kb, folder, retire_missing=True)
    assert report["counts"]["errors"] == 2 and report["counts"]["retired"] == 0
    assert kb.documents(READER) == [doc] and not original.exists()


def test_archive_hash_once_per_reused_object_and_before_retirement(kb, folder, monkeypatch):
    put(folder, "one.txt")
    put(folder, "two.txt")
    removed = put(folder, "three.txt")
    reads = []
    read = originals._read_path

    def count_archive(path, *args):
        if path.parent == kb.objects:
            reads.append(path)
        return read(path, *args)

    monkeypatch.setattr(originals, "_read_path", count_archive)
    assert run(kb, folder, retire_missing=True)["ok"]
    # The second and third source reuse one physical original in this pass.
    assert len(reads) == 1
    reads.clear()
    assert run(kb, folder, retire_missing=True)["ok"]
    removed.unlink()
    assert run(kb, folder)["ok"]
    assert reads == []
    assert run(kb, folder, retire_missing=True)["counts"]["retired"] == 1
    assert len(reads) == 1


def test_late_archive_loss_cancels_all_retirements(kb, folder, monkeypatch):
    put(folder, "present.txt", "current")
    gone = put(folder, "gone.txt", "obsolete")
    assert run(kb, folder)["ok"]
    docs = kb.documents(READER)
    original = kb.content(READER, next(doc["id"] for doc in docs if doc["title"] == "present.txt"))
    gone.unlink()
    check = files.Snapshot.check_missing

    def remove_archive(tree, key):
        check(tree, key)
        original.unlink()

    monkeypatch.setattr(files.Snapshot, "check_missing", remove_archive)
    report = run(kb, folder, retire_missing=True)
    assert not report["ok"] and report["counts"]["retired"] == 0
    assert any(item.get("reason") == "retirement_cancelled" for item in report["items"])
    assert epoch(kb) == 2 and kb.documents(READER) == docs


def test_hard_links_do_not_hide_managed_documents(kb, folder, tmp_path):
    current = put(folder)
    run(kb, folder)
    os.link(current, tmp_path / "copy.txt")
    report = run(kb, folder, retire_missing=True, allow_empty=True)
    assert report["counts"]["skipped"] == 1 and not report["ok"]
    assert epoch(kb) == 1 and len(kb.documents(READER)) == 1


def test_no_following_file_or_directory_links(kb, folder, tmp_path):
    external = put(tmp_path, "outside/hidden.md", "external data")
    if os.name == "nt":
        # Standard Windows accounts can create NTFS junctions without symlink privileges.
        import _winapi

        _winapi.CreateJunction(str(external.parent), str(folder / "branch"))
        ignored = 1
    else:
        (folder / "alias.txt").symlink_to(external)
        (folder / "branch").symlink_to(external.parent, target_is_directory=True)
        ignored = 2
    put(folder)
    result = run(kb, folder)
    assert result["counts"]["added"] == 1 and result["counts"]["skipped"] == ignored
    assert not run(kb, folder / "branch")["ok"]
    assert not kb.search(READER, "external", mode="lexical")


def test_mount_or_tree_change_between_scans_cancels_retirement(kb, folder, monkeypatch):
    gone = put(folder)
    put(folder, "present.txt")
    run(kb, folder)
    gone.unlink()
    rounds = []
    original = folder_sync.scan

    def changed(root):
        rounds.append(root)
        if len(rounds) == 2:
            put(root, "fresh.txt")
        return original(root)

    monkeypatch.setattr(folder_sync, "scan", changed)
    report = run(kb, folder, retire_missing=True)
    assert not report["ok"] and len(rounds) == 2
    assert report["counts"]["missing"] == 1 and report["counts"]["retired"] == 0
    assert len(kb.documents(READER)) == 2


def test_publishing_during_retirement_cannot_withdraw_unowned_data(
    kb, folder, tmp_path, monkeypatch
):
    gone = put(folder)
    run(kb, folder)
    [old] = kb.documents(READER)
    gone.unlink()
    manual = put(tmp_path, "manual.txt", "published elsewhere")
    original = folder_sync.CatalogView.retire

    def before_transaction(view, *args):
        kb.ingest(OWNER, manual, "manuals", source=old["source"])
        return original(view, *args)

    monkeypatch.setattr(folder_sync.CatalogView, "retire", before_transaction)
    report = run(kb, folder, retire_missing=True, allow_empty=True)
    assert not report["ok"] and report["counts"]["retired"] == 0
    [latest] = kb.documents(READER)
    assert (
        latest["version"] == 2
        and kb.content(READER, latest["id"]).read_bytes() == manual.read_bytes()
    )


def test_authorization_loss_during_retirement_rolls_back(kb, folder, monkeypatch):
    p = put(folder)
    run(kb, folder)
    p.unlink()
    active = [OWNER]
    check = files.Snapshot.check_missing

    def revoke(tree, key):
        check(tree, key)
        active[0] = READER

    monkeypatch.setattr(files.Snapshot, "check_missing", revoke)
    with pytest.raises(PermissionError):
        run(kb, folder, retire_missing=True, allow_empty=True, authorize=lambda: active[0])
    assert len(kb.documents(READER)) == 1 and epoch(kb) == 1


def test_watch_rechecks_grants_and_retries_without_network(kb, folder, monkeypatch):
    bad = put(folder, "bad.pdf", "broken")
    grants = [OWNER]
    delays = []
    monkeypatch.setattr(folder_sync.time, "sleep", delays.append)
    watcher = watch_folder(kb, lambda: grants[0], folder, "manuals", interval=2)
    assert not next(watcher)["ok"] and not delays
    bad.unlink()
    put(folder)
    assert next(watcher)["counts"]["added"] == 1 and delays == [2]
    grants[0] = Principal("other", OWNER.collections, True, OWNER.subject)
    with pytest.raises(PermissionError):
        next(watcher)
    assert len(kb.documents(READER)) == 1


def test_revocation_during_ingest_rolls_back_new_publication(kb, folder, monkeypatch):
    put(folder)
    holder = [OWNER]
    stage = kb._stage

    def revoke(*args):
        count = stage(*args)
        holder[0] = READER
        return count

    monkeypatch.setattr(kb, "_stage", revoke)
    with pytest.raises(PermissionError):
        run(kb, folder, authorize=lambda: holder[0])
    assert not kb.documents(READER) and epoch(kb) == 0


@pytest.mark.parametrize(
    "options",
    [
        {"tags": [""]},
        {"tags": ["x" * 81]},
        {"tags": ["x"] * 49},
        {"allow_empty": True},
        {"dry_run": "0"},
        {"retire_missing": 1},
    ],
)
def test_reject_options_before_scanning(kb, folder, options):
    with pytest.raises(ValueError):
        run(kb, folder, **options)


def test_invalid_poll_rate(kb, folder):
    for value in (True, 0, -1, 0.5, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            next(watch_folder(kb, lambda: OWNER, folder, "manuals", interval=value))


def test_reject_missing_writes_and_index_overlap(kb, folder):
    for who in (READER, Principal("team", frozenset({"another"}), True)):
        with pytest.raises(PermissionError):
            sync_folder(kb, who, folder, "manuals", dry_run=True)
    for bad in (kb.root, kb.root.parent, kb.objects):
        with pytest.raises(ValueError):
            run(kb, bad)


def test_resume_watch_runs_only_for_a_known_source_even_if_all_files_are_retired(
    kb, folder, monkeypatch
):
    monkeypatch.setattr(folder_sync.time, "sleep", lambda _: None)
    path = put(folder)
    before = epoch(kb)
    watch = watch_folder(kb, lambda: OWNER, folder, "manuals", resume=True)
    assert next(watch)["items"][0]["reason"] == "sync_history_not_found"
    assert epoch(kb) == before
    assert run(kb, folder)["counts"]["added"] == 1
    assert next(watch)["counts"]["unchanged"] == 1
    path.unlink()
    assert (
        run(kb, folder, resume=True, retire_missing=True, allow_empty=True)["counts"]["retired"]
        == 1
    )
    put(folder, "another.txt")
    assert next(watch)["counts"]["added"] == 1
