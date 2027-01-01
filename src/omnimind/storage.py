"""Transactional, versioned evidence catalog. Every public read has an ACL predicate."""

from __future__ import annotations

import contextlib
import json
import sqlite3
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from time import monotonic, sleep

from filelock import FileLock

from .page_index import SCHEMA as PAGE_SCHEMA
from .types import Principal

SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    tenant TEXT NOT NULL,
    collection TEXT NOT NULL,
    source TEXT NOT NULL,
    title TEXT NOT NULL,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    retired_at TEXT,
    digest TEXT NOT NULL,
    suffix TEXT NOT NULL,
    tags TEXT NOT NULL,
    modality TEXT NOT NULL,
    size INTEGER NOT NULL,
    segments INTEGER NOT NULL,
    extractor TEXT NOT NULL,
    UNIQUE (tenant,collection,source,version)
);
CREATE UNIQUE INDEX IF NOT EXISTS current_sources
    ON documents(tenant,collection,source) WHERE retired_at IS NULL;
CREATE INDEX IF NOT EXISTS contents ON documents(digest,suffix);
CREATE TABLE IF NOT EXISTS chunks(
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    id TEXT NOT NULL UNIQUE,
    doc TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    pos INTEGER NOT NULL,
    modality TEXT NOT NULL,
    text TEXT NOT NULL,
    start REAL, end REAL, page INTEGER,
    meta TEXT NOT NULL,
    UNIQUE(doc,pos)
);
CREATE TABLE IF NOT EXISTS media_bindings(
    text_seq INTEGER NOT NULL REFERENCES chunks(seq) ON DELETE CASCADE,
    media_seq INTEGER NOT NULL REFERENCES chunks(seq) ON DELETE CASCADE,
    start INTEGER NOT NULL CHECK(start >= 0),
    end INTEGER NOT NULL CHECK(end > start),
    PRIMARY KEY(text_seq,media_seq)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS bindings_by_media ON media_bindings(media_seq,text_seq);
CREATE TABLE IF NOT EXISTS previews(
    seq INTEGER PRIMARY KEY REFERENCES chunks(seq) ON DELETE CASCADE, jpeg BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS vectors(
    seq INTEGER PRIMARY KEY REFERENCES chunks(seq) ON DELETE CASCADE, vec BLOB NOT NULL
);
CREATE TABLE IF NOT EXISTS audio_vectors(
    seq INTEGER PRIMARY KEY REFERENCES chunks(seq) ON DELETE CASCADE,
    encoder TEXT NOT NULL, vec BLOB
);
CREATE TABLE IF NOT EXISTS links(
    entity TEXT NOT NULL, seq INTEGER NOT NULL REFERENCES chunks(seq) ON DELETE CASCADE,
    PRIMARY KEY (entity,seq)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS links_seq ON links(seq);
CREATE VIRTUAL TABLE IF NOT EXISTS words USING fts5(heading,body,tokenize='porter unicode61');
CREATE TRIGGER IF NOT EXISTS drop_words AFTER DELETE ON chunks BEGIN
    DELETE FROM words WHERE rowid=old.seq;
END;
PRAGMA user_version=1;
"""

FIELDS = """c.seq,c.id,c.doc AS document_id,c.modality,c.text,c.start,c.end,c.page,c.meta,
    d.collection,d.title,d.source,d.version,d.tags,d.created_at,d.retired_at,c.pos,d.segments"""
JOIN = " chunks c JOIN documents d ON d.id=c.doc "


class RevisionChanged(RuntimeError):
    """A conditional removal was requested for a revision that is no longer current."""


class ClockNotAdvanced(RuntimeError):
    """Publication would overlap a previous revision."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds")


def publication_time(after: str | None) -> str:
    """Use an observed UTC instant strictly after the source's last change."""
    now = _utc_now()
    if not after or now > after:
        return now
    # A coarse clock or a VM time correction can repeat a tick. Bound the
    # wait under the writer lock and never invent a future publication date.
    deadline = monotonic() + 0.5
    delay = 0.001
    while (remaining := deadline - monotonic()) > 0:
        sleep(min(delay, remaining))
        now = _utc_now()
        if now > after:
            return now
        delay = min(delay * 2, 0.05)
    raise ClockNotAdvanced("Clock has not advanced since the last revision. Check UTC and retry.")


def timestamp(when: str) -> str:
    dt = datetime.fromisoformat(when)
    if dt.tzinfo is None:
        raise ValueError("as_of requires an ISO 8601 timestamp with timezone")
    return dt.astimezone(UTC).isoformat(timespec="microseconds")


def check_collection(name: str) -> str:
    if (
        not name
        or name != name.strip()
        or len(name) > 80
        or name == "*"
        or any(ord(ch) < 32 or ch in "/\\" for ch in name)
    ):
        raise ValueError("Invalid collection")
    return name


@dataclass(frozen=True, kw_only=True)
class ReadingScope(Principal):
    """A request-local subset of revisions resolved from authorized evidence."""

    revisions: tuple[str, ...]


def scope(
    who: Principal, collection: str | None = None, *, current: bool = True, as_of: str | None = None
) -> tuple[str, list]:
    if not who.tenant.strip() or not who.collections:
        raise PermissionError("No collection grant")
    conditions, args = ["d.tenant=?"], [who.tenant]
    if collection is not None:
        check_collection(collection)
        if "*" not in who.collections and collection not in who.collections:
            raise PermissionError("Collection unavailable")
        conditions.append("d.collection=?")
        args.append(collection)
    elif "*" not in who.collections:
        conditions.append("d.collection IN (" + ",".join("?" for _ in who.collections) + ")")
        args.extend(sorted(who.collections))
    if isinstance(who, ReadingScope):
        if not who.revisions or who.write:
            raise PermissionError("Expected read-only document scope")
        conditions.append("d.id IN (" + ",".join("?" for _ in who.revisions) + ")")
        args.extend(who.revisions)
    if as_of is not None:
        at = timestamp(as_of)
        conditions.append("d.created_at<=? AND (d.retired_at IS NULL OR d.retired_at>?)")
        args.extend([at, at])
    elif current:
        conditions.append("d.retired_at IS NULL")
    return " AND ".join(conditions), args


def document_view(row: sqlite3.Row) -> dict:
    out = {
        k: row[k]
        for k in (
            "id",
            "collection",
            "title",
            "source",
            "created_at",
            "modality",
            "segments",
            "version",
            "size",
            "retired_at",
        )
    }
    return {**out, "tags": json.loads(row["tags"]), "sha256": row["digest"]}


def hit_view(row: sqlite3.Row, score: float = 1.0, **scores) -> dict:
    view = {
        k: row[k]
        for k in (
            "id",
            "document_id",
            "modality",
            "text",
            "start",
            "end",
            "page",
            "collection",
            "title",
            "source",
            "version",
            "created_at",
            "pos",
        )
    }
    return {
        **view,
        "retired_at": row["retired_at"],
        "is_current": row["retired_at"] is None,
        "meta": json.loads(row["meta"]),
        "tags": json.loads(row["tags"]),
        "score": round(float(score), 7),
        "scores": scores,
    }


class Catalog:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.objects = self.root / "objects"
        self.objects.mkdir(mode=0o700, exist_ok=True)
        self._writer = FileLock(str(self.root / "ingest.lock"), timeout=120)
        with self._writer, self.connection() as db:
            if db.execute("PRAGMA user_version").fetchone()[0] not in (0, 1):
                raise RuntimeError("Unsupported catalog version")
            db.executescript(SCHEMA + PAGE_SCHEMA)

    @contextlib.contextmanager
    def connection(self, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.root / "catalog.sqlite3", timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("PRAGMA temp_store=FILE")
            if not (self.root / "catalog.sqlite3").stat().st_size:
                db.execute("PRAGMA journal_mode=WAL")
            with db:
                db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                yield db
        finally:
            db.close()

    @staticmethod
    def _by_id(db, who, doc):
        filt, params = scope(who, current=False)
        row = db.execute(
            f"SELECT d.* FROM documents d WHERE {filt} AND d.id=?", [*params, doc]
        ).fetchone()
        if not row:
            raise KeyError("Document not found")
        return row

    def document(self, who: Principal, document_id: str) -> dict:
        with self.connection() as db:
            return document_view(self._by_id(db, who, document_id))

    def documents(self, who: Principal, collection: str | None = None) -> list[dict]:
        filt, params = scope(who, collection)
        with self.connection() as db:
            return [
                document_view(r)
                for r in db.execute(
                    f"SELECT d.* FROM documents d WHERE {filt} ORDER BY d.created_at DESC,d.id",
                    params,
                )
            ]

    def segments(
        self, who: Principal, document_id: str, *, offset: int = 0, limit: int = 20
    ) -> list[dict]:
        """Walk one immutable revision in reading order."""
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("Invalid evidence page")
        with self.connection() as db:
            self._by_id(db, who, document_id)
            return [
                hit_view(row)
                for row in db.execute(
                    f"SELECT {FIELDS} FROM {JOIN} WHERE c.doc=? AND c.pos>=? ORDER BY c.pos LIMIT ?",
                    (document_id, offset, limit),
                )
            ]

    def versions(self, who: Principal, document_id: str) -> list[dict]:
        with self.connection() as db:
            row = self._by_id(db, who, document_id)
            return [
                document_view(r)
                for r in db.execute(
                    """SELECT * FROM documents WHERE tenant=? AND collection=? AND source=?
                   ORDER BY version DESC""",
                    (who.tenant, row["collection"], row["source"]),
                )
            ]

    def collections(self, who: Principal) -> list[dict]:
        filt, params = scope(who)
        with self.connection() as db:
            return [
                dict(r)
                for r in db.execute(
                    f"""SELECT d.collection AS name,
              count(*) AS documents,sum(d.segments) AS segments FROM documents d
              WHERE {filt} GROUP BY d.collection ORDER BY name""",
                    params,
                )
            ]

    def stats(self, who: Principal) -> dict:
        by_collection = self.collections(who)
        return {
            "collections": len(by_collection),
            **{key: sum(row[key] for row in by_collection) for key in ("documents", "segments")},
        }

    def content(self, who: Principal, document_id: str) -> Path:
        with self.connection() as db:
            row = self._by_id(db, who, document_id)
            return self.objects / (row["digest"] + row["suffix"])

    def preview(self, who: Principal, evidence_id: str) -> bytes:
        filt, params = scope(who, current=False)
        with self.connection() as db:
            row = db.execute(
                f"""SELECT p.jpeg FROM {JOIN} JOIN previews p ON c.seq=p.seq
            WHERE {filt} AND c.id=?""",
                [*params, evidence_id],
            ).fetchone()
            if not row:
                raise KeyError("Preview not found")
            return row[0]

    def evidence(self, who: Principal, evidence_id: str) -> dict:
        filt, params = scope(who, current=False)
        with self.connection() as db:
            row = db.execute(
                f"SELECT {FIELDS} FROM {JOIN} WHERE {filt} AND c.id=?", [*params, evidence_id]
            ).fetchone()
            if not row:
                raise KeyError("Evidence not found")
            return hit_view(row)

    @staticmethod
    def _binding_pair(db, who, text_id, media_id, *, current):
        """Resolve both ends within the caller's grant and the publication transaction."""
        filt, params = scope(who, current=current)
        rows = db.execute(
            f"""SELECT c.id,c.seq,c.modality,c.text,d.collection FROM {JOIN}
                WHERE {filt} AND c.id IN (?,?)""",
            [*params, text_id, media_id],
        )
        by_id = {row["id"]: row for row in rows}
        if text_id not in by_id or media_id not in by_id:
            raise KeyError("Evidence not found")
        text, media = by_id[text_id], by_id[media_id]
        if text["collection"] != media["collection"]:
            raise ValueError("Both segments must be in the same collection")
        if text["modality"] not in ("text", "pdf") or media["modality"] not in (
            "image",
            "audio",
            "video",
        ):
            raise ValueError(
                "Expected a text or PDF segment followed by an image, audio or video segment"
            )
        return text, media

    def bind_media(
        self, who: Principal, text_id: str, media_id: str, *, start: int, end: int
    ) -> dict:
        """Set one half-open range of Unicode code points for a pair of current segments."""
        if not who.write:
            raise PermissionError("Read-only grant")
        with self._writer, self.connection(write=True) as db:
            text, media = self._binding_pair(db, who, text_id, media_id, current=True)
            raw = text["text"]
            if (
                type(start) is not int
                or type(end) is not int
                or not 0 <= start < end <= len(raw)
                or not raw[start:end].strip()
            ):
                raise ValueError("Select a nonblank range within the stored segment text")
            db.execute(
                """INSERT INTO media_bindings(text_seq,media_seq,start,end) VALUES(?,?,?,?)
                   ON CONFLICT(text_seq,media_seq) DO UPDATE SET start=excluded.start,end=excluded.end
                   WHERE start<>excluded.start OR end<>excluded.end""",
                (text["seq"], media["seq"], start, end),
            )
        return {"text_id": text_id, "media_id": media_id, "start": start, "end": end}

    def unbind_media(self, who: Principal, text_id: str, media_id: str) -> dict:
        """Remove a binding, including one on a retired revision still in the grant."""
        if not who.write:
            raise PermissionError("Read-only grant")
        with self._writer, self.connection(write=True) as db:
            text, media = self._binding_pair(db, who, text_id, media_id, current=False)
            removed = db.execute(
                "DELETE FROM media_bindings WHERE text_seq=? AND media_seq=?",
                (text["seq"], media["seq"]),
            ).rowcount
        return {"removed": bool(removed)}

    def _attachments_for(self, db, who: Principal, evidence_id: str, limit: int) -> list[dict]:
        filt, params = scope(who, current=False)
        seed = db.execute(
            f"""SELECT c.doc,c.modality,d.collection,d.retired_at
                FROM {JOIN} WHERE {filt} AND c.id=?""",
            [*params, evidence_id],
        ).fetchone()
        if not seed:
            raise KeyError("Evidence not found")
        if seed["retired_at"] is not None or seed["modality"] not in ("text", "pdf"):
            return []

        # Each attachment must be accessible now, in the same collection as
        # the seed. Only anchors in the selected immutable revision can match.
        filt, params = scope(who, seed["collection"])
        rows = db.execute(
            f"""
            WITH eligible AS (
                SELECT t.id AS anchor_id, t.pos AS anchor_pos, t.page AS anchor_page,
                       b.start AS anchor_start, b.end AS anchor_end, t.seq AS anchor_seq, c.seq,
                       row_number() OVER (
                           PARTITION BY c.doc ORDER BY t.pos,b.start,b.end,c.pos,t.seq,c.seq
                       ) AS n
                FROM chunks t JOIN media_bindings b ON t.seq=b.text_seq
                JOIN chunks c ON c.seq=b.media_seq JOIN documents d ON c.doc=d.id
                WHERE t.doc=? AND {filt}
            )
            SELECT {FIELDS},r.anchor_id,r.anchor_start,r.anchor_end,r.anchor_pos,r.anchor_page,
                   a.text AS anchor_body
            FROM {JOIN} JOIN eligible r ON r.seq=c.seq JOIN chunks a ON a.seq=r.anchor_seq
            WHERE r.n=1
            ORDER BY r.anchor_pos,r.anchor_start,r.anchor_end,d.digest,d.source,c.doc LIMIT ?
            """,
            [seed["doc"], *params, limit],
        )
        results = []
        for row in rows:
            start, end = row["anchor_start"], row["anchor_end"]
            binding = {
                "text_id": row["anchor_id"],
                "media_id": row["id"],
                "start": start,
                "end": end,
            }
            results.append(
                hit_view(
                    row,
                    links=["attachment"],
                    binding=binding,
                    seed_id=evidence_id,
                    anchor_text=row["anchor_body"][start:end],
                    anchor_pos=row["anchor_pos"],
                    anchor_page=row["anchor_page"],
                )
            )
        return results

    def attachments(self, who: Principal, evidence_id: str, *, limit: int = 5) -> list[dict]:
        """First explicitly linked segment from each media document in source order."""
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Limit must be 1..100")
        with self.connection() as db:
            return self._attachments_for(db, who, evidence_id, limit)

    def related(self, who: Principal, evidence_id: str, limit: int = 10) -> list[dict]:
        """Read the seed, explicit bindings and inferred neighbors in one snapshot."""
        if not 1 <= limit <= 100:
            raise ValueError("Limit must be 1..100")
        filt, params = scope(who, current=False)
        with self.connection() as db:
            seed = db.execute(
                f"""SELECT c.seq,c.doc,c.pos,c.modality,d.collection,d.retired_at
                    FROM {JOIN} WHERE {filt} AND c.id=?""",
                [*params, evidence_id],
            ).fetchone()
            if not seed:
                raise KeyError("Evidence not found")
            if seed["retired_at"] is not None:
                return []

            # A binding is local to one collection even for a tenant-wide reader.
            forward = seed["modality"] in ("text", "pdf")
            src, dst = ("text_seq", "media_seq") if forward else ("media_seq", "text_seq")
            filt, params = scope(who, seed["collection"])
            direct = db.execute(
                f"""SELECT {FIELDS},b.start AS anchor_start,b.end AS anchor_end FROM {JOIN}
                    JOIN media_bindings b ON b.{dst}=c.seq
                    WHERE b.{src}=? AND {filt} ORDER BY b.{dst} LIMIT ?""",
                [seed["seq"], *params, limit],
            )
            result = []
            attached = set()
            for row in direct:
                binding = {
                    "text_id": evidence_id if forward else row["id"],
                    "media_id": row["id"] if forward else evidence_id,
                    "start": row["anchor_start"],
                    "end": row["anchor_end"],
                }
                result.append(hit_view(row, links=["attachment"], binding=binding))
                attached.add(row["seq"])
            if len(result) == limit:
                return result

            # The same pair can also share an entity. Keep the explicit witness once.
            filt, params = scope(who)
            matches = db.execute(
                f"""
            WITH neighbors AS (
                SELECT b.seq, json_group_array(b.entity) AS shared, count(*) AS strength
                FROM links a JOIN links b ON a.entity=b.entity
                WHERE a.seq=? AND a.seq<>b.seq GROUP BY b.seq
                UNION ALL
                SELECT seq,'[]',1 FROM chunks WHERE doc=? AND abs(pos-?)=1
            )
            SELECT {FIELDS},n.shared,max(n.strength) AS strength FROM {JOIN}
            JOIN neighbors n ON c.seq=n.seq WHERE {filt} GROUP BY c.seq
            ORDER BY (c.doc<>?) DESC, strength DESC,c.seq LIMIT ?
            """,
                [seed["seq"], seed["doc"], seed["pos"], *params, seed["doc"], limit],
            )
            for row in matches:
                if row["seq"] not in attached:
                    result.append(
                        hit_view(
                            row,
                            row["strength"] / (1 + row["strength"]),
                            links=json.loads(row["shared"]),
                        )
                    )
                    if len(result) == limit:
                        break
            return result

    def delete(self, who: Principal, document_id: str, *, if_current: bool = False) -> None:
        """Delete a complete lineage, avoiding resurrection of older evidence."""
        if not who.write:
            raise PermissionError("Read-only grant")
        with self._writer:
            unreferenced = []
            with self.connection(write=True) as db:
                row = self._by_id(db, who, document_id)
                # Compare the caller's selected revision in the same transaction
                # that removes the lineage. An earlier UI check can become stale.
                if if_current and row["retired_at"] is not None:
                    raise RevisionChanged("Document changed. Refresh before deleting.")
                key = who.tenant, row["collection"], row["source"]
                where = " WHERE tenant=? AND collection=? AND source=?"
                blobs = db.execute(
                    "SELECT DISTINCT digest,suffix FROM documents" + where, key
                ).fetchall()
                db.execute("DELETE FROM documents" + where, key)
                for digest, suffix in blobs:
                    if not db.execute(
                        "SELECT 1 FROM documents WHERE digest=? AND suffix=?", [digest, suffix]
                    ).fetchone():
                        unreferenced.append(self.objects / (digest + suffix))
                db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='epoch'")
            for path in unreferenced:
                with contextlib.suppress(PermissionError):
                    path.unlink(missing_ok=True)

    def close(self):
        """Connections are scoped to the transaction, not retained between calls."""
