"""On-demand image and text embeddings for complete, immutable PDF pages."""

from __future__ import annotations

import json
import sqlite3
from array import array
from collections.abc import Iterable

import numpy as np

from .types import Principal, Segment

SCHEMA = """
CREATE TABLE IF NOT EXISTS page_vectors(
    seq INTEGER PRIMARY KEY REFERENCES chunks(seq) ON DELETE CASCADE,
    encoder TEXT NOT NULL, image BLOB NOT NULL, body BLOB
);
CREATE INDEX IF NOT EXISTS pdf_chunks_by_page ON chunks(doc,page,pos) WHERE modality='pdf';
"""


def join_page(chunks: Iterable[sqlite3.Row]) -> str:
    """Reconstruct one page in position order. Offsets count Unicode code points."""
    parts = []
    previous = None
    for row in chunks:
        text = row["text"]
        meta = row["meta"]
        if not isinstance(meta, dict):
            meta = json.loads(meta)
        start, end = meta.get("char_start"), meta.get("char_end")
        if not (
            type(start) is int
            and type(end) is int
            and 0 <= start < end
            and end - start <= len(text)
        ):
            # A scanned page has no native offsets. Do not embed generated
            # captions as original text, or suppress genuine repeated lines.
            if start is None and end is None and ("ocr" in meta or "caption" in meta):
                text = meta.get("ocr", "")
            if text.strip():
                if parts:
                    parts.append("\n")
                parts.append(text)
                previous = None
            continue

        # Enrichment preserves the native text as a prefix of each chunk.
        # OCR and captions appended to it would repeat for every text window.
        native = text[: end - start]
        overlap = 0
        if previous is not None:
            left, right, old = previous
            if left <= start < right:
                count = min(end, right) - start
                if old[start - left : start - left + count] == native[:count]:
                    if end <= right:
                        continue
                    overlap = count
        if parts and not overlap and (previous is None or previous[1] != start):
            # Whitespace may have been stripped between source windows.
            parts.append("\n")
        parts.append(native[overlap:])
        previous = start, end, native
    return "".join(parts).strip()


def _valid(blob, size):
    if not isinstance(blob, bytes) or len(blob) != size:
        return False
    vector = np.frombuffer(blob, dtype="<f4").astype(np.float64)
    return bool(np.isclose(np.linalg.norm(vector), 1.0, atol=1e-4))


def _encode(kb, segment: Segment, size: int) -> bytes:
    matrix = np.asarray(kb.encode([segment]), dtype="<f4")
    if matrix.shape != (1, size // 4):
        raise RuntimeError("Unexpected page embedding dimensions")
    blob = matrix[0].tobytes()
    if not _valid(blob, size):
        raise RuntimeError("Page embedding must be a finite unit vector")
    return blob


def build_page_index(kb, who: Principal, collection: str | None = None) -> dict:
    """Index current PDF pages within the grant. Commit each page independently."""
    from .storage import JOIN, scope

    if not who.write:
        raise PermissionError("A write grant is required to index PDF pages")
    where, args = scope(who, collection)
    where += " AND d.modality='pdf' AND c.modality='pdf' AND c.page IS NOT NULL"
    encoder = kb.encoder.name
    # Pin just the immutable first chunk keys (eight bytes per page). New
    # revisions are picked up on the next run, even during a long backfill.
    with kb.connection() as db:
        cursor = db.execute(
            f"""SELECT c.seq FROM {JOIN} WHERE {where}
            AND NOT EXISTS (
                SELECT 1 FROM chunks t WHERE t.doc=c.doc AND t.modality='pdf'
                AND t.page=c.page AND t.pos<c.pos
            ) ORDER BY c.seq""",
            args,
        )
        pages = array("q", (row[0] for row in cursor))

    indexed = reused = 0
    for seq in pages:
        with kb.connection() as db:
            row = db.execute(
                f"""SELECT c.id,c.doc,c.page,length(v.vec) AS size,p.encoder,p.image,p.body
                FROM {JOIN} LEFT JOIN vectors v ON v.seq=c.seq
                LEFT JOIN page_vectors p ON p.seq=c.seq WHERE {where} AND c.seq=?""",
                [*args, seq],
            ).fetchone()
            if row is None:
                continue
            size = row["size"]
            if not size or size % 4:
                raise RuntimeError("Invalid PDF segment vector size")
            body = join_page(
                db.execute(
                    """SELECT text,meta FROM chunks WHERE doc=? AND page=?
                AND modality='pdf' ORDER BY pos""",
                    [row["doc"], row["page"]],
                )
            )
            if (
                row["encoder"] == encoder
                and _valid(row["image"], size)
                and (_valid(row["body"], size) if body else row["body"] is None)
            ):
                reused += 1
                continue
            preview = db.execute("SELECT jpeg FROM previews WHERE seq=?", (seq,)).fetchone()
            if not preview or not preview[0]:
                raise RuntimeError("Missing PDF page preview. Re-ingest the document.")

        image = _encode(kb, Segment(modality="image", image=preview[0]), size)
        text = _encode(kb, Segment(text=body), size) if body else None
        # No catalog lock or open snapshot during inference. Recheck visibility
        # and keep any result another builder published while we were encoding.
        with kb._writer, kb.connection(write=True) as db:
            indexed += db.execute(
                f"""INSERT INTO page_vectors(seq,encoder,image,body)
                SELECT c.seq,?,?,? FROM {JOIN} WHERE {where} AND c.seq=? AND c.id=?
                ON CONFLICT(seq) DO UPDATE SET
                    encoder=excluded.encoder,image=excluded.image,body=excluded.body
                WHERE page_vectors.encoder IS ? AND page_vectors.image IS ?
                    AND page_vectors.body IS ?""",
                [
                    encoder,
                    image,
                    text,
                    *args,
                    seq,
                    row["id"],
                    row["encoder"],
                    row["image"],
                    row["body"],
                ],
            ).rowcount
    return {
        "encoder": encoder,
        "total": len(pages),
        "indexed": indexed,
        "reused": reused,
        "concurrent_changes": len(pages) - indexed - reused,
    }
