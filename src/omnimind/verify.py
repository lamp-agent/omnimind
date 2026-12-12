"""Read-only consistency checks for authorized source revisions and evidence."""

from __future__ import annotations

import hashlib
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

import numpy as np

from .media import SUPPORTED_EXTENSIONS
from .storage import scope
from .types import Principal


def verify(root: Path, who: Principal, collection: str | None = None, *, quick=False) -> dict:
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
                        if original.is_symlink() or not original.is_file():
                            issue("missing_original", doc)
                        elif original.stat().st_size != size:
                            issue("size", doc)
                        elif not quick:
                            with original.open("rb") as stream:
                                if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                                    issue("sha256", doc)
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
    return {
        "ok": not failures,
        "quick": quick,
        "revisions": revisions,
        "segments": chunks,
        "dimension": dimension,
        "media_bindings": bindings,
        "audio_indexed": sound_rows,
        "audio_audible": audible,
        "issues": dict(failures),
        "examples": examples,
    }
