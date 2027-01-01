"""Streaming extraction, atomic publication and authenticated retrieval."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from itertools import islice, zip_longest
from pathlib import Path
from uuid import uuid4

import numpy as np

from . import lexical, media
from .answer import answer
from .audio_index import SoundIndex
from .embeddings import Encoder, is_e5
from .enrich import Enricher
from .originals import InvalidOriginal, Originals
from .storage import Catalog, RevisionChanged, document_view, publication_time, scope
from .types import Principal, Segment

_RGB_SUFFIX = "/photo-rgb-v1"


def _batches(items: Iterator[Segment], size: int = 8):
    while batch := list(islice(items, size)):
        yield batch


class KnowledgeBase(Catalog):
    def __init__(self, root: Path, *, encoder=None, enricher=None):
        super().__init__(root)
        self.encoder = encoder if encoder is not None else Encoder()
        image_input = os.getenv("OMNIMIND_IMAGE_INPUT", "jpeg")
        if image_input not in {"jpeg", "rgb"}:
            raise ValueError("OMNIMIND_IMAGE_INPUT must be jpeg or rgb")
        self._rgb_images = image_input == "rgb"
        self._photo_inputs = self.encoder.name.startswith(
            ("gemma2:768:v1:", "joint-v1:gemma2:768:v1:")
        ) or is_e5(self.encoder.name)
        if self._rgb_images and not self._photo_inputs:
            raise ValueError("OMNIMIND_IMAGE_INPUT=rgb requires local EmbeddingGemma 2 or E5-Omni")
        self.enricher = enricher if enricher is not None else Enricher()
        self._model = threading.RLock()
        self.sound = SoundIndex()
        self._extractor = "v1/" + self.enricher.name
        with self.connection(write=True) as db:
            db.execute("INSERT OR IGNORE INTO settings VALUES('epoch','0')")
            db.execute("INSERT OR IGNORE INTO settings VALUES('catalog_id',?)", (uuid4().hex,))
            db.execute("INSERT OR IGNORE INTO settings VALUES('encoder',?)", (self.encoder.name,))
            identity = dict(
                db.execute("SELECT key,value FROM settings WHERE key IN ('catalog_id','encoder')")
            )
            self._catalog_id = identity["catalog_id"]
            if identity["encoder"] != self.encoder.name:
                raise ValueError("Encoder mismatch. Reindex into a new OMNIMIND_HOME.")
        from .page_search import PageSearch
        from .retrieval import Retriever

        self._retriever = Retriever(self)
        self._pages = PageSearch(self)

    def ready(self) -> bool:
        """Check the live catalog identity and object directory without creating a new database."""
        uri = (self.root / "catalog.sqlite3").as_uri() + "?mode=ro"
        try:
            with os.scandir(self.objects) as entries:
                next(entries, None)
            with closing(sqlite3.connect(uri, uri=True, timeout=0.25)) as db:
                db.execute("BEGIN")
                if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                    return False
                db.execute("SELECT seq FROM chunks LIMIT 1").fetchone()
                identity = dict(
                    db.execute(
                        "SELECT key,value FROM settings WHERE key IN ('catalog_id','encoder')"
                    )
                )
                return identity == {"catalog_id": self._catalog_id, "encoder": self.encoder.name}
        except (OSError, sqlite3.Error):
            return False

    def close(self):
        """Dispose of temporary vector files after active readers finish."""
        self._retriever.close()
        super().close()

    def encode(self, inputs: list[Segment]) -> np.ndarray:
        with self._model:
            return self.encoder.encode(inputs)

    def photo_status(self, who: Principal) -> dict | None:
        """Count current standalone image files in the caller's authorized collections."""
        if not self._photo_inputs:
            return None
        where, params = scope(who)
        with self.connection() as db:
            total, rgb = db.execute(
                f"""SELECT COUNT(*), COUNT(*) FILTER (WHERE d.extractor GLOB ?)
                    FROM documents d WHERE {where} AND d.modality='image'""",
                ["*" + _RGB_SUFFIX, *params],
            ).fetchone()
        return {"mode": "rgb" if self._rgb_images else "jpeg", "rgb": rgb, "jpeg": total - rgb}

    def _extract(self, path):
        if self._rgb_images:
            return media.extract(path, rgb_images=True)
        return media.extract(path)

    def _encode_media(self, batch: list[Segment], *, query: bool = False):
        """Keep lossless pixels out of enrichment, previews and stored metadata."""
        lossless = any(seg.encoder_image is not None for seg in batch)
        clean = [replace(seg, encoder_image=None) for seg in batch] if lossless else batch
        with self._model:
            if not query or os.getenv("OMNIMIND_ENRICH_QUERIES") == "1":
                clean = self.enricher.enrich(clean)
            if query:
                for segment in clean:
                    segment.meta["is_query"] = True
            inputs = clean
            if lossless:
                inputs = [
                    replace(seg, image=raw.encoder_image) if raw.encoder_image is not None else seg
                    for seg, raw in zip(clean, batch, strict=True)
                ]
            return clean, self.encode(inputs)

    def _stage(self, db, path, title, tags):
        # Temp tables spill to disk and don't hold the catalog's write lock during inference.
        db.execute("""CREATE TEMP TABLE batch(
          pos INTEGER PRIMARY KEY, id TEXT, modality TEXT, text TEXT, start REAL, end REAL,
          page INTEGER,meta TEXT,image BLOB,vec BLOB,terms TEXT,links TEXT,sound BLOB)""")
        count = 0
        with closing(self._extract(path)) as source:
            for batch in _batches(source):
                with self._model:
                    sounds = self.sound.encode(batch)
                    enhanced, vectors = self._encode_media(batch)
                for segment, vector, sound in zip(enhanced, vectors, sounds, strict=True):
                    db.execute(
                        "INSERT INTO batch VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            count,
                            uuid4().hex,
                            segment.modality,
                            segment.text,
                            segment.start,
                            segment.end,
                            segment.page,
                            json.dumps(segment.meta, ensure_ascii=False, allow_nan=False),
                            segment.image,
                            vector.astype("<f4", copy=False).tobytes(),
                            " ".join(lexical.tokens(segment.text)),
                            json.dumps(
                                lexical.entities(title + "\n" + segment.text, tags),
                                ensure_ascii=False,
                            ),
                            sound,
                        ),
                    )
                    count += 1
        if not count:
            raise ValueError("No indexable segments")
        return count

    def _extractor_for(self, kind: str, suffix: str = "", *, legacy_captions=False) -> str:
        if self._rgb_images and kind == "image":
            return self._extractor + _RGB_SUFFIX
        version = self._extractor
        if not legacy_captions and (suffix == ".vtt" or kind in {"audio", "video"}):
            version += "/caption-turns-v2"
        if kind in {"audio", "video"} and getattr(self.enricher, "asr", None):
            version += "/asr-alignment-v2"
        return version

    def _same_extraction(self, db: sqlite3.Connection, row: sqlite3.Row) -> bool:
        """Keep uncaptioned recordings when only the subtitle parser has changed."""
        kind, suffix = row["modality"], row["suffix"]
        if row["extractor"] == self._extractor_for(kind, suffix):
            return True
        if kind not in {"audio", "video"} or row["extractor"] != self._extractor_for(
            kind, suffix, legacy_captions=True
        ):
            return False
        return not db.execute(
            "SELECT 1 FROM chunks WHERE doc=? AND json_array_length(meta, '$.subtitles') > 0 LIMIT 1",
            (row["id"],),
        ).fetchone()

    def ingest(
        self,
        who: Principal,
        path: Path,
        collection: str,
        *,
        title: str | None = None,
        source: str | None = None,
        tags: list[str] | None = None,
        keep_tags: bool = False,
        keep_title: bool = False,
        if_collection_empty: bool = False,
        _originals: Originals | None = None,
        _before_publish: Callable[[sqlite3.Connection, sqlite3.Row | None, str], None]
        | None = None,
    ) -> dict:
        if not who.write:
            raise PermissionError("Read-only grant")
        scope(who, collection)
        path = Path(path)
        kind = media.modality_for(path)
        title = (title or path.name).strip()
        source = (source or path.name).strip()
        if any(not v or len(v) > 512 or "\x00" in v for v in (title, source)):
            raise ValueError("Title and source must contain 1..512 characters")
        if keep_tags and tags:
            raise ValueError("Cannot supply tags while keeping existing tags")
        if tags and (len(tags) > 48 or any(not t.strip() or len(t) > 80 for t in tags)):
            raise ValueError("Invalid tags")
        tags = list(dict.fromkeys(t.strip() for t in (tags or [])))
        suffix = path.suffix.lower()
        extractor = self._extractor_for(kind, suffix)
        if path.is_symlink() or not path.is_file():
            raise ValueError("Expected a regular file")
        originals = _originals or Originals(self.objects, full=True)
        if originals.root != self.objects:
            raise ValueError("Originals must belong to this library")
        key = (who.tenant, collection, source)
        current = """SELECT * FROM documents WHERE tenant=? AND collection=? AND source=?
                        AND retired_at IS NULL"""

        def read_head(db: sqlite3.Connection) -> sqlite3.Row | None:
            if not if_collection_empty:
                return db.execute(current, key).fetchone()
            if db.execute(
                """SELECT 1 FROM documents WHERE tenant=? AND collection=?
                   AND retired_at IS NULL LIMIT 1""",
                key[:2],
            ).fetchone():
                raise RevisionChanged("Collection already has documents")
            return None

        digest = hashlib.sha256()
        size = 0
        with tempfile.TemporaryDirectory(dir=self.root, prefix="stage-") as tmp:
            copy = Path(tmp) / ("input" + suffix)
            with path.open("rb") as reader, copy.open("wb") as writer:
                while chunk := reader.read(1024 * 1024):
                    size += len(chunk)
                    if size > media.Limits().file_bytes:
                        raise ValueError("File too large")
                    digest.update(chunk)
                    writer.write(chunk)
            signature = digest.hexdigest()

            def unchanged(old):
                if old is None or (
                    old["digest"],
                    old["suffix"],
                    old["title"],
                    old["tags"],
                ) != (signature, suffix, title, encoded):
                    return False
                if not self._same_extraction(db, old):
                    return False
                if old["size"] != size:
                    raise InvalidOriginal
                return originals.check(signature, suffix, size, verify=True)

            with self.connection() as db:
                old = read_head(db)
                previous = old["id"] if old else None
                if old and keep_tags:
                    tags = json.loads(old["tags"])
                if old and keep_title:
                    title = old["title"]
                encoded = json.dumps(tags, ensure_ascii=False)
                if unchanged(old):
                    return document_view(old)
                # Hash reusable originals before expensive extraction and outside the
                # writer lock. Check their identity again at publication.
                originals.check(signature, suffix, size, required=False, verify=True)
                count = self._stage(db, copy, title, tags)
                # Keep TEMP batch, drop any stale read snapshot, serialize publication only.
                db.commit()
                with self._writer:
                    db.execute("BEGIN IMMEDIATE")
                    old = read_head(db)
                    # Staged headings and entity links depend on the inherited metadata.
                    if (keep_tags or keep_title) and previous != (old["id"] if old else None):
                        raise RevisionChanged("Document changed. Refresh before uploading.")
                    if unchanged(old):
                        return document_view(old)
                    if old:
                        now = publication_time(old["created_at"])
                        version = old["version"] + 1
                        db.execute("UPDATE documents SET retired_at=? WHERE id=?", (now, old["id"]))
                    else:
                        # A source may have been withdrawn, leaving only historical revisions.
                        prior = db.execute(
                            """SELECT version,retired_at FROM documents
                            WHERE tenant=? AND collection=? AND source=?
                            ORDER BY version DESC LIMIT 1""",
                            key,
                        ).fetchone()
                        now = publication_time(prior["retired_at"] if prior else None)
                        version = prior["version"] + 1 if prior else 1
                    doc = uuid4().hex
                    db.execute(
                        """INSERT INTO documents
                      (id,tenant,collection,source,title,version,created_at,digest,suffix,tags,
                       modality,size,segments,extractor) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            doc,
                            *key,
                            title,
                            version,
                            now,
                            signature,
                            suffix,
                            encoded,
                            kind,
                            size,
                            count,
                            extractor,
                        ),
                    )
                    if _before_publish is not None:
                        # A folder import must claim the revision in this transaction or roll back.
                        _before_publish(db, old, doc)
                    db.execute(
                        """INSERT INTO chunks(id,doc,pos,modality,text,start,end,page,meta)
                         SELECT id,?,pos,modality,text,start,end,page,meta FROM batch ORDER BY pos""",
                        (doc,),
                    )
                    joins = " FROM batch b JOIN chunks c ON c.id=b.id "
                    db.execute("INSERT INTO vectors SELECT c.seq,b.vec" + joins)
                    if self.sound.mode != "off":
                        db.execute(
                            "INSERT INTO audio_vectors SELECT c.seq,?,b.sound"
                            + joins
                            + "WHERE c.modality IN ('audio','video')",
                            (self.sound.encoder.name,),
                        )
                    db.execute(
                        "INSERT INTO previews SELECT c.seq,b.image"
                        + joins
                        + "WHERE image IS NOT NULL"
                    )
                    db.execute(
                        "INSERT INTO links SELECT j.value,c.seq"
                        + joins
                        + "JOIN json_each(b.links) j"
                    )
                    head = " ".join(lexical.tokens(" ".join([title, *tags])))
                    db.execute(
                        "INSERT INTO words(rowid,heading,body) SELECT c.seq,?,b.terms" + joins,
                        (head,),
                    )
                    db.execute(
                        "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='epoch'"
                    )
                    if not originals.check(signature, suffix, size, required=False, verify=True):
                        # A missing file shared by other sources or historical revisions
                        # is an integrity error. Only publish a genuinely new original.
                        if db.execute(
                            "SELECT 1 FROM documents WHERE digest=? AND suffix=? AND id<>? LIMIT 1",
                            (signature, suffix, doc),
                        ).fetchone():
                            raise InvalidOriginal
                        os.replace(copy, self.objects / (signature + suffix))
                    result = document_view(self._by_id(db, who, doc))
                    db.commit()
                    return result

    def search(
        self,
        who: Principal,
        query: str = "",
        *,
        media: Path | None = None,
        collection: str | None = None,
        modalities: list[str] | None = None,
        limit: int = 10,
        mode: str = "hybrid",
        as_of: str | None = None,
        evidence_id: str | None = None,
        group_by: str = "evidence",
    ) -> list[dict]:
        return self._retriever.search(
            who, query, media, collection, modalities, limit, mode, as_of, evidence_id, group_by
        )

    def search_history(
        self,
        who: Principal,
        query: str,
        *,
        prior_questions: list[str],
        collection: str | None = None,
        limit: int = 5,
    ) -> list[dict]:
        """Search with up to three earlier user questions, supplied oldest first."""
        from .followup import search_history

        return search_history(self, who, query, collection, limit, prior_questions)

    def search_sources(
        self,
        who: Principal,
        query: str,
        *,
        context_ids: list[str],
        collection: str | None = None,
        limit: int = 5,
        include_other_sources: bool = False,
    ) -> list[dict]:
        """Search cited revisions, optionally mixing in other authorized sources."""
        from .followup import search_sources

        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 4096:
            raise ValueError("Expected 1..4096 characters")
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Limit must be 1..100")
        return search_sources(
            self, who, query.strip(), collection, limit, context_ids, include_other_sources
        )

    def search_pages(
        self, who: Principal, query: str, *, collection: str | None = None, limit: int = 5
    ) -> list[dict]:
        """Return the strongest passage per ranked PDF page in one snapshot."""
        return self._pages.search(who, query, collection=collection, limit=limit)

    def search_with_attachments(
        self,
        who: Principal,
        query: str,
        *,
        collection: str | None = None,
        limit: int = 5,
        attachment_limit: int = 5,
    ) -> dict:
        """Find distinct documents, then share a separate attachment budget across them."""
        if not isinstance(query, str) or not 1 <= len(query.strip()) <= 4096:
            raise ValueError("Expected 1..4096 characters")
        if type(limit) is not int or not 1 <= limit <= 20:
            raise ValueError("Limit must be 1..20")
        if type(attachment_limit) is not int or not 1 <= attachment_limit <= 10:
            raise ValueError("Attachment limit must be 1..10")
        with self.connection() as db:
            hits = self._retriever.search(
                who,
                query.strip(),
                file=None,
                collection=collection,
                # A sound-only search cannot seed explicit text attachments.
                modalities=["text", "pdf"] if self.sound.mode == "clap" else None,
                limit=limit,
                mode="hybrid",
                as_of=None,
                evidence_id=None,
                group_by="document",
                snapshot=db,
            )
            used = {h["document_id"] for h in hits}
            # Exclude media already exposed in search *before* spending any slots.
            # Each candidate list contains at most one item per document.
            budget = attachment_limit + sum(
                h["modality"] in ("image", "audio", "video") for h in hits
            )
            pages = [
                [
                    item
                    for item in self._attachments_for(db, who, h["id"], budget)
                    if item["document_id"] not in used
                ][:attachment_limit]
                for h in hits
                if h["modality"] in ("text", "pdf")
            ]
        attachments = []
        for layer in zip_longest(*pages):
            for item in layer:
                if item is None or item["document_id"] in used:
                    continue
                used.add(item["document_id"])
                attachments.append(item)
                if len(attachments) == attachment_limit:
                    return {"hits": hits, "attachments": attachments}
        return {"hits": hits, "attachments": attachments}

    def moments(
        self,
        who: Principal,
        query: str,
        *,
        collection: str | None = None,
        limit: int = 5,
        max_gap: float = 3,
        min_query_score: float | None = None,
        as_of: str | None = None,
    ) -> list[dict]:
        """Locate a single event or short sequence, retaining each contributing segment."""
        from .moments import search

        return search(self, who, query, collection, limit, max_gap, as_of, min_query_score)

    def sequence(
        self,
        who: Principal,
        first: str,
        then: str,
        *,
        collection: str | None = None,
        limit: int = 10,
        max_gap: float = 60,
        as_of: str | None = None,
    ) -> list[dict]:
        """Retrieve two events in order across separate time windows of the same revision."""
        return self._retriever.sequence(who, first, then, collection, limit, max_gap, as_of)

    def perceive(
        self,
        who: Principal,
        query: str,
        *,
        collection: str | None = None,
        limit: int = 4,
        media: Path | None = None,
        evidence_id: str | None = None,
        evidence_ids: list[str] | None = None,
        choices: list[str] | None = None,
    ) -> dict:
        """Re-open authorized media before answering with a configured multimodal model."""
        from .perception import perceive

        return perceive(
            self,
            who,
            query,
            collection=collection,
            limit=limit,
            media=media,
            evidence_id=evidence_id,
            evidence_ids=evidence_ids,
            choices=choices,
        )

    def answer(
        self,
        who: Principal,
        query: str,
        *,
        collection: str | None = None,
        limit: int = 6,
        context_ids: list[str] | None = None,
    ) -> dict:
        if context_ids is not None:
            from .followup import follow_up

            return follow_up(self, who, query, collection, limit, context_ids)
        return answer(self, who, query, collection=collection, limit=limit)
