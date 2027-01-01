"""Read-only consistency checks for authorized source revisions and evidence."""

from __future__ import annotations

import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import numpy as np

from .media import SUPPORTED_EXTENSIONS
from .originals import Changed, _fingerprint, _read_path
from .page_index import _valid as valid_page_vector
from .page_index import join_page
from .storage import scope
from .types import Principal


def _page_parts(db, doc, page):
    # The caller already scoped this immutable document ID. Use the
    # pdf_chunks_by_page index so each page reads just its own chunks.
    # Decode here so corrupt UTF-8 is reported for this page alone.
    for text, meta in db.execute(
        """SELECT CAST(text AS BLOB), CAST(meta AS BLOB) FROM chunks
           WHERE doc=? AND page=? AND modality='pdf' ORDER BY pos""",
        (doc, page),
    ):
        info = json.loads(meta.decode("utf8"))
        if not isinstance(info, dict) or not isinstance(info.get("ocr", ""), str):
            raise ValueError("Invalid PDF page metadata")
        yield {"text": text.decode("utf8"), "meta": info}


def _verify_pages(db, where, params, quick, issue):
    # Pages are indexed on demand. Missing rows (or the whole table in an
    # older library) are valid. Check only rows tied to authorized revisions.
    if not db.execute(
        "SELECT 1 FROM sqlite_schema WHERE name='page_vectors' AND type='table'"
    ).fetchone():
        return 0
    count = 0
    for doc, page, first, encoder, expected, size, image, body in db.execute(
        f"""SELECT c.doc,c.page,
            d.modality='pdf' AND d.suffix='.pdf' AND c.modality='pdf'
            AND typeof(c.page)='integer' AND c.page>=1 AND NOT EXISTS (
                SELECT 1 FROM chunks t WHERE t.doc=c.doc AND t.modality='pdf'
                AND t.page=c.page AND t.pos<c.pos
            ), p.encoder, (SELECT value FROM settings WHERE key='encoder'),
            length(v.vec),p.image,p.body
            FROM documents d JOIN chunks c ON c.doc=d.id
            JOIN page_vectors p ON p.seq=c.seq LEFT JOIN vectors v ON v.seq=c.seq
            WHERE {where}""",
        params,
    ):
        count += 1
        if not first:
            issue("invalid_page_reference", doc)
        elif not quick:
            try:
                has_text = bool(join_page(_page_parts(db, doc, page)))
            except (ValueError, RecursionError):
                issue("invalid_page_metadata", doc)
            else:
                if has_text and body is None:
                    issue("missing_page_body", doc)
                elif not has_text and body is not None:
                    issue("unexpected_page_body", doc)
        if not isinstance(encoder, str) or not encoder.strip() or encoder != expected:
            issue("page_encoder", doc)
        for channel, blob in (("image", image), ("body", body)):
            if channel == "body" and blob is None:
                continue
            if not isinstance(blob, bytes) or not blob or len(blob) % 4:
                issue(f"invalid_page_{channel}_vector", doc)
            elif size is not None and len(blob) != size:
                issue(f"page_{channel}_dimension", doc)
            elif not quick and not valid_page_vector(blob, len(blob)):
                issue(f"page_{channel}_vector_norm", doc)
    return count


def verify(
    root: Path,
    who: Principal,
    collection: str | None = None,
    *,
    quick=False,
    require_nonempty=False,
) -> dict:
    """Inspect a consistent SQLite snapshot without loading encoders or editing a library."""
    where, params = scope(who, collection, current=False)
    root = root.resolve()
    catalog = root / "catalog.sqlite3"
    if not catalog.is_file():
        raise ValueError("Library not found")
    objects = root / "objects"
    if objects.is_symlink() or objects.resolve() != objects:
        raise ValueError("Expected a local objects directory")
    failures = Counter()
    examples = []
    revisions = chunks = 0
    sound_rows = audible = bindings = 0
    sound_dimensions = {}
    dimension = None

    def issue(code: str, record: str):
        failures[code] += 1
        if len(examples) < 20:
            examples.append({"issue": code, "document_id": record})

    try:
        with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Unsupported catalog version")
            # Older base libraries need no migration for read-only verification.
            page_rows = _verify_pages(db, where, params, quick, issue)
            has_sound = db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='audio_vectors' AND type='table'"
            ).fetchone()
            if has_sound:
                for doc, modality, model, audio in db.execute(
                    f"""SELECT c.doc,c.modality,a.encoder,a.vec FROM documents d
                    JOIN chunks c ON c.doc=d.id JOIN audio_vectors a ON a.seq=c.seq
                    WHERE {where}""",
                    params,
                ):
                    sound_rows += 1
                    if (
                        modality not in ("video", "audio")
                        or not isinstance(model, str)
                        or not model
                    ):
                        issue("invalid_audio_reference", doc)
                        continue
                    if audio is None:
                        continue
                    audible += 1
                    if not isinstance(audio, bytes) or not audio or len(audio) % 4:
                        issue("invalid_audio_vector", doc)
                        continue
                    vector = np.frombuffer(audio, dtype="<f4")
                    dimension_tag = re.match(r"^clap-htsat-unfused:(\d{1,6}):", model)
                    expected_size = int(dimension_tag[1]) if dimension_tag else vector.size
                    size = sound_dimensions.setdefault(model, expected_size)
                    if size != vector.size:
                        issue("audio_dimension", doc)
                    if not quick and not np.isclose(np.linalg.norm(vector), 1, atol=1e-4):
                        issue("audio_vector_norm", doc)

            if db.execute(
                "SELECT 1 FROM sqlite_schema WHERE name='media_bindings' AND type='table'"
            ).fetchone():
                # Count historical bindings too. Never expose the other
                # endpoint or its contents unless it belongs to this scope.
                for doc, text, a, b, kind, media_kind, same in db.execute(
                    f"""SELECT t.doc, t.text, b.start, b.end, t.modality, m.modality,
                        (d.tenant=other.tenant AND d.collection=other.collection)
                        FROM media_bindings b JOIN chunks t ON b.text_seq=t.seq
                        JOIN documents d ON d.id=t.doc JOIN chunks m ON m.seq=b.media_seq
                        JOIN documents other ON other.id=m.doc WHERE {where}""",
                    params,
                ):
                    bindings += 1
                    if not (
                        same
                        and kind in ("text", "pdf")
                        and media_kind in ("audio", "video", "image")
                        and isinstance(text, str)
                        and type(a) is int
                        and type(b) is int
                        and 0 <= a < b <= len(text)
                        and text[a:b].strip()
                    ):
                        issue("invalid_media_binding", doc)
            docs = db.execute(
                f"""SELECT d.id,d.digest,d.suffix,d.size,d.segments
                    FROM documents d WHERE {where} ORDER BY d.id""",
                params,
            )
            for doc, digest, suffix, size, expected in docs:
                revisions += 1
                if not re.fullmatch("[0-9a-f]{64}", digest) or suffix not in SUPPORTED_EXTENSIONS:
                    issue("invalid_object_reference", doc)
                else:
                    original = objects / (digest + suffix)
                    try:
                        fingerprint = _fingerprint(original.lstat())
                        if fingerprint[2] != size:
                            issue("size", doc)
                        elif not quick:
                            actual = _read_path(original, fingerprint)
                            if _fingerprint(original.lstat()) != fingerprint:
                                issue("changed_original", doc)
                            elif actual != digest:
                                issue("sha256", doc)
                    except FileNotFoundError:
                        issue("missing_original", doc)
                    except Changed:
                        issue("invalid_original", doc)
                    except OSError:
                        issue("unreadable_original", doc)
                count = 0
                for pos, blob, sparse in db.execute(
                    """SELECT c.pos,v.vec,w.rowid FROM chunks c
                       LEFT JOIN vectors v ON c.seq=v.seq
                       LEFT JOIN words w ON c.seq=w.rowid
                       WHERE c.doc=? ORDER BY c.pos""",
                    (doc,),
                ):
                    if pos != count:
                        issue("position", doc)
                    if sparse is None:
                        issue("missing_sparse_row", doc)
                    if not isinstance(blob, bytes) or not blob or len(blob) % 4:
                        issue("missing_or_invalid_vector", doc)
                    else:
                        vector = np.frombuffer(blob, dtype="<f4")
                        dimension = dimension or vector.size
                        if dimension != vector.size:
                            issue("dimension", doc)
                        if not quick and not np.isclose(np.linalg.norm(vector), 1, atol=1e-4):
                            issue("vector_norm", doc)
                    count += 1
                chunks += count
                if count != expected or not count:
                    issue("segment_count", doc)
    except sqlite3.DatabaseError as exc:
        raise RuntimeError("Could not verify the catalog") from exc
    if require_nonempty and not revisions:
        failures["empty_scope"] += 1
    return {
        "ok": not failures,
        "quick": quick,
        "revisions": revisions,
        "segments": chunks,
        "dimension": dimension,
        "media_bindings": bindings,
        "page_indexed": page_rows,
        "audio_indexed": sound_rows,
        "audio_audible": audible,
        "issues": dict(failures),
        "examples": examples,
    }
