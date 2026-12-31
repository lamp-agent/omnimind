"""Offline checks for the two-checkout upgrade drill."""

from __future__ import annotations

import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest

from benchmarks import upgrade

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
    assert checks == dict(before=baseline, upgraded=updated, restored=updated, rolled_back=baseline)
    assert "client-value" not in json.dumps(checks)
    assert list(user_home.iterdir()) == [sentinel]
    assert sentinel.read_bytes() == b"an unrelated file"
    assert os.environ["OMNIMIND_TOKEN"] == "client-value"
    assert not list(scratch.iterdir())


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
