"""Candidate lists are a transient input to ranking, scoped to an exact snapshot."""

import sqlite3
from contextlib import closing
from dataclasses import replace

import numpy as np
import pytest

import omnimind.candidate_cache as cache
from omnimind.types import Principal

_READER = Principal("team", frozenset({"manuals", "exhibits"}), subject="first")


@pytest.fixture
def fixture(monkeypatch):
    monkeypatch.setenv("OMNIMIND_CANDIDATE_CACHE_ENTRIES", "2")
    with closing(sqlite3.connect(":memory:")) as db:
        db.execute("CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)")
        db.executemany(
            "INSERT INTO settings VALUES (?,?)", [("catalog_id", "one"), ("epoch", "12")]
        )
        yield cache.CandidateCache(10), db


@pytest.mark.parametrize("value", ["-1", "1025", "３", "many", "0x10", ""])
def test_bad_capacity(value, monkeypatch):
    monkeypatch.setenv("OMNIMIND_CANDIDATE_CACHE_ENTRIES", value)
    with pytest.raises(ValueError, match="OMNIMIND_CANDIDATE_CACHE_ENTRIES"):
        cache.CandidateCache(10)


def test_off_by_default_and_ttl_zero_disables(fixture, monkeypatch):
    _, db = fixture
    assert cache.CandidateCache(0).key(db, _READER, None, (), None) is None
    monkeypatch.delenv("OMNIMIND_CANDIDATE_CACHE_ENTRIES")
    assert cache.CandidateCache(10).key(db, _READER, None, (), None) is None


def test_catalog_generation_scopes_query_and_vector_bytes(fixture):
    scores, db = fixture
    vec = np.array([[0.1, -0.9]], np.float32)

    def key(value=vec, who=_READER, collection=None, query="Q17"):
        return scores.key(db, who, collection, (query, "dense"), value)

    first = key()
    assert first and first == key(vec.copy())
    assert (
        len(
            {
                first,
                key(-vec),
                key(vec.astype("f8")),
                key(vec.T),
                key(None),
                key(who=replace(_READER, subject="second")),
                key(who=replace(_READER, write=True)),
                key(collection="manuals"),
                key(query="Q18"),
            }
        )
        == 9
    )
    db.execute("UPDATE settings SET value='two' WHERE key='catalog_id'")
    second = key()
    db.execute("UPDATE settings SET value='13' WHERE key='epoch'")
    assert len({first, second, key()}) == 3
    db.execute("DELETE FROM settings WHERE key='catalog_id'")
    assert key() is None


def test_only_numeric_rows_cached_and_each_call_gets_its_own_copy(fixture):
    scores, db = fixture
    key = scores.key(db, _READER, "manuals", ("sensitive words",), None)
    values = [(2**62, 0.123456789012345), (2, -0.7)]
    sparse, dense = scores.read(key, lambda: (dict(values), {}))
    sparse.clear()
    dense.update(values)
    for _ in range(2):
        left, right = scores.read(key, lambda: pytest.fail("expected warm cache"))
        assert list(left.items()) == values and not right
        left.clear()
    assert len(key) == 32
    _, left, right = scores._entries[key]
    assert isinstance(left, bytes) and len(left) == 32 and right == b""
    scores.close()
    assert not scores._entries
    assert scores.key(db, _READER, "manuals", (), None) is None


def test_absolute_expiry_lru_empty_lists_and_close_during_read(fixture, monkeypatch):
    scores, db = fixture
    now = 100
    monkeypatch.setattr(cache, "monotonic", lambda: now)
    calls = []

    def read(prompt):
        def collect():
            calls.append(prompt)
            return {}, {}

        key = scores.key(db, _READER, None, (prompt,), None)
        assert scores.read(key, collect) == ({}, {})

    read("A")
    read("B")
    now = 109
    read("A")
    read("C")
    read("A")
    read("B")
    # A was touched at 109, but must still expire at 110.
    assert calls == ["A", "B", "C", "B"]
    now = 110
    read("A")
    assert calls[-1] == "A"
    key = scores.key(db, _READER, None, ("D",), None)

    def closing_reader():
        scores.close()
        return {123: 7.5}, {}

    assert scores.read(key, closing_reader) == ({123: 7.5}, {})
    assert not scores._entries


def test_oversized_candidate_lists_are_not_retained(fixture):
    scores, db = fixture
    key = scores.key(db, _READER, None, (), None)
    rows = dict.fromkeys(range(401), 1.0)
    assert scores.read(key, lambda: (rows, {})) == (rows, {})
    assert not scores._entries
