"""Per-revision sync ownership and historical, scoped retirement."""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from itertools import islice
from pathlib import Path
from typing import TYPE_CHECKING

from ..originals import Changed
from ..storage import publication_time
from ..types import Principal
from .files import scan

if TYPE_CHECKING:
    from ..core import KnowledgeBase


# An ordinary upload with the same source name must never acquire ownership.
# The link disappears automatically when the whole source is explicitly deleted.
_SCHEMA = """CREATE TABLE IF NOT EXISTS folder_revisions (
    doc TEXT PRIMARY KEY REFERENCES documents(id) ON DELETE CASCADE,
    folder TEXT NOT NULL,
    identity TEXT NOT NULL
) WITHOUT ROWID"""


class Conflict(Exception):
    """Another publisher owns this source or changed it since our scan."""

    def __init__(self, keys=()):
        super().__init__("Source publication changed")
        self.keys = keys


@dataclass(frozen=True)
class CatalogView:
    kb: KnowledgeBase | None
    who: Principal
    collection: str
    folder: str

    @classmethod
    def for_folder(cls, kb, who, collection, root: Path):
        name = os.path.normcase(str(root))
        raw = json.dumps([who.tenant, collection, name], ensure_ascii=True).encode()
        return cls(kb, who, collection, hashlib.sha256(raw).hexdigest()[:32])

    @property
    def prefix(self):
        return "folder/" + self.folder + "/"

    def other_sources(self, folder_name, relative_paths):
        """Find current IDs matching directory ingest labels, without assuming ownership."""
        paths = iter(relative_paths)
        matches = {}
        with self.kb.connection() as db:
            while batch := list(islice(paths, 400)):
                names = {f"{folder_name}/{path}": path for path in batch}
                for source, document_id in db.execute(
                    """SELECT source, id FROM documents
                       WHERE tenant=? AND collection=? AND retired_at IS NULL
                       AND source IN (SELECT value FROM json_each(?))""",
                    (self.who.tenant, self.collection, json.dumps(list(names))),
                ):
                    matches[names[source]] = document_id
        return matches

    def latest(self, identity):
        """Include retired heads so a returning file can publish its next version."""
        with self.kb.connection() as db:
            has_owners = db.execute(
                "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='folder_revisions'"
            ).fetchone()
            ownership = "f.folder, f.identity" if has_owners else "NULL AS folder, NULL AS identity"
            join = "LEFT JOIN folder_revisions f ON f.doc=d.id" if has_owners else ""
            rows = db.execute(
                f"""SELECT d.id,d.version,d.source,d.title,d.tags,d.digest,d.suffix,d.size,
                    d.modality,d.extractor,
                    d.created_at,d.retired_at,{ownership} FROM documents d {join}
                    WHERE d.tenant=? AND d.collection=? AND d.source GLOB ?
                    AND NOT EXISTS (SELECT 1 FROM documents later WHERE later.tenant=d.tenant
                    AND later.collection=d.collection AND later.source=d.source
                    AND later.version>d.version)""",
                (self.who.tenant, self.collection, self.prefix + "*"),
            )
            heads = {}
            for row in rows:
                if row["folder"] == self.folder and row["identity"] != identity:
                    raise Changed
                heads[row["source"][len(self.prefix) :]] = {
                    **row,
                    "same_extraction": not row["retired_at"] and self.kb._same_extraction(db, row),
                }
            return heads

    def claim(self, db, old, doc, key, expected, identity):
        """Called in ingest's publication transaction, before committing any changes."""
        current = expected if expected and not expected["retired_at"] else None
        if (old and old["id"]) != (current and current["id"]):
            raise Conflict
        previous = db.execute(
            """SELECT id FROM documents WHERE tenant=? AND collection=? AND source=?
               AND id<>? ORDER BY version DESC LIMIT 1""",
            (self.who.tenant, self.collection, self.prefix + key, doc),
        ).fetchone()
        if (previous and previous["id"]) != (expected and expected["id"]):
            raise Conflict
        db.execute(_SCHEMA)
        db.execute("INSERT INTO folder_revisions VALUES(?,?,?)", (doc, self.folder, identity))

    def _check_present(self, db, present, identity):
        # A concurrent upload or deletion may supersede even an unchanged source
        # while we process another file. One JSON parameter avoids SQLite's
        # variable limit and lets each probe use the document and owner keys.
        stale = {
            key
            for (key,) in db.execute(
                """SELECT item.key FROM json_each(?) AS item
                   WHERE NOT EXISTS (
                       SELECT 1 FROM documents d JOIN folder_revisions f ON f.doc=d.id
                       WHERE d.id=item.value AND d.tenant=? AND d.collection=?
                         AND d.source=(? || item.key) AND d.retired_at IS NULL
                         AND f.folder=? AND f.identity=?
                   )""",
                (
                    json.dumps(present, ensure_ascii=False),
                    self.who.tenant,
                    self.collection,
                    self.prefix,
                    self.folder,
                    identity,
                ),
            )
        }
        if stale:
            raise Conflict(stale)

    def retire(self, tree, missing, check_grant, present, originals, latest_present):
        """All retirements use one transaction. They preserve evidence and original bytes."""
        with self.kb._writer, self.kb.connection(write=True) as db:
            self._check_present(db, present, tree.identity)
            # A rename publishes the new path first. If UTC moves backwards,
            # withdrawing the old path too early would leave a gap in as-of
            # searches. Unchanged heads matter when retrying a stalled pass.
            latest_missing = max(row["created_at"] for row in missing.values())
            now = publication_time(max(latest_present, latest_missing))
            for key, row in missing.items():
                tree.check_missing(key)
                changed = db.execute(
                    """UPDATE documents SET retired_at=? WHERE tenant=? AND collection=?
                       AND source=? AND id=? AND retired_at IS NULL AND created_at < ?
                       AND EXISTS (SELECT 1 FROM folder_revisions f WHERE f.doc=documents.id
                           AND f.folder=? AND f.identity=?)""",
                    (
                        now,
                        self.who.tenant,
                        self.collection,
                        self.prefix + key,
                        row["id"],
                        now,
                        self.folder,
                        tree.identity,
                    ),
                )
                if changed.rowcount != 1:
                    raise Conflict
            originals.recheck()
            # An early missing path may have returned while we checked later
            # paths. Recheck directory entries and metadata without opening files.
            if scan(tree.root) != tree:
                raise Changed
            check_grant()
            db.execute("UPDATE settings SET value=CAST(value AS INTEGER)+1 WHERE key='epoch'")
