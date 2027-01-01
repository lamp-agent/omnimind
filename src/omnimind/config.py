"""Local ownership and bearer grants. Never infer identity from query parameters."""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import sqlite3
from contextlib import closing
from pathlib import Path

from .types import Principal


def default_principal() -> Principal:
    return Principal(os.environ.get("OMNIMIND_TENANT", "local"), frozenset({"*"}), True)


def home() -> Path:
    return Path(os.getenv("OMNIMIND_HOME", ".omnimind")).expanduser()


def existing_home() -> Path:
    """Check the catalog before a reader can initialize or migrate a restore target."""
    root = home()
    path = root.resolve() / "catalog.sqlite3"
    if not path.is_file():
        raise ValueError("Library not found")
    # An empty placeholder or an unrelated SQLite file must not become a new library.
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)) as db:
            db.execute("BEGIN")
            if db.execute("PRAGMA user_version").fetchone()[0] != 1:
                raise ValueError("Expected an existing OmniMind catalog (schema version 1)")
            db.execute("SELECT key, value FROM settings LIMIT 0")
            db.execute("SELECT id FROM documents LIMIT 0")
            db.execute("SELECT id, doc, seq FROM chunks LIMIT 0")
    except sqlite3.DatabaseError as exc:
        raise ValueError("Cannot read the existing OmniMind catalog") from exc
    return root


class Access:
    """Load digests only. Re-read the small grant file for every authorization."""

    def __init__(self):
        value = os.getenv("OMNIMIND_ACCESS_FILE")
        self.path = Path(value).resolve() if value else None
        self.local = self.path is None
        if not self.local:
            self._load()

    def _load(self) -> dict[str, Principal]:
        assert self.path is not None
        entries = json.loads(self.path.read_text(encoding="utf-8-sig"))["tokens"]
        if not isinstance(entries, list):
            raise ValueError("Expected a list of access grants")
        result = {}
        for item in entries:
            digest = item["sha256"]
            collections = item["collections"]
            tenant, subject = item["tenant"], item["subject"]
            write = item.get("write", False)
            if (
                not re.fullmatch("[0-9a-f]{64}", digest)
                or digest in result
                or not isinstance(write, bool)
                or not isinstance(collections, list)
                or not collections
                or not all(
                    isinstance(v, str) and v.strip() for v in [tenant, subject, *collections]
                )
            ):
                raise ValueError("Invalid or duplicate access grant")
            result[digest] = Principal(tenant, frozenset(collections), write, subject)
        return result

    def ready(self) -> bool:
        """Check for an unreadable or malformed grant file without requiring a client token."""
        try:
            if not self.local:
                self._load()
        except (OSError, ValueError, KeyError, TypeError, RecursionError):
            return False
        return True

    def authorize(self, token: str | None) -> Principal:
        if self.local:
            return default_principal()
        if token:
            candidate = hashlib.sha256(token.encode()).hexdigest()
            try:
                for digest, principal in self._load().items():
                    if hmac.compare_digest(candidate, digest):
                        return principal
            except (OSError, ValueError, KeyError, TypeError, RecursionError) as exc:
                raise PermissionError("Access configuration unavailable") from exc
        raise PermissionError("A valid bearer token is required")
