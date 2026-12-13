"""Resolve cited revisions once per turn and restrict every reader to that snapshot."""

from __future__ import annotations

from contextlib import contextmanager, nullcontext

from .answer import answer
from .storage import JOIN, Catalog, ReadingScope, scope
from .types import Segment


class _Snapshot(Catalog):
    """Borrow a transaction without opening a new catalog or acquiring a writer."""

    def __init__(self, db):
        self._db = db

    def connection(self, write=False):
        if write:
            raise PermissionError("Read-only follow-up")
        return nullcontext(self._db)


class _ReadingView:
    """Expose only the calls the readers need, using the same transaction for every hop."""

    def __init__(self, kb, db, reader):
        self.encoder = kb.encoder
        self._retriever = kb._retriever
        self._db = db
        self._reader = reader
        snapshot = _Snapshot(db)
        self.related = snapshot.related
        self.segments = snapshot.segments

    def search(self, who, query, *, collection=None, limit=10, mode="hybrid"):
        if who != self._reader:
            raise PermissionError("Different reading scope")
        return self._retriever.search(
            who,
            query,
            file=None,
            collection=collection,
            modalities=None,
            limit=limit,
            mode=mode,
            as_of=None,
            evidence_id=None,
            snapshot=self._db,
        )


@contextmanager
def selected_sources(kb, who, collection, context_ids):
    """Resolve at most one citation per current revision in the caller's read snapshot."""
    if (
        not isinstance(context_ids, list)
        or not 1 <= len(context_ids) <= 6
        or any(not isinstance(eid, str) or not eid.strip() or len(eid) > 128 for eid in context_ids)
        or len(set(context_ids)) != len(context_ids)
    ):
        raise ValueError("Provide 1..6 distinct evidence IDs")
    where, params = scope(who, collection)
    marks = ",".join("?" for _ in context_ids)
    with kb.connection() as db:
        rows = db.execute(
            f"SELECT c.id,c.doc FROM {JOIN} WHERE {where} AND c.id IN ({marks})",
            [*params, *context_ids],
        ).fetchall()
        if len(rows) != len(context_ids):
            raise KeyError("Source unavailable")
        revisions = tuple(sorted({row["doc"] for row in rows}))
        if len(revisions) != len(context_ids):
            raise ValueError("Select one citation per source")
        reader = ReadingScope(
            tenant=who.tenant, collections=who.collections, subject=who.subject, revisions=revisions
        )
        yield _ReadingView(kb, db, reader), reader


def blend_sources(wide, inside, limit):
    """Keep the global leader, then up to two source hits. Deduplicate before truncation."""
    global_rank = {hit["id"]: i for i, hit in enumerate(wide, 1)}
    context_rank = {hit["id"]: i for i, hit in enumerate(inside, 1)}
    seen = set()
    out = []
    for section in (wide[:1], inside[:2], wide[1:], inside[2:]):
        for hit in section:
            key = hit["id"]
            if key in seen:
                continue
            seen.add(key)
            out.append(
                {
                    **hit,
                    "scores": dict(
                        hit["scores"],
                        global_rank=global_rank.get(key),
                        context_rank=context_rank.get(key),
                    ),
                }
            )
            if len(out) == limit:
                return out
    return out


def search_sources(kb, who, query, collection, limit, context_ids, include_other_sources):
    if type(include_other_sources) is not bool:
        raise ValueError("Expected a boolean include_other_sources")
    with selected_sources(kb, who, collection, context_ids) as (view, reader):
        if not include_other_sources:
            return view.search(reader, query, collection=collection, limit=limit)
        # Validate every seed first. Reuse the same transaction and query embedding
        # for both lists. No other collection is added to the user's original scope.
        encoded = (
            None
            if kb.sound.mode == "clap"
            else kb.encode([Segment(text=query, meta={"is_query": True})])
        )

        def hits(grant):
            return kb._retriever.search(
                grant,
                query,
                file=None,
                collection=collection,
                modalities=None,
                limit=limit,
                mode="hybrid",
                as_of=None,
                evidence_id=None,
                snapshot=view._db,
                encoded=encoded,
            )

        inside = hits(reader)
        wide = hits(who)
        return blend_sources(wide, inside, limit)


def follow_up(kb, who, query, collection, limit, context_ids):
    """Read complete, current revisions. Prior messages never become source material."""
    with selected_sources(kb, who, collection, context_ids) as (view, reader):
        result = answer(view, reader, query, collection=collection, limit=limit)
        if any(hit["document_id"] not in reader.revisions for hit in result["citations"]):
            raise RuntimeError("Unexpected citation outside the selected sources")
        return result
