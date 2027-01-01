"""Capacity estimates agree with real block retention and respect the read scope."""

from __future__ import annotations

from contextlib import closing

import numpy as np
import pytest

from omnimind.cache_plan import _coverage, cache_plan
from omnimind.core import KnowledgeBase
from omnimind.types import Principal
from omnimind.vector_cache import BLOCK_ROWS, MAX_SPILL_MIB, MIB, VectorBlocks


@pytest.mark.parametrize(
    "count,width,ram,disk",
    [
        (0, 768, 64, 0),
        (7, 1536, 1, 0),
        (1024, 254, 1, 0),
        (1025, 254, 1, 1),
        (1540, 256, 1, 1),
        (2049, 254, 0, 2),
        (3073, 254, 1, 1),
        (3101, 768, 4, 7),
        (3401, 768, 3, 12),
    ],
)
def test_plan_matches_warm_scan(tmp_path, monkeypatch, count, width, ram, disk):
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", str(disk))
    plan = _coverage(count, width if count else None, ram, disk)
    stride = width * 4 + 8
    reads = []

    def rows(after):
        first = 0 if after is None else after + 1
        reads.append(count - first)
        for start in range(first, count, BLOCK_ROWS):
            ids = np.arange(start, min(start + BLOCK_ROWS, count), dtype="<i8")
            yield ids, np.zeros((len(ids), width), dtype="<f4")

    with closing(VectorBlocks(tmp_path)) as cache:
        visits = []
        for _ in range(2):
            visits.clear()
            cache.scan("scope", ram * MIB, rows, lambda block: visits.append(len(block[0])))
            assert sum(visits) == count
            assert cache.memory_bytes == plan["memory_segments"] * stride
            assert cache.disk_bytes == plan["temporary_file_segments"] * stride
    assert (reads[1:] or [0]) == [plan["sqlite_segments"]]
    assert plan["vector_and_id_bytes"] == count * stride
    assert plan["all_memory_mib"] * MIB >= count * stride > (plan["all_memory_mib"] - 1) * MIB
    remaining = (count - plan["memory_segments"]) * stride
    assert 0 <= plan["spill_mib_for_remaining"] * MIB - remaining < MIB


def test_cache_plan_does_not_suggest_unavailable_spill():
    result = _coverage(100_000_000, 1536, 0, 0)
    assert result["spill_mib_for_remaining"] > MAX_SPILL_MIB
    assert result["within_spill_limit"] is False
    with pytest.raises(ValueError, match="budget"):
        _coverage(1, 64, 0, MAX_SPILL_MIB + 1)


def test_plan_is_current_scoped_and_never_needs_models(tmp_path, monkeypatch):
    root = tmp_path / "library"
    owner = Principal("one", frozenset({"*"}), True)
    reader = Principal("one", frozenset({"share"}))
    other = Principal("two", frozenset({"*"}), True)
    with pytest.raises(ValueError, match="Library not found"):
        cache_plan(root, owner)
    assert not root.exists()
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(root)) as kb:
        empty = cache_plan(root, owner)
        assert empty["dimensions"] is None and empty["segments"] == empty["all_memory_mib"] == 0
        note = tmp_path / "page.txt"
        for who, target, text in (
            (owner, "share", "First version"),
            (owner, "share", "Revised"),
            (owner, "private", "Other collection"),
            (other, "share", "Other tenant"),
        ):
            note.write_text(text)
            kb.ingest(who, note, target)
    monkeypatch.setenv("OMNIMIND_ENCODER", "invalid")
    monkeypatch.setenv("OMNIMIND_CACHE_MB", "0")
    monkeypatch.setenv("OMNIMIND_VECTOR_SPILL_MB", "1")
    data = (root / "catalog.sqlite3").read_bytes()
    result = cache_plan(root, reader)
    assert result["documents"] == result["segments"] == result["temporary_file_segments"] == 1
    assert result["dimensions"] == 1536 and result["vector_and_id_bytes"] == 6152
    assert result["cache_mib"] == 0 and result["spill_mib"] == 1
    assert cache_plan(root, owner, "share") == {**result, "collection": "share"}
    assert cache_plan(root, owner, cache_mb=64, spill_mb=0)["memory_segments"] == 2
    with pytest.raises(PermissionError):
        cache_plan(root, reader, "private")
    assert (root / "catalog.sqlite3").read_bytes() == data
    assert not list(root.glob("vectors-*"))


@pytest.mark.parametrize("bad", [b"", b"abc", None])
def test_plan_detects_unknown_width(tmp_path, bad, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    who = Principal("local", frozenset({"*"}), True)
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        note = tmp_path / "manual.txt"
        note.write_text("Example")
        kb.ingest(who, note, "demo")
        with kb.connection(write=True) as db:
            if bad is None:
                db.execute("DELETE FROM vectors")
            else:
                db.execute("UPDATE vectors SET vec=?", [bad])
        with pytest.raises(ValueError, match="omnimind verify"):
            cache_plan(kb.root, who)
