"""Separate, rebuildable sound index keyed by immutable evidence coordinates."""

from __future__ import annotations

import hashlib
import os
import re
import threading
from collections.abc import Callable
from contextlib import closing
from itertools import groupby, islice
from typing import Any

import numpy as np

from . import media
from .storage import JOIN, Catalog, scope
from .types import Principal, Segment


def _validated(matrix, count, dim):
    vectors = np.asarray(matrix, dtype="<f4")
    if vectors.shape != (count, dim) or not np.isfinite(vectors).all():
        raise RuntimeError("Invalid audio embedding output")
    norms = np.linalg.norm(vectors, axis=1)
    if not np.all((norms == 0) | np.isclose(norms, 1, atol=1e-4)):
        raise RuntimeError("Audio encoder must produce normalized vectors or silence")
    return vectors


class SoundIndex:
    """Share a single lazy encoder and translator across calls in this process."""

    def __init__(self, *, encoder: Any = None, mode: str | None = None):
        self.mode = (mode or os.getenv("OMNIMIND_AUDIO_MODE", "off")).strip().lower()
        if self.mode not in {"off", "clap", "hybrid"}:
            raise ValueError("OMNIMIND_AUDIO_MODE must be off, clap or hybrid")
        self.lock = threading.RLock()
        self.translator = None
        self.translate = bool(os.getenv("OMNIMIND_TRANSLATION_PATH", "").strip())
        if encoder is None and self.mode != "off":
            from .clap import ClapEncoder

            encoder = ClapEncoder()
        self.encoder = encoder

    def encode(self, batch: list[Segment]) -> list[bytes | None]:
        """Do not substitute transcripts for missing audio or encode silent video as text."""
        output: list[bytes | None] = [None] * len(batch)
        if self.mode == "off":
            return output
        ids = [
            i
            for i, s in enumerate(batch)
            if s.modality in ("audio", "video") and s.audio is not None
        ]
        if ids:
            sound = [Segment(modality="audio", audio=batch[i].audio) for i in ids]
            with self.lock:
                matrix = _validated(self.encoder.encode(sound), len(ids), self.encoder.dimension)
            for i, row in zip(ids, matrix, strict=True):
                if row.any():
                    output[i] = row.tobytes()
        return output

    def _query(self, query: str) -> np.ndarray:
        with self.lock:
            if self.translate and re.search(r"[\u3400-\u9fff]", query):
                if self.translator is None:
                    from .translation import LocalTranslator

                    self.translator = LocalTranslator()
                query = self.translator.english(query)
                if not query.strip():
                    raise RuntimeError("Translation did not return a query")
            vectors = self.encoder.encode([Segment(text=query, meta={"is_query": True})])
            probe = _validated(vectors, 1, self.encoder.dimension)[0]
            if not probe.any():
                raise RuntimeError("Audio model returned no text embedding")
            return probe

    def status(self, catalog: Catalog, who: Principal) -> dict | None:
        """Coverage of the granted current windows. Do not expose paths or other scopes."""
        if self.mode == "off":
            return None
        where, params = scope(who)
        with catalog.connection() as db:
            total, ready, audible = db.execute(
                f"""SELECT count(*),count(a.seq),count(a.vec) FROM {JOIN}
                    LEFT JOIN audio_vectors a ON a.seq=c.seq AND a.encoder=?
                    WHERE {where} AND c.modality IN ('audio','video')""",
                [self.encoder.name, *params],
            ).fetchone()
        return {
            "mode": self.mode,
            "translation": self.translate,
            "total": total,
            "indexed": ready,
            "audible": audible,
            "pending": total - ready,
        }

    def score(self, db, where, params, query, k, primary=None, measure=None, *, query_cache=None):
        """Fuse all eligible windows before truncation, under one authorized snapshot."""
        columns = ",v.vec" if primary is not None else ""
        extra = "LEFT JOIN vectors v ON v.seq=c.seq" if primary is not None else ""
        cursor = db.execute(
            f"""SELECT c.seq,a.encoder,a.vec,c.modality{columns} FROM {JOIN}
            LEFT JOIN audio_vectors a ON a.seq=c.seq {extra}
            WHERE {where} AND c.modality IN ('audio','video') ORDER BY c.seq""",
            params,
        )
        probe = query_cache.get(query) if query_cache is not None else None
        pool = []
        while rows := cursor.fetchmany(512):
            if any(row[1] != self.encoder.name for row in rows):
                raise RuntimeError(
                    "Audio index incomplete. Run omnimind audio-index for the requested scope and model."
                )
            valid = [row for row in rows if row[2] is not None]
            if not valid:
                continue
            if probe is None:
                probe = self._query(query)
                if query_cache is not None:
                    query_cache[query] = probe
            if any(len(r[2]) != self.encoder.dimension * 4 for r in valid):
                raise RuntimeError("Invalid stored audio vector length")
            data = np.frombuffer(b"".join(r[2] for r in valid), dtype="<f4").reshape(len(valid), -1)
            expert = np.clip(np.einsum("ij,j->i", data, probe), 0, 1)
            scores = expert
            if primary is not None:
                if any(r[4] is None or len(r[4]) != primary.shape[1] * 4 for r in valid):
                    raise RuntimeError("Invalid native vector for sound evidence")
                main = np.frombuffer(b"".join(r[4] for r in valid), dtype="<f4").reshape(
                    len(valid), -1
                )
                dots = measure(main, primary) if measure else np.einsum("ij,kj->ik", main, primary)
                native = np.clip(dots[:, 0], 0, 1)
                fused = 0.30 * native + 0.70 * expert
                is_video = np.asarray([r[3] == "video" for r in valid])
                scores = np.where(is_video, np.maximum(native, fused), fused)
            if not np.isfinite(scores).all():
                raise RuntimeError("Nonfinite audio score")
            pool.extend(
                (row[0], float(score), float(raw))
                for row, score, raw in zip(valid, scores, expert, strict=True)
                if score > 0.00001
            )
            pool.sort(key=lambda p: (-p[1], p[0]))
            del pool[k:]
        return ({key: score for key, score, _ in pool}, {key: raw for key, _, raw in pool})

    def _pending(self, catalog, where, args):
        last = 0
        while True:
            with catalog.connection() as db:
                batch = db.execute(
                    f"""SELECT c.seq,c.id,c.doc,c.pos,c.modality,c.start,c.end,d.digest,d.suffix
                    FROM {JOIN} LEFT JOIN audio_vectors a ON a.seq=c.seq
                    WHERE {where} AND c.modality IN ('audio','video') AND c.seq>?
                      AND (a.seq IS NULL OR a.encoder<>?) ORDER BY c.seq LIMIT 256""",
                    [*args, last, self.encoder.name],
                ).fetchall()
            if not batch:
                return
            yield from batch
            last = batch[-1]["seq"]

    def _windows(self, catalog, where, args):
        # Chunks of one document are published in a single transaction in playback
        # order. Decode once per document, preserving overlap and trailing silence.
        for _, group in groupby(self._pending(catalog, where, args), key=lambda row: row["doc"]):
            rows = iter(group)
            row = next(rows)
            digest, suffix = row["digest"], row["suffix"]
            if not re.fullmatch("[0-9a-f]{64}", digest) or suffix not in media.SUPPORTED_EXTENSIONS:
                raise ValueError("Invalid source reference")
            path = catalog.objects / (digest + suffix)
            if path.is_symlink() or not path.is_file():
                raise ValueError("Audio source unavailable. Verify the library.")
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != digest:
                    raise ValueError("Audio source checksum changed. Verify the library.")
            with closing(media.extract(path)) as stream:
                for pos, segment in enumerate(stream):
                    if pos < row["pos"]:
                        continue
                    if (
                        pos != row["pos"]
                        or segment.modality != row["modality"]
                        or segment.start != row["start"]
                        or segment.end != row["end"]
                    ):
                        raise RuntimeError(
                            "Audio windows differ from their catalog coordinates. Re-ingest the source."
                        )
                    yield row, Segment(modality=segment.modality, audio=segment.audio)
                    row = next(rows, None)
                    if row is None:
                        break
                if row is not None:
                    raise RuntimeError("Missing source window. Re-ingest the source.")

    def fill(
        self,
        catalog: Catalog,
        who: Principal,
        collection: str | None = None,
        *,
        history: bool = False,
        progress: Callable | None = None,
    ) -> dict:
        """Index authorized missing media without re-encoding the general library."""
        if not who.write:
            raise PermissionError("A write grant is required to index audio")
        if self.mode == "off":
            raise ValueError("An audio model is required")
        where, args = scope(who, collection, current=not history)
        updated = skipped = 0
        with closing(self._windows(catalog, where, args)) as source:
            while batch := list(islice(source, 16)):
                vectors = self.encode([segment for _, segment in batch])
                # Avoid a read lock during inference. A concurrent delete or revision change
                # cannot attach stale vectors to a different source.
                with catalog._writer, catalog.connection(write=True) as db:
                    for (row, _), vector in zip(batch, vectors, strict=True):
                        changed = db.execute(
                            f"""INSERT OR REPLACE INTO audio_vectors(seq,encoder,vec)
                            SELECT c.seq,?,? FROM {JOIN} WHERE {where} AND c.seq=? AND c.id=?""",
                            [self.encoder.name, vector, *args, row["seq"], row["id"]],
                        ).rowcount
                        updated += changed
                        skipped += 1 - changed
                    db.execute(
                        "UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='epoch'"
                    )
                if progress:
                    progress(updated)
        return {"encoder": self.encoder.name, "indexed": updated, "concurrent_changes": skipped}
