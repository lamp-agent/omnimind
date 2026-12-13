"""Exact retrieval can reuse a prefix when the full library exceeds its cache."""

import sqlite3
from contextlib import closing
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind.retrieval import Retriever


@pytest.fixture
def scoped_vectors(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript("""
        CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT);
        INSERT INTO settings VALUES('epoch','1');
        CREATE TABLE documents(id INTEGER PRIMARY KEY, tenant TEXT);
        INSERT INTO documents VALUES(1,'first'),(2,'second');
        CREATE TABLE chunks(seq INTEGER PRIMARY KEY, doc INTEGER);
        CREATE TABLE vectors(seq INTEGER PRIMARY KEY, vec BLOB);
        """)
        vectors = np.random.default_rng(90).normal(size=(2306, 2)).astype("<f4")
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        # Visible IDs are gapped. Equal scores cross the block boundary.
        vectors[1023:1026] = [1, 0]
        for offset, vec in enumerate(vectors):
            for source in (1, 2):
                seq = 2 * offset + source
                db.execute("INSERT INTO chunks VALUES (?,?)", (seq, source))
                db.execute("INSERT INTO vectors VALUES (?,?)", (seq, vec.tobytes()))
        db.commit()
        reads = []

        def record(cursor, row):
            if cursor.description[0][0] == "seq":
                reads.append(row[0])
            return row

        db.row_factory = record
        yield db, reads


def ranked(retriever, db, name="first", query=(1, 0), k=7):
    return retriever._dense(db, "d.tenant=?", (name,), np.array([query], dtype="<f4"), k)


@pytest.mark.parametrize("blocks", [0, 1, 2, 3])
def test_scoped_prefix_and_exact_tail(scoped_vectors, blocks):
    db, reads = scoped_vectors
    retriever = Retriever(SimpleNamespace(encoder=object()))
    retriever._budget = blocks * 1024 * 16
    reference = Retriever(SimpleNamespace(encoder=object()))
    reference._budget = 0
    for query, k in [((1, 0), 7), ((1, 0), 1), ((0, 1), 25)]:
        expected = ranked(reference, db, query=query, k=k)
        reads.clear()
        warm = retriever._size > 0
        actual = ranked(retriever, db, query=query, k=k)
        assert list(actual.items()) == list(expected.items())
        assert reads == list(range(1, 4613, 2))[1024 * blocks if warm else 0 :]
        assert retriever._size <= retriever._budget
    reads.clear()
    assert all(seq % 2 == 0 for seq in ranked(retriever, db, "second"))
    assert reads == list(range(2, 4613, 2))
    reads.clear()
    assert all(seq % 2 for seq in ranked(retriever, db, "first"))
    assert reads == list(range(1, 4613, 2))
    db.execute("UPDATE settings SET value='2' WHERE key='epoch'")
    db.execute("UPDATE vectors SET vec=? WHERE seq=1", (np.array([1, 0], dtype="<f4").tobytes(),))
    reads.clear()
    assert ranked(retriever, db)[1] == 1.0
    assert reads == list(range(1, 4613, 2))


def test_first_block_overflow_does_not_cache_a_trailing_fragment(scoped_vectors):
    db, reads = scoped_vectors
    retriever = Retriever(SimpleNamespace(encoder=object()))
    retriever._budget = 16383
    expected = ranked(retriever, db)
    assert not retriever._cache
    reads.clear()
    assert ranked(retriever, db) == expected
    assert len(reads) == 2306
