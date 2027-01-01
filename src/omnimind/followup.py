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


def history_queries(query: str, prior_questions: list[str]) -> tuple[str, str]:
    """Receive questions in conversation order. Give the current question first priority."""
    if not isinstance(prior_questions, list) or not 1 <= len(prior_questions) <= 3:
        raise ValueError("Provide 1..3 prior user questions in chronological order")
    questions = [query, *reversed(prior_questions)]
    if any(not isinstance(q, str) or not q.strip() for q in questions):
        raise ValueError("Each question must be a nonblank string")
    expanded = "\n".join(q.strip() for q in questions)
    if len(expanded) > 2048:
        raise ValueError("Questions including line separators must fit within 2048 characters")
    return query.strip(), expanded


def search_history(kb, who, query, collection, limit, prior_questions):
    """Mix a current-only ranking with an explicit user-only query, in one read snapshot."""
    if type(limit) is not int or not 1 <= limit <= 10:
        raise ValueError("Limit must be 1..10")
    current, expanded = history_queries(query, prior_questions)
    with kb.connection() as db:
        view = _ReadingView(kb, db, who)
        direct = view.search(who, current, collection=collection, limit=limit)
        contextual = (
            view.search(who, expanded, collection=collection, limit=limit) if limit > 2 else []
        )
    question_rank = {h["id"]: i for i, h in enumerate(direct, 1)}
    history_rank = {h["id"]: i for i, h in enumerate(contextual, 1)}
    results = {}
    for hit in (*direct[:2], *contextual, *direct[2:]):
        key = hit["id"]
        if key in results:
            continue
        results[key] = {
            **hit,
            "scores": dict(
                hit["scores"],
                question_rank=question_rank.get(key),
                history_rank=history_rank.get(key),
            ),
        }
        if len(results) == limit:
            break
    return list(results.values())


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
        # Keep the chosen revisions and the exact-field check on this transaction.
        result = answer(
            view, reader, query, collection=collection, limit=limit, record_source=(kb, view._db)
        )
        if any(hit["document_id"] not in reader.revisions for hit in result["citations"]):
            raise RuntimeError("Unexpected citation outside the selected sources")
        return result
