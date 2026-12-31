"""Offline checks for the two-checkout upgrade drill."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from benchmarks import upgrade, upgrade_sync

SRC = Path(__file__).resolve().parents[1] / "src"


def test_isolated_workers_leave_client_settings_and_library_untouched(tmp_path, monkeypatch):
    # Exercise the worker protocol with a single checkout in CI. The public command requires
    # two distinct releases, checked separately below and in the documented release drill.
    user_home = tmp_path / "existing"
    user_home.mkdir()
    sentinel = user_home / "catalog.sqlite3"
    sentinel.write_bytes(b"an unrelated file")
    scratch = tmp_path / "temporary space"
    scratch.mkdir()
    monkeypatch.setattr(upgrade.tempfile, "tempdir", str(scratch))
    monkeypatch.setenv("OMNIMIND_HOME", str(user_home))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(user_home / "unavailable.json"))
    monkeypatch.setenv("OMNIMIND_TOKEN", "client-value")
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    monkeypatch.setenv("OMNIMIND_OCR", "unavailable")
    monkeypatch.setenv("PYTHONPATH", str(user_home))
    version = upgrade._version(SRC)
    checks = upgrade._rehearse(SRC, SRC, version, version)
    baseline = dict(user_version=1, revisions=5, segments=5, bindings=1, folder_revisions=0)
    updated = dict(baseline, revisions=6, segments=6, folder_revisions=1)
    retry = dict(
        folder_revisions=9,
        partial=dict(added=1, updated=2, missing=1, errors=1),
        retry=dict(unchanged=3, retired=1),
        repeat=dict(unchanged=3),
    )
    assert checks == dict(
        before=baseline,
        upgraded=updated,
        restored=updated,
        rolled_back=baseline,
        folder_sync=dict(before=6, restored=retry, rolled_back=retry),
    )
    assert "client-value" not in json.dumps(checks)
    assert list(user_home.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"an unrelated file"
    assert os.environ["OMNIMIND_TOKEN"] == "client-value"
    assert not list(scratch.iterdir())


@pytest.mark.parametrize("previous", ["0.12.0", "0.12.1", "0.16.0", "0.17.0"])
def test_previous_release_selects_sync_drill(tmp_path, monkeypatch, previous):
    calls = []
    monkeypatch.setattr(upgrade, "_seed", lambda work: {"before": {}})
    monkeypatch.setattr(upgrade, "_upgrade", lambda work, seed: {})
    monkeypatch.setattr(upgrade, "_rollback", lambda work, seed: {})

    def record(step, work, before):
        assert before == (None if step == "seed" else {"rows": {}})
        calls.append(step)
        return {"rows": {}}

    monkeypatch.setattr(upgrade_sync, "exercise", record)
    seed = upgrade._exercise("seed", tmp_path, previous, None)
    upgrade._exercise("upgrade", tmp_path, upgrade._version(SRC), seed)
    upgrade._exercise("rollback", tmp_path, previous, seed)
    assert calls == (["seed", "upgrade", "rollback"] if previous == "0.17.0" else [])


def _metadata_only(tmp_path, package, declared, actual):
    src = tmp_path / "src"
    folder = src / "omnimind"
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text(f'__version__ = "{actual}"\n', encoding="utf8")
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "{package}"\nversion = "{declared}"\n', encoding="utf8"
    )
    return src


def test_rejects_unrelated_or_missing_checkout(tmp_path):
    with pytest.raises(ValueError, match="src directory"):
        upgrade.run(tmp_path / "absent", SRC)
    src = _metadata_only(tmp_path, "unrelated", "0.0.1", "0.0.1")
    with pytest.raises(ValueError, match="OmniMind release"):
        upgrade.run(src, SRC)


def test_release_order_must_be_strict(tmp_path):
    with pytest.raises(ValueError, match="lower version"):
        upgrade.run(SRC, SRC)
    earlier = _metadata_only(tmp_path, "lamp-omnimind", "0.0.1", "0.0.1")
    with pytest.raises(ValueError, match="lower version"):
        upgrade.run(SRC, earlier)


def test_rejects_mismatched_package_before_creating_a_library(tmp_path, monkeypatch):
    src = _metadata_only(tmp_path, "lamp-omnimind", "0.0.1", "0.0.2")
    monkeypatch.setattr(upgrade.tempfile, "tempdir", str(tmp_path))
    with pytest.raises(RuntimeError, match="Imported package does not match"):
        upgrade.run(src, SRC)
    assert not list(tmp_path.glob("omnimind-upgrade-*"))
    assert not list(src.rglob("__pycache__"))


def test_changed_history_detected_even_when_all_counts_match(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    seed = upgrade._seed(tmp_path)
    with closing(sqlite3.connect(tmp_path / "live" / "catalog.sqlite3")) as db, db:
        db.execute("UPDATE documents SET title='edited' WHERE retired_at IS NOT NULL")
    with pytest.raises(RuntimeError, match="Upgrade changed old data"):
        upgrade._upgrade(tmp_path, seed)
    assert not (tmp_path / "post").exists()
    assert not (tmp_path / "rollback").exists()


def test_changed_sync_ownership_on_superseded_revision_is_detected(tmp_path, monkeypatch):
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    before = upgrade_sync.exercise("seed", tmp_path)
    with closing(sqlite3.connect(tmp_path / "sync-live" / "catalog.sqlite3")) as db, db:
        # The current head still matches the live directory. A dry run would miss this.
        updated = db.execute(
            """UPDATE folder_revisions SET identity='changed' WHERE doc IN (
                SELECT id FROM documents WHERE title='a.txt' AND version=1 AND retired_at IS NOT NULL
            )"""
        )
        assert updated.rowcount == 1
    with pytest.raises(RuntimeError, match="Pre-existing sync history or ownership changed"):
        upgrade_sync.exercise("upgrade", tmp_path, before)
    assert not (tmp_path / "sync-post").exists()
    assert not (tmp_path / "sync-rollback").exists()
