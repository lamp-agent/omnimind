"""Inspect one directory tree without reading links or indexing the catalog itself."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from contextlib import contextmanager, nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from ..media import SUPPORTED_EXTENSIONS, Limits


class Changed(Exception):
    """The scan no longer describes the source on disk."""


def _link(info):
    return stat.S_ISLNK(info.st_mode) or bool(
        getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def _directory(path):
    info = path.lstat()
    if _link(info) or not stat.S_ISDIR(info.st_mode) or not info.st_ino:
        raise Changed
    return (info.st_dev, info.st_ino)


def _fingerprint(info):
    if _link(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_ino:
        raise Changed
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def _same_descriptor(fd, expected):
    # Windows lstat and fstat can expose different creation/change timestamps.
    # Path checks still compare the full fingerprint before and after the read.
    actual = _fingerprint(os.fstat(fd))
    return actual[:4] == expected[:4] if os.name == "nt" else actual == expected


def _read_path(path, fingerprint, output=None):
    size = fingerprint[2]
    digest = hashlib.sha256()
    flags = os.O_RDONLY
    for name in ("O_BINARY", "O_NONBLOCK", "O_NOFOLLOW"):
        flags |= getattr(os, name, 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as source, output.open("xb") if output else nullcontext() as dest:
        if not _same_descriptor(fd, fingerprint):
            raise Changed
        copied = 0
        while chunk := source.read(1024 * 1024):
            copied += len(chunk)
            if copied > size:
                raise Changed
            digest.update(chunk)
            if dest is not None:
                dest.write(chunk)
        if copied != size or not _same_descriptor(fd, fingerprint):
            raise Changed
    return digest.hexdigest()


class InvalidOriginal(Exception):
    """A retained original is unavailable or disagrees with its catalog entry."""


@dataclass
class Originals:
    root: Path
    full: bool
    checked: dict[Path, tuple] = field(default_factory=dict)
    invalid: set[Path] = field(default_factory=set)

    def check(self, digest, suffix, size, *, required=True):
        if (
            not isinstance(digest, str)
            or not re.fullmatch("[0-9a-f]{64}", digest)
            or suffix not in SUPPORTED_EXTENSIONS
        ):
            raise InvalidOriginal
        path = self.root / (digest + suffix)
        if path in self.invalid:
            raise InvalidOriginal
        try:
            _directory(self.root)
            try:
                fingerprint = _fingerprint(path.lstat())
            except FileNotFoundError:
                # Ingest creates new objects but reuses existing objects by name.
                if not required and path not in self.checked:
                    return
                raise
            if fingerprint[2] != size:
                raise Changed
            if self.full:
                if path in self.checked:
                    if self.checked[path] != fingerprint:
                        raise Changed
                else:
                    if _read_path(path, fingerprint) != digest:
                        raise Changed
                    self.checked[path] = fingerprint
        except (Changed, OSError) as exc:
            self.invalid.add(path)
            raise InvalidOriginal from exc

    def recheck(self):
        """Only compare metadata under the writer lock. Hashing happens before it."""
        _directory(self.root)
        for path, expected in self.checked.items():
            if _fingerprint(path.lstat()) != expected:
                raise Changed


def relative_key(relative: str) -> str:
    return os.path.normcase(relative).replace(os.sep, "/")


def _root_identity(root):
    # Check each component before touching its children. On Windows junctions
    # and other reparse points can redirect directory access like symlinks do.
    for parent in reversed(root.parents):
        _directory(parent)
    return _directory(root)


@contextmanager
def _children(path, expected):
    fd = None
    try:
        if os.scandir in os.supports_fd:
            fd = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
            info = os.fstat(fd)
            if (info.st_dev, info.st_ino) != expected:
                raise Changed
        with os.scandir(fd if fd is not None else path) as entries:
            yield entries
    finally:
        if fd is not None:
            os.close(fd)


@dataclass
class Snapshot:
    root: Path
    directories: dict[Path, tuple[int, int]] = field(default_factory=dict)
    files: dict[str, tuple] = field(default_factory=dict)
    skipped: int = 0
    errors: list[tuple[str, str]] = field(default_factory=list)

    @property
    def identity(self) -> str:
        device, inode = self.directories[self.root]
        return f"{device}:{inode}"

    def check_directory(self, path):
        if _root_identity(self.root) != self.directories[self.root]:
            raise Changed
        current = self.root
        for name in path.relative_to(self.root).parts:
            current /= name
            if _directory(current) != self.directories.get(current):
                raise Changed

    def check_file(self, key):
        relative, fingerprint = self.files[key]
        path = self.root / relative
        self.check_directory(path.parent)
        if _fingerprint(path.lstat()) != fingerprint:
            raise Changed

    def check_missing(self, key):
        # Never interpret an ignored, newly hidden or unreadable file as missing.
        parts = key.split("/")
        if not all(_safe_name(part) for part in parts):
            raise Changed
        self.check_directory(self.root)
        current = self.root
        for part in parts:
            current /= part
            try:
                info = current.lstat()
            except FileNotFoundError:
                return
            if _link(info) or not stat.S_ISDIR(info.st_mode):
                raise Changed
            if (info.st_dev, info.st_ino) != self.directories.get(current):
                raise Changed
        raise Changed

    def read(self, key, output: Path | None = None) -> str:
        """Hash the live file and optionally snapshot its bytes for ingestion."""
        relative, fingerprint = self.files[key]
        size = fingerprint[2]
        if not 0 < size <= Limits().file_bytes:
            raise ValueError("Invalid file size")
        self.check_file(key)
        digest = _read_path(self.root / relative, fingerprint, output)
        self.check_file(key)
        return digest


def _safe_name(name):
    return bool(
        name and name not in (".", "..") and name.isprintable() and not set(name) & set("/\\:")
    )


def _entry_stat(child, item):
    # Windows DirEntry.stat may omit the file ID and link count.
    return child.lstat() if os.name == "nt" else item.stat(follow_symlinks=False)


def scan(root: Path) -> Snapshot:
    """Keep a partial scan for additions, but report every enumeration failure."""
    tree = Snapshot(root)
    tree.directories[root] = _root_identity(root)
    seen = {tree.directories[root]}
    ambiguous = set()
    todo = [root]
    while todo:
        path = todo.pop()
        try:
            tree.check_directory(path)
            with _children(path, tree.directories[path]) as entries:
                for item in entries:
                    if item.name.startswith((".", "~$")):
                        tree.skipped += 1
                        continue
                    if not _safe_name(item.name):
                        tree.errors.append((path.relative_to(root).as_posix(), "unsupported_name"))
                        continue
                    child = path / item.name
                    relative = child.relative_to(root).as_posix()
                    try:
                        info = _entry_stat(child, item)
                    except OSError:
                        tree.errors.append((relative, "unreadable_entry"))
                        continue
                    if _link(info) or getattr(info, "st_file_attributes", 0) & (
                        stat.FILE_ATTRIBUTE_HIDDEN | stat.FILE_ATTRIBUTE_SYSTEM
                    ):
                        tree.skipped += 1
                        continue
                    if info.st_dev != tree.directories[root][0]:
                        tree.errors.append((relative, "other_mount"))
                    elif stat.S_ISDIR(info.st_mode):
                        identity = (info.st_dev, info.st_ino)
                        if identity in seen or not info.st_ino:
                            tree.errors.append((relative, "directory_alias"))
                            continue
                        seen.add(identity)
                        tree.directories[child] = identity
                        todo.append(child)
                    elif (
                        not stat.S_ISREG(info.st_mode)
                        or info.st_nlink != 1
                        or (child.suffix.lower() not in SUPPORTED_EXTENSIONS)
                    ):
                        tree.skipped += 1
                    elif (key := relative_key(relative)) in tree.files or key in ambiguous:
                        # A case-sensitive directory on a case-insensitive client
                        # can contain names that normalize to one source.
                        tree.files.pop(key, None)
                        ambiguous.add(key)
                        tree.errors.append((relative, "ambiguous_path"))
                    else:
                        tree.files[key] = (relative, _fingerprint(info))
            tree.check_directory(path)
        except (OSError, Changed):
            tree.errors.append((path.relative_to(root).as_posix(), "incomplete_scan"))
    return tree
