"""Optional, disposable USearch candidate indexes over authorized SQLite snapshots.

SQLite owns access control, versions and final vector scores. A snapshot includes only
the rows from its own scope. No graph survives in an unbounded Python process cache.
"""

from __future__ import annotations

import hashlib
import json
import logging
import mmap
import os
import re
import sqlite3
import tempfile
import threading
from contextlib import suppress
from functools import lru_cache
from pathlib import Path

import numpy as np
from filelock import FileLock, Timeout

from .storage import JOIN
from .vector_cache import MIB, memory_mib

_LOG = logging.getLogger(__name__)
_BATCH = 512
_SHARD_BYTES = 96 * 1024**2
_MAX_SCOPES = 8
_SMALL: dict[Path, None] = {}
_SMALL_LOCK = threading.Lock()
_SCOPE = re.compile(r"^([0-9]+)-[0-9a-f]{64}$")
_TRANSIENT = (OSError, RuntimeError, ValueError, TypeError, KeyError, OverflowError)


def _remove(folder: Path) -> None:
    """Remove only files owned by this cache. Mapped shards may be busy on Windows."""
    if folder.is_symlink() or not folder.is_dir():
        return
    with suppress(OSError):
        for item in folder.iterdir():
            if item.name == "manifest.json" or re.fullmatch(r"[0-9]+\.usearch", item.name):
                item.unlink(missing_ok=True)
        folder.rmdir()


def _prune(folder: Path, epoch: int, *, reserve: int = 1) -> None:
    current = []
    for path in folder.iterdir():
        if re.fullmatch(r"\.build-[a-z0-9_]{8}", path.name):
            _remove(path)  # Under the singleton builder lock, so no builds are live.
        match = _SCOPE.fullmatch(path.name)
        if match and not path.is_symlink():
            generation = int(match.group(1))
            if generation < epoch:
                _remove(path)
            elif generation == epoch:
                current.append(path)
    current.sort(key=lambda path: path.stat().st_mtime_ns, reverse=True)
    for path in current[_MAX_SCOPES - reserve :]:
        _remove(path)


def _shard_rows(dim: int) -> int:
    return max(1024, min(65536, _SHARD_BYTES // (2 * dim + 256)))


def _build(path: Path, db: sqlite3.Connection, where: str, params: list, dim: int) -> bool:
    from usearch.index import Index

    staging = Path(tempfile.mkdtemp(dir=path.parent, prefix=".build-"))
    checksums = []
    try:
        cursor = db.execute(
            f"""SELECT c.seq,v.vec FROM {JOIN}
                JOIN vectors v ON v.seq=c.seq WHERE {where} ORDER BY c.seq""",
            params,
        )
        budget = _shard_rows(dim)
        while True:
            index = Index(
                ndim=dim,
                metric="cos",
                dtype="f16",
                connectivity=16,
                expansion_add=100,
                enable_key_lookups=False,
            )
            try:
                while len(index) < budget:
                    rows = cursor.fetchmany(min(_BATCH, budget - len(index)))
                    if not rows:
                        break
                    if any(len(row[1]) != dim * 4 for row in rows):
                        raise ValueError("Vector dimension mismatch")
                    ids = np.fromiter((row[0] for row in rows), dtype=np.uint64, count=len(rows))
                    vectors = np.frombuffer(b"".join(row[1] for row in rows), "<f4").reshape(
                        -1, dim
                    )
                    index.add(ids, vectors, threads=min(4, os.cpu_count() or 1))
                if not len(index):
                    break
                # Avoid native path conversion issues on Windows with non-ASCII directories.
                data = index.save()
                shard = staging / f"{len(checksums)}.usearch"
                shard.write_bytes(data)
                checksums.append(hashlib.sha256(data).hexdigest())
                del data
                if len(index) < budget:
                    break
            finally:
                index.reset()
        if not checksums:
            return False
        meta = {"generation": path.name, "shards": checksums}
        (staging / "manifest.json").write_text(json.dumps(meta), encoding="utf-8")
        os.replace(staging, path)
        return True
    finally:
        _remove(staging)


@lru_cache(maxsize=512)
def _digest(path: Path, identity: tuple) -> str:
    """Hash once per filesystem identity, retaining only the checksum."""
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def _read(
    path: Path, queries: np.ndarray, count: int, excluded: int, expansion: int | None
) -> list[int]:
    from usearch.index import Index

    manifest = json.loads((path / "manifest.json").read_bytes())
    if not isinstance(manifest, dict) or manifest["generation"] != path.name:
        raise ValueError("Invalid snapshot")
    checksums = manifest["shards"]
    if not isinstance(checksums, list) or not checksums:
        raise ValueError("Incomplete snapshot")
    best: dict[int, float] = {}
    query = np.ascontiguousarray(queries, dtype=np.float32)
    for n, expected in enumerate(checksums):
        shard = path / f"{n}.usearch"
        if shard.is_symlink():
            raise ValueError("Unexpected symlink in snapshot")
        stat = shard.stat()
        stamp = (stat.st_dev, stat.st_ino, stat.st_size, stat.st_ctime_ns, stat.st_mtime_ns)
        if _digest(shard, stamp) != expected:
            raise ValueError("Snapshot checksum mismatch")
        with shard.open("rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as view:
            index = Index.restore(view, view=True, enable_key_lookups=False)
            if index is None:
                raise ValueError("Unreadable index")
            try:
                if index.ndim != query.shape[1] or not len(index):
                    raise ValueError("Incompatible index")
                # Higher-dimensional and larger shards need a wider frontier.
                auto = max(1024, min(4096, len(index) * min(index.ndim, 256) // 4096))
                breadth = expansion if expansion is not None else auto
                index.expansion_search = min(8192, max(count, breadth))
                result = index.search(
                    query, count=min(len(index), count + bool(excluded)), threads=1
                )
                # Keep the closest distance for each id across all media query windows.
                ids = result.keys.ravel()
                distances = result.distances.ravel()
                order = np.argsort(distances)
                seen = set()
                for i in order:
                    key = int(ids[i])
                    if key > 0 and key != excluded and key not in seen:
                        seen.add(key)
                        best[key] = float(distances[i])
                        if len(seen) == count:
                            break
            finally:
                index.reset()
    return sorted(best, key=lambda key: (best[key], key))[:count]


def candidates(
    root: Path,
    db: sqlite3.Connection,
    where: str,
    params: list,
    queries: np.ndarray,
    k: int,
) -> list[int] | None:
    """Return HNSW candidates or None to use exact search in the same transaction.

    The caller supplies the trusted SQL predicate that it will also use for reranking.
    Do not take raw SQL from an API client. Historical queries always use exact search.
    """
    if os.getenv("OMNIMIND_ANN", "exact") != "usearch":
        return None
    if "d.retired_at IS NULL" not in where or "d.created_at<=?" in where or not db.in_transaction:
        return None
    dim = queries.shape[1]
    # A warm in-memory exact matrix is often faster for small grants.
    cache_bytes = memory_mib() * MIB
    default_min = max(4096, 1 + cache_bytes // (4 * dim + 8))
    threshold = max(0, int(os.getenv("OMNIMIND_ANN_MIN_ROWS", str(default_min))))
    configured = os.getenv("OMNIMIND_ANN_EXPANSION")
    expansion = int(configured) if configured else None
    try:
        from usearch import __version__
    except ImportError as exc:
        raise RuntimeError("USearch requires the 'ann' optional dependency") from exc
    # A query-by-example excludes only the seed from an otherwise identical grant.
    # Sharing this graph avoids creating a new index for every evidence id.
    excluded = 0
    suffix = " AND c.id<>?"
    if where.endswith(suffix):
        where = where.removesuffix(suffix)
        row = db.execute(f"SELECT c.seq FROM {JOIN} WHERE {where} AND c.id=?", params).fetchone()
        excluded = row[0] if row is not None else 0
        params = params[:-1]
    settings = dict(db.execute("SELECT key,value FROM settings"))
    if not settings.get("catalog_id"):
        return None  # A legacy catalog needs a durable identity before snapshot reuse.
    epoch = int(settings["epoch"])
    payload = [
        settings["catalog_id"],
        settings["encoder"],
        __version__,
        dim,
        threshold,
        where,
        params,
    ]
    fingerprint = hashlib.sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest()
    folder = Path(root) / "ann-v1"
    path = folder / f"{epoch}-{fingerprint}"
    count = min(800, 2 * k)
    with _SMALL_LOCK:
        if path in _SMALL:
            return None
    if folder.is_symlink() or path.is_symlink():
        return None
    if path.is_dir():
        try:
            return _read(path, queries, count, excluded, expansion)
        except _TRANSIENT:
            _LOG.warning("Rebuilding unreadable ANN snapshot")
    if (
        threshold
        and not db.execute(
            f"SELECT 1 FROM {JOIN} WHERE {where} LIMIT 1 OFFSET ?", [*params, threshold - 1]
        ).fetchone()
    ):
        with _SMALL_LOCK:
            if len(_SMALL) >= 256:
                _SMALL.pop(next(iter(_SMALL)))
            _SMALL[path] = None
        if folder.is_dir():
            with suppress(OSError, Timeout), FileLock(str(folder / "build.lock"), timeout=0):
                _prune(folder, epoch, reserve=0)
        return None
    try:
        folder.mkdir(mode=0o700, exist_ok=True)
        # One graph build at a time per catalog. Contending readers never wait for it.
        with FileLock(str(folder / "build.lock"), timeout=0):
            if path.is_dir():
                try:
                    return _read(path, queries, count, excluded, expansion)
                except _TRANSIENT:
                    _remove(path)
            _prune(folder, epoch)
            if not _build(path, db, where, params, dim):
                return []
        return _read(path, queries, count, excluded, expansion)
    except Timeout:
        return None
    except _TRANSIENT:
        _LOG.warning("ANN cache unavailable, using exact search")
        return None
