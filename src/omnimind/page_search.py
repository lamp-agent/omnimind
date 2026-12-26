"""Page-level search over one authorized view of the PDF catalog."""

from __future__ import annotations

import json
import math
import threading
from array import array
from collections import Counter
from itertools import groupby

import numpy as np

from . import lexical
from .page_fusion import MAX_DEPTH, fuse
from .page_index import join_page
from .storage import FIELDS, JOIN, hit_view, scope

_PDF = " AND c.modality='pdf' AND c.page IS NOT NULL"


class _PageWords:
    """One compact postings list per term. Stream only query terms if over budget."""

    def __init__(self, rows, terms, budget):
        self.keys = []
        self.first = {}
        self.with_text = set()
        self.lengths = []
        self.postings = {}
        self.cacheable = bool(budget)
        estimate = 0
        for i, (key, parts) in enumerate(groupby(rows, lambda r: (r["doc"], r["page"]))):
            page = list(parts)
            self.keys.append(key)
            self.first[key] = page[0]["seq"]
            body = join_page(page)
            if body:
                self.with_text.add(page[0]["seq"])
            words = lexical.tokens(body)
            self.lengths.append(len(words))
            estimate += 350
            for term, count in Counter(words).items():
                if not self.cacheable and term not in terms:
                    continue
                posting = self.postings.get(term)
                if posting is None:
                    posting = self.postings[term] = array("I")
                    estimate += 250 + 4 * len(term)
                posting.extend((i, count))
                estimate += 12
            if self.cacheable and estimate > budget:
                self.cacheable = False
                self.postings = {t: v for t, v in self.postings.items() if t in terms}
        self.average = sum(self.lengths) / max(1, len(self.keys))

    def rank(self, terms):
        if not self.average:
            return []
        scores = Counter()
        for term in sorted(terms):
            posting = self.postings.get(term)
            if posting is None:
                continue
            rows = len(posting) // 2
            idf = math.log(1 + (len(self.keys) - rows + 0.5) / (rows + 0.5))
            for j in range(0, len(posting), 2):
                i, count = posting[j], posting[j + 1]
                norm = 1.2 * (0.25 + 0.75 * self.lengths[i] / self.average)
                scores[i] += idf * count * 2.2 / (count + norm)
        return [self.keys[i] for i in sorted(scores, key=lambda i: (-scores[i], i))[:MAX_DEPTH]]


def _vectors(db, kb, corpus, query, who, collection):
    # Compare the exact first chunks in this ACL snapshot. A partial backfill
    # must not give previously processed pages an extra ranking signal.
    keys = corpus.keys
    encoder = kb.encoder.name
    first = {value: key for key, value in corpus.first.items()}
    ids = json.dumps(list(first))
    total = db.execute(
        """SELECT count(*) FROM page_vectors
        WHERE encoder=? AND seq IN (SELECT value FROM json_each(?))""",
        (encoder, ids),
    ).fetchone()[0]
    if not keys or total != len(keys):
        return [], total, None
    query_vector = kb._retriever.query_cache.encode(kb, who, query, collection)
    if (
        query_vector.ndim != 2
        or query_vector.shape[0] != 1
        or not query_vector.shape[1]
        or not np.isfinite(query_vector).all()
    ):
        raise RuntimeError("Invalid page query vector")
    measure = getattr(kb.encoder, "similarities", None)

    def cos(rows):
        width = 4 * query_vector.shape[1]
        if any(not isinstance(blob, bytes) or len(blob) != width for blob in rows):
            raise RuntimeError("Invalid page vector dimensions")
        block = np.frombuffer(b"".join(rows), dtype="<f4").reshape(len(rows), -1)
        if not np.allclose(np.linalg.norm(block.astype(np.float64), axis=1), 1.0, atol=1e-4):
            raise RuntimeError("Invalid page vector norms")
        result = (
            measure(block, query_vector) if measure else np.einsum("ij,kj->ik", block, query_vector)
        )
        if result.shape != (len(rows), 1) or not np.isfinite(result).all():
            raise RuntimeError("Invalid page similarities")
        return result[:, 0].copy()

    ranking = []
    cursor = db.execute(
        """SELECT seq,image,body FROM page_vectors
        WHERE encoder=? AND seq IN (SELECT value FROM json_each(?)) ORDER BY seq""",
        (encoder, ids),
    )
    while batch := cursor.fetchmany(64):
        if any((r["body"] is not None) != (r["seq"] in corpus.with_text) for r in batch):
            raise RuntimeError("Inconsistent PDF page text coverage. Rebuild the page index.")
        images = cos([r["image"] for r in batch])
        present = [i for i, r in enumerate(batch) if r["body"] is not None]
        if present:
            images[present] += cos([batch[i]["body"] for i in present])
        for row, value in zip(batch, images, strict=True):
            if value > 2e-5:
                ranking.append((first[row["seq"]], float(value) * 0.5))
    ranking.sort(key=lambda pair: -pair[1])
    return [key for key, _ in ranking[:MAX_DEPTH]], total, query_vector


class PageSearch:
    """Cache one scoped page vocabulary. Vectors always come from this snapshot."""

    def __init__(self, kb):
        self.kb = kb
        self._cache = None
        self._lock = threading.Lock()

    def _corpus(self, db, where, params, terms):
        epoch = db.execute("SELECT value FROM settings WHERE key='epoch'").fetchone()[0]
        key = (epoch, where, *params)
        with self._lock:
            if self._cache is not None and self._cache[0] == key:
                return self._cache[1]
            self._cache = None
            rows = db.execute(
                f"""SELECT c.doc,c.page,c.seq,c.text,c.meta FROM {JOIN}
                    WHERE {where}{_PDF} ORDER BY c.seq""",
                params,
            )
            index = _PageWords(rows, terms, min(32 * 1024**2, self.kb._retriever._budget // 2))
            if index.cacheable:
                self._cache = key, index
            return index

    def search(self, who, query, *, collection, limit):
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 4096:
            raise ValueError("Expected 1..4096 characters")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Limit must be 1..100")
        query = query.strip()
        where, params = scope(who, collection)
        terms = set(lexical.tokens(query))
        with self.kb.connection() as db:
            corpus = self._corpus(db, where, params, terms)
            if not corpus.keys:
                return []
            dense, count, encoded = _vectors(db, self.kb, corpus, query, who, collection)
            hits = self.kb._retriever.search(
                who,
                query,
                file=None,
                collection=collection,
                modalities=["pdf"],
                limit=MAX_DEPTH,
                mode="hybrid",
                as_of=None,
                evidence_id=None,
                group_by="document",
                snapshot=db,
                pdf_pages=True,
                encoded=encoded,
            )
            passages = {(h["document_id"], h["page"]): h for h in hits}
            orders = [list(passages), corpus.rank(terms), dense]
            parents = {key: key[0] for order in orders for key in order}
            selected = fuse(orders, parents)[:limit]
            missing = [corpus.first[key] for key, _ in selected if key not in passages]
            if missing:
                rows = db.execute(
                    f"""SELECT {FIELDS} FROM {JOIN} WHERE {where}{_PDF}
                        AND c.seq IN (SELECT value FROM json_each(?))""",
                    [*params, json.dumps(missing)],
                )
                for row in rows:
                    passages[(row["document_id"], row["page"])] = hit_view(row, 0.0)
            result = []
            for key, rank in selected:
                h = passages[key]
                scores = dict(
                    h["scores"],
                    page_ranks=list(rank.ranks),
                    page_views_indexed=count,
                    page_count=len(corpus.keys),
                    page_support=rank.document,
                    page_direct=rank.direct,
                    page_passage_score=h["score"] if rank.ranks[0] else None,
                )
                result.append({**h, "scores": scores, "score": round(rank.score, 7)})
            return result
