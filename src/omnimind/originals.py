"""Check local file identity and the archived originals of retained revisions."""

from __future__ import annotations

import hashlib
import os
import re
import stat
from contextlib import nullcontext
from dataclasses import dataclass, field
from pathlib import Path

from .media import SUPPORTED_EXTENSIONS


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


class InvalidOriginal(ValueError):
    """A retained original is unavailable or disagrees with its catalog entry."""

    def __init__(self):
        super().__init__("Archived original unavailable or inconsistent. Run omnimind verify.")


@dataclass
class Originals:
    root: Path
    full: bool
    checked: dict[Path, tuple] = field(default_factory=dict)
    invalid: set[Path] = field(default_factory=set)

    def check(self, digest, suffix, size, *, required=True, verify=False) -> bool:
        """Return False only for an optional, previously unseen, absent original."""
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
                    return False
                raise
            if fingerprint[2] != size:
                raise Changed
            if self.full or verify:
                if path in self.checked:
                    if self.checked[path] != fingerprint:
                        raise Changed
                else:
                    if _read_path(path, fingerprint) != digest:
                        raise Changed
                    if _fingerprint(path.lstat()) != fingerprint:
                        raise Changed
                    self.checked[path] = fingerprint
            return True
        except (Changed, OSError) as exc:
            self.invalid.add(path)
            raise InvalidOriginal from exc

    def recheck(self):
        """Only compare metadata under the writer lock. Hashing happens before it."""
        _directory(self.root)
        for path, expected in self.checked.items():
            if _fingerprint(path.lstat()) != expected:
                raise Changed
