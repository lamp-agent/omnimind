"""Late interaction over authorized evidence with sparse/dense fusion and diversification."""

from __future__ import annotations

import json
import math
import os
import re
from contextlib import closing, nullcontext
from functools import partial

import numpy as np

from . import lexical
from .candidate_cache import CandidateCache
from .embeddings import Encoder, is_e5
from .query_cache import QueryCache
from .rerank import LogitCache
from .storage import FIELDS, JOIN, hit_view, scope
from .types import Segment
from .vector_cache import VectorBlocks

_KINDS = {"text", "audio", "video", "pdf", "image"}

# Drive short seq lists by the integer primary key. With DISTINCT, SQLite
# may otherwise start at documents and walk every chunk of each visible book.
_CANDIDATE_JOIN = "chunks c CROSS JOIN documents d ON d.id=c.doc"


def _lexical(db, expression, where, params, k, *, window=True):
    """Return the exact first k authorized scores in BM25 order, including ties."""
    if window:
        # Avoid fetching two catalog rows for every matching posting. The fixed
        # prefix has the same order as a full search. Apply the entire scope in
        # SQL, before any ID or score reaches Python. Equal costs use the PK.
        # Bind k once so grants retain the full query's variable budget.
        hits = dict(
            db.execute(
                f"""WITH take(n) AS (VALUES (?)), best AS (
                       SELECT rowid AS seq, bm25(words,1.75,1.0) AS cost
                       FROM words WHERE words MATCH ?
                       ORDER BY cost, rowid LIMIT (SELECT 2*n FROM take)
                   )
                   SELECT c.seq, -best.cost
                   FROM best CROSS JOIN chunks c ON c.seq=best.seq
                   CROSS JOIN documents d ON d.id=c.doc
                   WHERE {where}
                   UNION ALL SELECT NULL, NULL FROM take WHERE (SELECT count(*) FROM best)=2*n
                   ORDER BY 2 DESC, 1 ASC LIMIT (SELECT n FROM take)""",
                [k, expression, *params],
            )
        )
        # The NULL marker sorts last. It survives only when a full prefix
        # yielded fewer than k visible hits. Then more may exist past the cut.
        if None not in hits:
            return hits
    return dict(
        db.execute(
            f"""SELECT c.seq, -bm25(words,1.75,1.0)
                FROM words JOIN chunks c ON c.seq=words.rowid JOIN documents d ON d.id=c.doc
                WHERE words MATCH ? AND {where}
                ORDER BY bm25(words,1.75,1.0),c.seq LIMIT ?""",
            [expression, *params, k],
        )
    )


def _row_scores(vecs, queries, measure=None, *, signed=False):
    """Return one independent score per row, without keeping any input vectors alive."""
    # MaxSim across media windows. A short match should survive unrelated minutes.
    similarities = (
        np.asarray(measure(vecs, queries))
        if measure is not None
        else np.einsum("ij,kj->ik", vecs, queries, optimize=False)
    )
    # Only the native dot product owns its output. A custom measure may return a
    # read-only slice into the block or reuse the same buffer for its next call.
    if measure is None and similarities.shape[1] == 1:
        scores = similarities.reshape(-1)
    else:
        scores = similarities.max(axis=1)
    if signed:
        if not np.isfinite(scores).all():
            raise RuntimeError("Nonfinite dense cosine similarity")
        np.clip(scores, -1.0, 1.0, out=scores)
    return scores


def _select_rows(ids, scores, k, *, signed):
    """Select up to k eligible rows without sorting the survivors."""
    ids = np.asarray(ids)
    floor = 0.00001
    if len(scores) > k:
        best = np.argpartition(-scores, k - 1)[:k]
        cutoff = scores[best[-1]]
        if signed or cutoff > floor:
            # Only split ties can discard a smaller sequence ID. Count exact
            # matches rather than partitioning the entire next rank as well.
            equal = scores == cutoff
            count = np.count_nonzero(equal)
            if count > 1:
                higher = best[scores[best] > cutoff]
                slots = k - len(higher)
                if count > slots:
                    tied = np.flatnonzero(equal)
                    smallest = np.argpartition(ids[tied], slots - 1)[:slots]
                    best = np.concatenate((higher, tied[smallest]))
        ids, scores = ids[best], scores[best]
    if not signed:
        keep = scores > floor
        ids, scores = ids[keep], scores[keep]
    return ids, scores


def _best_rows(block, queries, k, measure=None, *, signed=False):
    ids, vecs = block
    scores = _row_scores(vecs, queries, measure, signed=signed)
    return _select_rows(ids, scores, k, signed=signed)


def _score_block(block, queries, k, measure=None, *, signed=False):
    ids, scores = _best_rows(block, queries, k, measure, signed=signed)
    return list(zip(ids.tolist(), scores.tolist(), strict=True))


class _TopK:
    """Merge blocks by descending unrounded score, then ascending sequence ID."""

    def __init__(self, k, *, signed=False):
        self.limit = k
        self.signed = signed
        self.blocks = []

    def add(self, ids, scores):
        if len(ids):
            # Spill IDs share a buffer with the whole vector payload. Retain just
            # the IDs and the independent array produced by _row_scores.
            self.blocks.append((np.asarray(ids).copy(), scores))
            if len(self.blocks) >= 16:
                self._merge()

    def _merge(self):
        if len(self.blocks) == 1:
            ids, scores = self.blocks[0]
        else:
            ids = np.concatenate([b[0] for b in self.blocks])
            scores = np.concatenate([b[1] for b in self.blocks])
        self.blocks = [_select_rows(ids, scores, self.limit, signed=self.signed)]

    def finish(self):
        if not self.blocks:
            return {}
        self._merge()
        ids, scores = self.blocks[0]
        order = np.lexsort((ids, -scores))
        return dict(zip(ids[order].tolist(), scores[order].tolist(), strict=True))


def _sample_windows(stream, limit=32):
    """Keep both ends and compact the closest interior windows in a single pass."""
    if limit < 2:
        raise ValueError("Need room for the start and end")
    windows = []
    for index, segment in enumerate(stream):
        windows.append((index, segment))
        if len(windows) > limit:
            # Removing a point merges its two adjacent intervals. Minimize that gap.
            drop = min(
                range(1, len(windows) - 1), key=lambda i: windows[i + 1][0] - windows[i - 1][0]
            )
            windows.pop(drop)
    return [segment for _, segment in windows]


class Retriever:
    def __init__(self, kb):
        self.kb = kb
        self.query_cache = QueryCache(kb.encoder)
        self.candidate_cache = CandidateCache(self.query_cache.ttl_seconds)
        self.logit_cache = LogitCache(self.query_cache.ttl_seconds)
        self._cache = VectorBlocks(getattr(kb, "root", None))
        self._budget = max(0, int(os.getenv("OMNIMIND_CACHE_MB", "64"))) * 1024**2

    @property
    def _size(self):
        return self._cache.memory_bytes

    def close(self):
        self.candidate_cache.close()
        self._cache.close()

    def _dense(self, db, where, params, queries, k, *, signed=False, ann=None):
        # Search passes its pinned plan. Standalone scoring tools read the same
        # setting here when they do not already have a plan.
        if ann is None:
            ann = os.getenv("OMNIMIND_ANN", "exact")
        measure = getattr(self.kb.encoder, "similarities", None)

        def score(block):
            return _score_block(block, queries, k, measure, signed=signed)

        if ann == "usearch":
            from .ann import candidates

            keys = candidates(self.kb.root, db, where, params, queries, k)
            if keys is not None:
                if not keys:
                    return {}
                marks = ",".join("?" for _ in keys)
                # The candidate set is small and seq is the integer primary key.
                # Force SQLite to visit those rows first. A free join order can
                # scan every chunk in the grant before testing IN membership.
                # Reapply the complete original predicate in this same snapshot.
                rows = db.execute(
                    f"""SELECT c.seq,v.vec FROM chunks c
                        CROSS JOIN documents d ON d.id=c.doc
                        CROSS JOIN vectors v ON v.seq=c.seq
                        WHERE {where} AND c.seq IN ({marks}) ORDER BY c.seq""",
                    [*params, *keys],
                ).fetchall()
                if not rows:
                    return {}
                block = (
                    np.array([r[0] for r in rows]),
                    np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(len(rows), -1),
                )
                return dict(
                    sorted(
                        score(block),
                        key=lambda pair: (-pair[1], pair[0]),
                    )
                )
        settings = dict(
            db.execute("SELECT key,value FROM settings WHERE key IN ('epoch','catalog_id')")
        )
        key = (settings.get("catalog_id"), settings["epoch"], where, *params)
        top = _TopK(k, signed=signed)

        def consume(block):
            ids, vecs = block
            if vecs.shape[1] != queries.shape[1]:
                raise RuntimeError("Embedding dimension changed. Reindex with one encoder.")
            top.add(ids, _row_scores(vecs, queries, measure, signed=signed))

        def read(after):
            # Stream only authorized vectors from the caller's read snapshot.
            # Keep the original sequence boundaries, including holes and exclusions.
            tail = "" if after is None else " AND c.seq>?"
            bound = list(params)
            if after is not None:
                bound.append(after)
            cursor = db.execute(
                f"""SELECT v.seq,v.vec FROM vectors v WHERE v.seq IN (
                    SELECT c.seq FROM {JOIN} WHERE {where}{tail}
                ) ORDER BY v.seq""",
                bound,
            )
            while rows := cursor.fetchmany(1024):
                ids = np.fromiter((r[0] for r in rows), dtype="<i8", count=len(rows))
                matrix = np.frombuffer(b"".join(r[1] for r in rows), dtype="<f4").reshape(
                    len(rows), -1
                )
                yield ids, matrix

        self._cache.scan(key, self._budget, read, consume)
        return top.finish()

    def _queries(self, db, who, query, file, evidence_id, as_of):
        rows = []
        if file is not None:
            with closing(self.kb._extract(file)) as stream:
                sample = _sample_windows(stream)
            for start in range(0, len(sample), 8):
                batch = sample[start : start + 8]
                _, vectors = self.kb._encode_media(batch, query=True)
                rows.append(vectors)
        elif evidence_id:
            filt, params = scope(who, as_of=as_of)
            row = db.execute(
                f"""SELECT v.vec FROM {JOIN} JOIN vectors v ON c.seq=v.seq
                  WHERE {filt} AND c.id=?""",
                [*params, evidence_id],
            ).fetchone()
            if not row:
                raise KeyError("Evidence not found")
            rows.append(np.frombuffer(row[0], dtype="<f4")[None, :])
        if query:
            vector = self.kb.encode([Segment(text=query, meta={"is_query": True})])
            if rows:
                mixes = np.vstack(rows) + vector * 0.55
                return mixes / np.maximum(1e-8, np.linalg.norm(mixes, axis=1, keepdims=True))
            return vector
        return np.vstack(rows)

    def sequence(self, who, first, then, collection, limit, max_gap, as_of):
        """Find distinct, ordered windows in one source revision for two event prompts."""
        if not 1 <= limit <= 100 or not 0 <= max_gap <= 21600:
            raise ValueError("Use limit 1..100 and max_gap 0..21600 seconds")
        if (
            not first.strip()
            or not then.strip()
            or first.casefold().strip() == then.casefold().strip()
        ):
            raise ValueError("Describe two different events")
        filters = dict(collection=collection, modalities=["audio", "video"], limit=100, as_of=as_of)
        before, after = (self.kb.search(who, prompt, **filters) for prompt in (first, then))
        earlier = {h["id"]: h["score"] for h in before}
        later = {h["id"]: h["score"] for h in after}
        best = {}
        for a in before:
            doc = a["document_id"]
            if a["end"] is None or a["score"] <= 0:
                continue
            for b in after:
                if b["document_id"] != doc or b["id"] == a["id"] or b["start"] is None:
                    continue
                gap = b["start"] - a["end"]
                if gap < -1e-6 or gap > max_gap + 1e-6 or b["score"] <= 0:
                    continue
                # Discard an ambiguous pair when the same two windows support the
                # reversed sequence at least as strongly. A missing score is unobserved.
                forward = a["score"] * b["score"]
                if b["id"] in earlier and a["id"] in later:
                    if forward <= earlier[b["id"]] * later[a["id"]]:
                        continue
                score = math.sqrt(forward)
                if doc not in best or score > best[doc]["score"]:
                    best[doc] = {"first": a, "then": b, "gap": max(0.0, gap), "score": score}
        return sorted(best.values(), key=lambda item: -item["score"])[:limit]

    def search(
        self,
        who,
        query,
        file,
        collection,
        modalities,
        limit,
        mode,
        as_of,
        evidence_id,
        group_by="evidence",
        *,
        snapshot=None,
        pdf_pages=False,
        encoded=None,
    ):
        if group_by not in ("evidence", "document"):
            raise ValueError("group_by must be evidence or document")
        if not 1 <= limit <= 100:
            raise ValueError("Limit must be 1..100")
        if mode not in ("hybrid", "dense", "lexical"):
            raise ValueError("Invalid mode")
        if modalities and set(modalities) - _KINDS:
            raise ValueError("Unsupported modality")
        query = query.strip()
        if len(query) > 4096 or not (query or file or evidence_id):
            raise ValueError("Pass a query up to 4096 characters or a media reference")
        if (file and evidence_id) or (mode == "lexical" and (file or evidence_id)):
            raise ValueError("Incompatible query types")
        where, params = scope(who, collection, as_of=as_of)
        if modalities:
            where += " AND c.modality IN (" + ",".join("?" for _ in modalities) + ")"
            params.extend(modalities)
        if evidence_id:
            where += " AND c.id<>?"
            params.append(evidence_id)
        if pdf_pages:
            if modalities != ["pdf"] or group_by != "document":
                raise ValueError("Page ranking requires grouped PDF search")
            where += " AND c.page IS NOT NULL"
        words = lexical.terms(query)
        grouped = group_by == "document"
        pool = 400 if grouped else min(400, max(60, limit * 5))
        sparse = {}
        dense = {}
        sound = {}
        audio = self.kb.sound
        expert = (
            audio.mode != "off"
            and mode != "lexical"
            and not file
            and not evidence_id
            and (not modalities or bool({"audio", "video"}.intersection(modalities)))
        )
        only_audio = expert and audio.mode == "clap"
        # Keep raw E5 cosine ordering, including nonpositive matches, only for
        # vector-only searches. Hybrid retrieval and audio fusion use positive signals.
        signed = mode == "dense" and not expert and is_e5(self.kb.encoder.name)
        expression = " OR ".join('"' + v + '"' for v in words)
        transaction = self.kb.connection() if snapshot is None else nullcontext(snapshot)
        with transaction as db:
            queries = encoded
            if queries is None and mode != "lexical" and not only_audio:
                # Borrowed snapshots can contain conversation history or selected
                # revisions. The PDF page pipeline only receives a standalone prompt.
                if (
                    file is None
                    and not evidence_id
                    and as_of is None
                    and (snapshot is None or pdf_pages)
                ):
                    queries = self.query_cache.encode(self.kb, who, query, collection)
                else:
                    queries = self._queries(db, who, query, file, evidence_id, as_of)

            # Use one ANN setting for the cache decision and all pages of this search.
            ann = os.getenv("OMNIMIND_ANN", "exact")

            def collect(page_where, args, window):
                lexical_hits = {}
                semantic_hits = {}
                if words and mode != "dense" and not only_audio:
                    lexical_hits = _lexical(
                        db,
                        expression,
                        page_where,
                        args,
                        pool,
                        window=window,
                    )
                if queries is not None:
                    native_where = page_where
                    if expert:
                        # Only silent videos have visual fallback. An audio-only
                        # digital silence may still match a filename via FTS.
                        native_where += """ AND c.modality <> 'audio' AND NOT EXISTS (
                            SELECT 1 FROM audio_vectors a WHERE a.seq=c.seq AND a.vec IS NOT NULL)"""
                    semantic_hits = self._dense(
                        db, native_where, args, queries, pool, signed=signed, ann=ann
                    )
                return lexical_hits, semantic_hits

            cache_key = None
            if (
                self.candidate_cache.capacity
                and type(self.kb.encoder) is Encoder
                and not expert
                and not pdf_pages
                and file is None
                and not evidence_id
                and as_of is None
                and snapshot is None
                and encoded is None
                and ann == "exact"
            ):
                # Read the generation in the same transaction that fetches the
                # authorized evidence below. Never reuse a final response.
                request = (
                    self.kb.encoder.name,
                    query,
                    expression,
                    where,
                    params,
                    mode,
                    limit,
                    group_by,
                    signed,
                    pool,
                )
                cache_key = self.candidate_cache.key(db, who, collection, request, queries)
            excluded = set()
            sound_query = {}
            while True:
                page_where, args = where, list(params)
                if excluded:
                    if pdf_pages:
                        page_where += """ AND (c.doc,c.page) NOT IN (
                            SELECT json_extract(value,'$[0]'), json_extract(value,'$[1]')
                            FROM json_each(?))"""
                    else:
                        page_where += " AND c.doc NOT IN (SELECT value FROM json_each(?))"
                    args.append(json.dumps(sorted(excluded)))
                # Narrow scopes and later pages often need hits beyond the global prefix.
                window = not (excluded or modalities or as_of or evidence_id or snapshot)
                if cache_key is not None and not excluded:
                    lexical_hits, semantic_hits = self.candidate_cache.read(
                        cache_key, partial(collect, page_where, args, window)
                    )
                else:
                    lexical_hits, semantic_hits = collect(page_where, args, window)
                sparse.update(lexical_hits)
                if expert:
                    merged, scores = audio.score(
                        db,
                        page_where,
                        args,
                        query,
                        pool,
                        queries,
                        getattr(self.kb.encoder, "similarities", None),
                        query_cache=sound_query,
                    )
                    sound.update(scores)
                    semantic_hits.update(merged)
                    semantic_hits = dict(
                        sorted(semantic_hits.items(), key=lambda p: (-p[1], p[0]))[:pool]
                    )
                dense.update(semantic_hits)
                if not grouped or max(len(lexical_hits), len(semantic_hits)) < pool:
                    break
                # A single long book can exhaust both candidate lists. Backfill
                # from the same authorized snapshot, excluding returned groups,
                # and fuse scores once so later groups share the original scale.
                page = sorted(lexical_hits.keys() | semantic_hits.keys())
                identity = "c.doc,c.page" if pdf_pages else "c.doc"
                docs = db.execute(
                    f"""SELECT DISTINCT {identity} FROM {_CANDIDATE_JOIN} WHERE {page_where}
                        AND c.seq IN (SELECT value FROM json_each(?))""",
                    [*args, json.dumps(page)],
                )
                new = {tuple(r) if pdf_pages else r[0] for r in docs} - excluded
                if not new:
                    break
                excluded.update(new)
                if len(excluded) >= limit:
                    break

            candidates = sorted(dense.keys() | sparse.keys())
            if not candidates:
                return []
            if excluded:
                dense = dict(sorted(dense.items(), key=lambda p: (-p[1], p[0])))
                sparse = dict(sorted(sparse.items(), key=lambda p: (-p[1], p[0])))
            evidence = db.execute(
                f"""SELECT {FIELDS} FROM {_CANDIDATE_JOIN}
                  WHERE {where} AND c.seq IN (SELECT value FROM json_each(?)) ORDER BY c.seq""",
                [*params, json.dumps(candidates)],
            )
            scorer = None
            if (
                mode == "hybrid"
                and file is None
                and not evidence_id
                and as_of is None
                and snapshot is None
                and encoded is None
            ):
                scorer = self.logit_cache.scorer(who, collection, modalities, grouped)
            return _rank(
                evidence,
                query,
                words,
                dense,
                sparse,
                limit,
                mode,
                bool(file or evidence_id),
                self.kb.encoder.name.startswith("local-"),
                sound,
                grouped,
                pdf_pages,
                scorer=scorer,
            )


def _neural_sparse_weight(query: str) -> float:
    # Exact codes and quoted literals benefit from a stronger sparse signal.
    # For free-form descriptions let the trained encoder carry more weight.
    literal = re.fullmatch(r'["“].+["”]', query)
    identifier = re.fullmatch(r"[\w./:+-]{1,64}", query) and any(c.isdigit() for c in query)
    return 0.62 if literal or identifier else 0.15


def _rank(
    evidence,
    query,
    words,
    dense,
    sparse,
    limit,
    mode,
    by_media,
    handcrafted=False,
    sound=None,
    grouped=False,
    pdf_pages=False,
    *,
    scorer=None,
):
    dr = {seq: 1 / (1 + rank / 16) for rank, seq in enumerate(dense)}
    sr = {seq: 1 / (1 + rank / 16) for rank, seq in enumerate(sparse)}
    maximum = max(sparse.values(), default=1)
    ranked = []
    representatives = {}
    target = lexical.norm(query)
    neural_weight = _neural_sparse_weight(query)
    for row in evidence:
        seq = row["seq"]
        cosine = min(1.0, dense.get(seq, 0.0))
        bm25 = sparse.get(seq, 0.0)
        match = math.sqrt(bm25 / max(maximum, 1e-12))
        body = lexical.norm(row["text"] + "\n" + row["title"] + "\n" + row["tags"])
        coverage = sum(key in body for key in words) / max(1, len(words))
        phrase = float(bool(target and target in body))
        if mode == "dense":
            score = cosine
        elif mode == "lexical":
            score = match
        elif not sparse:
            score = cosine
        else:
            sparse_component = (
                0.48 * match + 0.22 * sr.get(seq, 0) + 0.23 * coverage + 0.07 * phrase
            )
            dense_component = 0.8 * cosine + 0.2 * dr.get(seq, 0)
            # The offline encoder hashes words. On longer lexical questions it adds
            # little independent evidence. Preserve rare terms and morphological matches.
            if by_media:
                weight = 0.25
            elif handcrafted and row["modality"] in ("text", "pdf"):
                weight = 0.9
                sparse_component = (
                    0.82 * match + 0.12 * sr.get(seq, 0) + 0.04 * coverage + 0.02 * phrase
                )
            else:
                weight = 0.62 if handcrafted else neural_weight
            score = weight * sparse_component + (1 - weight) * dense_component
        hit = hit_view(row, score, dense=cosine, lexical=bm25, coverage=coverage, phrase=phrase)
        if sound and seq in sound:
            hit["scores"]["audio"] = sound[seq]
        if grouped:
            # Keep only the best segment in each source revision. Ties follow
            # c.seq, as in evidence search. Reranking sees distinct documents.
            doc = hit["document_id"]
            if pdf_pages:
                doc = (doc, hit["page"])
            if doc not in representatives or hit["score"] > representatives[doc]["score"]:
                representatives[doc] = hit
        else:
            ranked.append(hit)
    if grouped:
        ranked = list(representatives.values())
    ranked.sort(key=lambda h: -h["score"])
    if mode != "hybrid":
        return ranked[:limit]
    if query and not by_media and os.getenv("OMNIMIND_RERANK_MODEL"):
        from .rerank import rerank

        ranked = rerank(query, ranked, scorer=scorer)
    if grouped:
        return ranked[:limit]
    # Only suppress near-duplicates from the same source. Another document is independent evidence.
    result = []
    rest = []
    for h in ranked:
        duplicate = False
        for prev in result:
            if h["document_id"] != prev["document_id"]:
                continue
            if h["start"] is not None and prev["start"] is not None:
                overlap = min(h["end"], prev["end"]) - max(h["start"], prev["start"])
                duplicate = overlap > 0.6 * min(h["end"] - h["start"], prev["end"] - prev["start"])
            elif h["text"] and h["text"] == prev["text"] and h["page"] == prev["page"]:
                duplicate = True
            if duplicate:
                break
        (rest if duplicate else result).append(h)
        if len(result) == limit:
            break
    return (result + rest)[:limit]
