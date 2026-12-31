"""Check ordered FTS5 results against a full visibility join, including ties."""

import sqlite3
from contextlib import closing

import pytest

from omnimind.core import KnowledgeBase
from omnimind.retrieval import _lexical
from omnimind.storage import SCHEMA, scope
from omnimind.types import Principal

_READER = Principal("team", frozenset({"manuals"}))


def _insert(db, doc, count, *, tenant="team", collection="manuals", retired=None, title=""):
    db.execute(
        """INSERT INTO documents(
           id,tenant,collection,source,title,version,created_at,retired_at,
           digest,suffix,tags,modality,size,segments,extractor)
           VALUES(?,?,?,?,?,1,'2025-01-01T00:00:00.000000+00:00',?,
                  'hash','.txt','[]','text',1,?,'fixture')""",
        (doc, tenant, collection, doc, title, retired, count),
    )
    db.executemany(
        """INSERT INTO chunks(id,doc,pos,modality,text,meta)
           VALUES(?,?,?,'text','amber lamp','{}')""",
        ((f"{doc}-{i}", doc, i) for i in range(count)),
    )
    db.execute(
        """INSERT INTO words(rowid,heading,body)
           SELECT seq,?,text FROM chunks WHERE doc=?""",
        (title, doc),
    )


def _compare(db, expression, k):
    where, args = scope(_READER, "manuals")
    reference = _lexical(db, expression, where, args, k, window=False)
    statements = []
    db.set_trace_callback(statements.append)
    try:
        found = _lexical(db, expression, where, args, k)
    finally:
        db.set_trace_callback(None)
    assert list(found.items()) == list(reference.items())
    assert None not in found
    calls = [s for s in statements if "words MATCH" in s]
    return list(found), len(calls)


@pytest.mark.parametrize(
    "hidden,visible,passes",
    [
        (0, 0, 1),
        (0, 2, 1),
        (4, 2, 1),
        (5, 5, 1),
        (6, 5, 2),
        (10, 0, 2),
        (11, 4, 2),
        (500, 12, 2),
    ],
)
def test_ties_across_the_cut_and_empty_results(hidden, visible, passes):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        db.row_factory = sqlite3.Row
        _insert(db, "restricted", hidden, collection="other")
        _insert(db, "permitted", visible)
        rows, calls = _compare(db, '"amber"', 5)
        assert rows == list(range(hidden + 1, hidden + 1 + min(visible, 5)))
        assert calls == passes


@pytest.mark.parametrize("k", [1, 3, 20, 60, 400])
def test_weighted_title_matches_foreign_tenants_and_revisions(k):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        _insert(db, "other", 140, tenant="elsewhere", title="jade")
        _insert(db, "low", 600)
        _insert(db, "retired", 110, retired="2026-01-01T00:00:00.000000+00:00", title="jade")
        _insert(db, "high", 15, title="jade")
        rows, _ = _compare(db, '"jade" OR "lamp"', k)
        assert rows[:15] == list(range(851, 851 + min(15, k)))
        assert rows[15:] == list(range(141, 141 + max(0, k - 15)))
        assert _compare(db, '"absent"', k) == ([], 1)


def test_grouped_search_backfills_beyond_a_long_document(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    with closing(KnowledgeBase(tmp_path / "library")) as kb:
        with kb.connection(write=True) as db:
            _insert(db, "book", 1000)
            _insert(db, "other", 3, collection="private")
            _insert(db, "guide", 1)
        hits = kb.search(_READER, "amber", mode="lexical", limit=2, group_by="document")
        assert [h["id"] for h in hits] == ["book-0", "guide-0"]
        assert all(h["scores"]["lexical"] > 0 for h in hits)


@pytest.mark.parametrize("hidden", [0, 12])
def test_same_variable_budget_as_full_join(hidden):
    with closing(sqlite3.connect(":memory:")) as db:
        db.executescript(SCHEMA)
        _insert(db, "restricted", hidden, collection="private")
        _insert(db, "permitted", 4)
        where, args = scope(Principal("team", frozenset({"manuals", "guides"})))
        db.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, len(args) + 2)
        expected = _lexical(db, '"amber"', where, args, 2, window=False)
        assert len(expected) == 2
        assert list(_lexical(db, '"amber"', where, args, 2).items()) == list(expected.items())
