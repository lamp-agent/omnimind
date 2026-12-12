import json

import pytest
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.types import Principal
from omnimind.verify import verify


def test_verify_restored_library(tmp_path, monkeypatch):
    root = tmp_path / "archive"
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE", raising=False)
    monkeypatch.setenv("OMNIMIND_TENANT", "owner")
    owner = Principal("owner", frozenset({"*"}), True)
    reader = Principal("owner", frozenset({"demo"}))
    kb = KnowledgeBase(root)
    path = tmp_path / "note.txt"
    for note, collection in (("alpha", "demo"), ("bravo", "demo"), ("charlie", "private")):
        path.write_text(note)
        doc = kb.ingest(owner, path, collection)
        if note == "alpha":
            original = kb.content(owner, doc["id"])
    assert verify(root, reader)["revisions"] == 2
    assert verify(root, owner)["revisions"] == 3
    assert verify(root, owner, "demo")["ok"]
    with pytest.raises(PermissionError):
        verify(root, reader, "private")
    with kb.connection(write=True) as db:
        db.execute(
            "DELETE FROM vectors WHERE seq=(SELECT seq FROM chunks WHERE doc=?)", (doc["id"],)
        )
    assert verify(root, reader)["ok"]
    assert verify(root, owner)["issues"] == {"missing_or_invalid_vector": 1}
    original.write_text("other")
    assert verify(root, reader, quick=True)["ok"]
    assert verify(root, reader)["issues"] == {"sha256": 1}
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    result = CliRunner().invoke(app, ["verify", "-c", "demo"])
    assert result.exit_code == 2 and json.loads(result.stdout)["issues"] == {"sha256": 1}
    assert "alpha" not in result.stdout and str(root) not in result.stdout


def test_verify_does_not_create_a_library(tmp_path):
    path = tmp_path / "absent"
    with pytest.raises(ValueError, match="Library not found"):
        verify(path, Principal("tenant", frozenset({"*"})))
    assert not path.exists()


def test_detects_missing_search_rows(tmp_path):
    who = Principal("owner", frozenset({"*"}), True)
    kb = KnowledgeBase(tmp_path / "library")
    path = tmp_path / "entry.txt"
    path.write_text("Lantern")
    kb.ingest(who, path, "catalog")
    with kb.connection(write=True) as db:
        db.execute("DELETE FROM words")
        db.execute("UPDATE vectors SET vec=zeroblob(length(vec))")
    assert verify(kb.root, who)["issues"] == {"vector_norm": 1, "missing_sparse_row": 1}
