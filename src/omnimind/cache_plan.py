"""Read-only estimate of a single exact search's primary vector blocks."""

from __future__ import annotations

import sqlite3
from contextlib import closing
from pathlib import Path

from .storage import scope
from .types import Principal
from .vector_cache import BLOCK_ROWS, MAX_SPILL_MIB, MIB, memory_mib, spill_mib


def _coverage(segments: int, dimensions: int | None, ram: int, disk: int) -> dict:
    """Match the cache's contiguous whole blocks, including a possible short last block."""
    if ram < 0 or not 0 <= disk <= MAX_SPILL_MIB:
        raise ValueError("Invalid vector cache budget")
    # Sequence IDs are int64 and the stored vectors are float32.
    stride = 8 + dimensions * 4 if dimensions is not None else 0

    def retained(rows: int, budget: int) -> int:
        if rows * stride <= budget * MIB:
            return rows
        return budget * MIB // (BLOCK_ROWS * stride) * BLOCK_ROWS

    in_memory = retained(segments, ram)
    remaining = segments - in_memory
    on_disk = retained(remaining, disk)
    required_spill = (remaining * stride + MIB - 1) // MIB
    return {
        "segments": segments,
        "dimensions": dimensions,
        "block_rows": BLOCK_ROWS,
        "vector_and_id_bytes": segments * stride,
        "cache_mib": ram,
        "spill_mib": disk,
        "memory_segments": in_memory,
        "temporary_file_segments": on_disk,
        "sqlite_segments": remaining - on_disk,
        "all_memory_mib": (segments * stride + MIB - 1) // MIB,
        "spill_mib_for_remaining": required_spill,
        "within_spill_limit": required_spill <= MAX_SPILL_MIB,
    }


def cache_plan(
    root: Path,
    who: Principal,
    collection: str | None = None,
    *,
    cache_mb: int | None = None,
    spill_mb: int | None = None,
) -> dict:
    """Read counts and one visible vector width from a single snapshot, without migrations."""
    where, params = scope(who, collection)
    path = root.resolve() / "catalog.sqlite3"
    if not path.is_file():
        raise ValueError("Library not found")
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            db.execute("BEGIN")
            documents, segments = db.execute(
                f"SELECT count(*), coalesce(sum(d.segments), 0) FROM documents d WHERE {where}",
                params,
            ).fetchone()
            dimensions = None
            if segments:
                row = db.execute(
                    f"""SELECT length(v.vec), typeof(v.vec) FROM documents d
                        CROSS JOIN chunks c ON c.doc=d.id
                        LEFT JOIN vectors v ON v.seq=c.seq
                        WHERE {where} AND d.segments>0 LIMIT 1""",
                    params,
                ).fetchone()
                if not row or row[1] != "blob" or row[0] <= 0 or row[0] % 4:
                    raise ValueError("Cannot determine vector width. Run omnimind verify.")
                dimensions = row[0] // 4
    except sqlite3.DatabaseError as exc:
        raise ValueError("Cannot read vector sizes. Run omnimind verify.") from exc
    return {
        "collection": collection,
        "documents": documents,
        **_coverage(
            segments,
            dimensions,
            memory_mib() if cache_mb is None else cache_mb,
            spill_mib() if spill_mb is None else spill_mb,
        ),
    }
