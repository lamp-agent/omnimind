"""Local owner operations for a private, complete multi-tenant library."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import stat
import tempfile
from contextlib import closing, contextmanager, suppress
from pathlib import Path
from uuid import uuid4

from filelock import FileLock

from .media import SUPPORTED_EXTENSIONS
from .types import Principal
from .verify import verify

_CATALOG = "catalog.sqlite3"
_SNAPSHOT = "snapshot.sqlite3"
_MANIFEST = "manifest.json"
_FORMAT = "omnimind-snapshot-v1"
_TOTALS = {"tenants", "revisions", "segments", "objects", "object_bytes", "folder_revisions"}
_STATS = {"sqlite_stat1", "sqlite_stat2", "sqlite_stat3", "sqlite_stat4"}
_TABLES = {
    "settings",
    "documents",
    "chunks",
    "media_bindings",
    "previews",
    "vectors",
    "audio_vectors",
    "links",
    "page_vectors",
    "folder_revisions",
    "sqlite_sequence",
    "words",
    "words_data",
    "words_idx",
    "words_content",
    "words_docsize",
    "words_config",
}


def _local_owner() -> None:
    # A collection grant, including a write grant, never covers other tenants.
    if any(
        os.getenv(name) for name in ("OMNIMIND_ACCESS_FILE", "OMNIMIND_TOKEN", "OMNIMIND_MCP_TOKEN")
    ):
        raise PermissionError("Use a local owner shell without client or grant settings")


def _plain(path: Path, *, directory=False):
    info = path.lstat()
    is_link = stat.S_ISLNK(info.st_mode) or (
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )
    valid = (
        stat.S_ISDIR(info.st_mode)
        if directory
        else (stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    )
    if is_link or not valid:
        raise ValueError("Recovery requires local directories and regular, unlinked files")
    return info


def _publish(stage: Path, destination: Path) -> None:
    """Move a finished directory into place only if its final name is still free."""
    if os.name == "nt":
        stage.rename(destination)
        return

    # POSIX rename() may replace a directory that appeared after the last check.
    # Request no-replace semantics as part of the filesystem operation itself.
    import ctypes
    import sys

    libc = ctypes.CDLL(None, use_errno=True)
    source, target = os.fsencode(stage), os.fsencode(destination)
    if b"\0" in source or b"\0" in target:
        raise ValueError("Invalid recovery path")
    path_arg = ctypes.c_char_p
    if sys.platform.startswith("linux") and hasattr(libc, "renameat2"):
        rename = libc.renameat2
        rename.argtypes = [ctypes.c_int, path_arg, ctypes.c_int, path_arg, ctypes.c_uint]
        current_dir, no_replace = -100, 1  # AT_FDCWD, RENAME_NOREPLACE
        result = rename(current_dir, source, current_dir, target, no_replace)
    elif sys.platform == "darwin" and hasattr(libc, "renamex_np"):
        rename = libc.renamex_np
        rename.argtypes = [path_arg, path_arg, ctypes.c_uint]
        result = rename(source, target, 4)  # RENAME_EXCL
    else:
        raise OSError("This platform lacks exclusive directory rename")
    if result != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error), str(destination))


@contextmanager
def _staging(source: Path, destination: Path):
    """Publish only completed directories. Never merge with a partially restored library."""
    _local_owner()
    source, destination = Path(source).expanduser(), Path(destination).expanduser()
    _plain(source, directory=True)
    source = source.resolve(strict=True)
    destination = destination.parent.resolve(strict=True) / destination.name
    if destination.is_relative_to(source) or source.is_relative_to(destination):
        raise ValueError("Keep the backup and library directories separate")
    if os.path.lexists(destination):
        raise FileExistsError("Choose a new destination directory")
    with tempfile.TemporaryDirectory(prefix=".recovery-", dir=destination.parent) as tmp:
        stage = Path(tmp) / "staging"
        stage.mkdir(mode=0o700)
        (stage / "objects").mkdir(mode=0o700)
        try:
            yield source, stage
        except sqlite3.DatabaseError as exc:
            raise RuntimeError("Could not copy or verify the catalog") from exc
        if os.path.lexists(destination):
            raise FileExistsError("Destination already exists")
        _publish(stage, destination)


def _copy(source: Path, destination: Path, size: int, digest: str) -> None:
    """Copy an individual immutable file without chasing links or preserving external metadata."""
    info = _plain(source)
    if info.st_size != size:
        raise ValueError("File size does not match the snapshot")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    hashed = hashlib.sha256()
    with os.fdopen(os.open(source, flags), "rb") as reader, destination.open("xb") as writer:
        if not os.path.samestat(info, os.fstat(reader.fileno())):
            raise ValueError("File changed during the snapshot")
        while block := reader.read(1024 * 1024):
            writer.write(block)
            hashed.update(block)
        if writer.tell() != size or hashed.hexdigest() != digest:
            raise ValueError("File digest does not match the snapshot")
        writer.flush()
        os.fsync(writer.fileno())


def _schema(db):
    if db.execute("PRAGMA user_version").fetchone()[0] != 1:
        raise ValueError("Unsupported catalog version")
    tables = {name for (name,) in db.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
    if (
        not tables <= _TABLES | _STATS
        or not {"documents", "chunks", "vectors", "words", "settings"} <= tables
    ):
        raise ValueError("Unrecognized catalog layout")
    if db.execute(
        """SELECT 1 FROM sqlite_schema WHERE type='view'
           OR (type='trigger' AND name <> 'drop_words') LIMIT 1"""
    ).fetchone():
        raise ValueError("Unrecognized catalog objects")
    if db.execute(
        "SELECT 1 FROM settings WHERE key IS NULL OR key NOT IN ('catalog_id','encoder','epoch')"
    ).fetchone():
        raise ValueError("Unexpected catalog settings")
    if (
        db.execute("SELECT 1 FROM documents LIMIT 1").fetchone()
        and not db.execute(
            "SELECT 1 FROM settings WHERE key='encoder' AND typeof(value)='text' AND length(trim(value))>0"
        ).fetchone()
    ):
        raise ValueError("Missing encoder identity for stored vectors")
    return tables


def _read_manifest(snapshot: Path) -> dict:
    if {p.name for p in snapshot.iterdir()} != {_MANIFEST, _SNAPSHOT, "objects"}:
        raise ValueError("Incomplete snapshot or unexpected files")
    path = snapshot / _MANIFEST
    if _plain(path).st_size > 4096:
        raise ValueError("Invalid snapshot manifest")
    try:
        data = json.loads(path.read_bytes())
    except (RecursionError, ValueError) as exc:
        raise ValueError("Invalid snapshot manifest") from exc
    integers = _TOTALS | {"catalog_bytes"}
    if (
        not isinstance(data, dict)
        or data.keys() != integers | {"format", "catalog_sha256"}
        or data["format"] != _FORMAT
        or any(type(data[k]) is not int or data[k] < 0 for k in integers)
        or not isinstance(data["catalog_sha256"], str)
        or not re.fullmatch("[a-f0-9]{64}", data["catalog_sha256"])
    ):
        raise ValueError("Invalid snapshot manifest")
    return data


def _objects(db, source: Path, stage: Path, *, exact: bool) -> None:
    """The catalog enumerates retained originals, including retired and shared files."""
    originals = source / "objects"
    _plain(originals, directory=True)
    count = 0
    for digest, suffix, size in db.execute("SELECT DISTINCT digest,suffix,size FROM documents"):
        if (
            not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or suffix not in SUPPORTED_EXTENSIONS
            or type(size) is not int
            or size < 0
        ):
            raise ValueError("Invalid original reference")
        name = digest + suffix
        _copy(originals / name, stage / "objects" / name, size, digest)
        count += 1
    if exact and sum(1 for _ in originals.iterdir()) != count:
        raise ValueError("Snapshot has unexpected object files")


def _inspect(stage: Path) -> dict:
    """Run SQLite checks and the same full verification the CLI runs for every tenant."""
    with closing(sqlite3.connect((stage / _CATALOG).as_uri() + "?mode=ro", uri=True)) as db:
        tables = _schema(db)
        if (
            db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
            or db.execute("PRAGMA foreign_key_check").fetchone()
            or db.execute(
                "SELECT 1 FROM words w WHERE NOT EXISTS (SELECT 1 FROM chunks c WHERE c.seq=w.rowid) LIMIT 1"
            ).fetchone()
        ):
            raise ValueError("Catalog integrity check failed")
        objects, size = db.execute(
            "SELECT count(*), coalesce(sum(size),0) FROM (SELECT DISTINCT digest,suffix,size FROM documents)"
        ).fetchone()
        totals = dict(tenants=0, revisions=0, segments=0, objects=objects, object_bytes=size)
        if "folder_revisions" in tables:
            totals["folder_revisions"] = db.execute(
                "SELECT count(*) FROM folder_revisions"
            ).fetchone()[0]
        else:
            totals["folder_revisions"] = 0
        dimension = None
        for (tenant,) in db.execute("SELECT DISTINCT tenant FROM documents"):
            report = verify(stage, Principal(tenant, frozenset({"*"})))
            if not report["ok"]:
                raise ValueError("Restored evidence or original failed verification")
            if dimension is not None and dimension != report["dimension"]:
                raise ValueError("Vector dimensions differ across tenants")
            dimension = report["dimension"]
            totals["tenants"] += 1
            for name in ("revisions", "segments"):
                totals[name] += report[name]
        return totals


def backup(root: Path, destination: Path) -> dict:
    """Snapshot all tenants while readers stay online and publications wait for the writer lock."""
    with _staging(root, destination) as (root, stage):
        catalog, output = root / _CATALOG, stage / _CATALOG
        lock = root / "ingest.lock"
        _plain(catalog)
        if os.path.lexists(lock):
            _plain(lock)
        with closing(sqlite3.connect(output, isolation_level=None)) as db:
            # Publish, withdraw and delete use this same lock, including the object store step.
            with FileLock(str(lock), timeout=120):
                for ext in ("-wal", "-shm", "-journal"):
                    # The last reader may close and remove a sidecar as we inspect it.
                    with suppress(FileNotFoundError):
                        _plain(root / (_CATALOG + ext))
                with closing(sqlite3.connect(catalog.as_uri() + "?mode=ro", uri=True)) as live:
                    tables = _schema(live)
                    live.backup(db)
                _objects(db, root, stage, exact=False)
            db.execute("PRAGMA journal_mode=DELETE")
            # ANALYZE can retain samples of keys belonging to deleted documents.
            for name in _STATS.intersection(tables):
                db.execute(f"DELETE FROM {name}")
            # Compact only the private copy. Remove obsolete FTS postings as well as free pages.
            db.execute("INSERT INTO words(words) VALUES('integrity-check')")
            db.execute("INSERT INTO words(words) VALUES('rebuild')")
            db.execute("VACUUM")
        totals = _inspect(stage)
        with output.open("rb") as stream:
            checksum = hashlib.file_digest(stream, "sha256").hexdigest()
        manifest = dict(
            format=_FORMAT, catalog_sha256=checksum, catalog_bytes=output.stat().st_size, **totals
        )
        output.rename(stage / _SNAPSHOT)
        with (stage / _MANIFEST).open("x", encoding="utf8", newline="\n") as file:
            json.dump(manifest, file, indent=2, sort_keys=True)
            file.write("\n")
            file.flush()
            os.fsync(file.fileno())
    return {"ok": True, **manifest}


def restore(snapshot: Path, destination: Path) -> dict:
    """Restore a trusted backup into a new library with fresh derived-cache identity."""
    with _staging(snapshot, destination) as (snapshot, stage):
        manifest = _read_manifest(snapshot)
        catalog = stage / _CATALOG
        _copy(snapshot / _SNAPSHOT, catalog, manifest["catalog_bytes"], manifest["catalog_sha256"])
        with closing(sqlite3.connect(catalog, isolation_level=None)) as db:
            _schema(db)
            _objects(db, snapshot, stage, exact=True)
            db.execute(
                "INSERT OR REPLACE INTO settings(key,value) VALUES('catalog_id',?)", (uuid4().hex,)
            )
        totals = _inspect(stage)
        if {k: manifest[k] for k in _TOTALS} != totals:
            raise ValueError("Snapshot counts do not match the catalog")
        with closing(sqlite3.connect(catalog, isolation_level=None)) as db:
            if db.execute("PRAGMA journal_mode=WAL").fetchone() != ("wal",):
                raise RuntimeError("Could not enable write-ahead logging")
    return {"ok": True, **manifest}
