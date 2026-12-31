"""Exercise an existing synchronized folder in the isolated upgrade workers."""

from __future__ import annotations

import hashlib
import json
from contextlib import closing

from benchmarks.upgrade import _denied, _principals, _require

_QUERY = "Orchard service schedule"
_A1, _A2, _A3, _B, _C = (f"{_QUERY} {word}" for word in ("red", "blue", "green", "east", "west"))
_TAGS = ["field"]


def _scan(kb, folder, who, collection="guides", **expected):
    from omnimind.folder_sync import sync_folder

    report = sync_folder(kb, who, folder, collection, tags=_TAGS, retire_missing=True)
    counts = {key: n for key, n in report["counts"].items() if n}
    errors = [item["path"] for item in report["items"] if item["action"] == "errors"]
    _require(
        counts == expected
        and report["ok"] == ("errors" not in expected)
        and errors == (["broken.png"] if "errors" in expected else []),
        f"Unexpected folder sync counts: {counts}, expected {expected}",
    )
    return counts


def _snapshot(kb, *, changed=False, withdrawn=False, previous=None):
    """Check public reads and compare immutable rows separately from retirement times."""
    owner, reader, other = _principals()
    expected = {
        (owner.tenant, "guides", "a.txt", 1): (_A1, False),
        (owner.tenant, "guides", "a.txt", 2): (_A2, not changed),
        (owner.tenant, "guides", "b.txt", 1): (_B, not withdrawn),
        (owner.tenant, "guides", "c.txt", 1): (_C, False),
        (owner.tenant, "drafts", "b.txt", 1): (_B, True),
        (other.tenant, "guides", "b.txt", 1): (_B, True),
    }
    if changed:
        expected[owner.tenant, "guides", "a.txt", 3] = (_A3, True)
        expected[owner.tenant, "guides", "c.txt", 2] = (_C, True)
        expected[owner.tenant, "guides", "d.txt", 1] = (_B, True)
    with kb.connection() as db:
        epoch = int(db.execute("SELECT value FROM settings WHERE key='epoch'").fetchone()[0])
        rows = db.execute(
            """SELECT d.retired_at,d.id AS doc,d.tenant,d.collection,d.source,d.title,d.version,
                      d.created_at,d.tags,d.digest,d.extractor,f.folder,f.identity,
                      c.seq,c.id,c.text,c.meta,w.rowid,w.heading,w.body,hex(v.vec)
               FROM documents d JOIN folder_revisions f ON f.doc=d.id
               JOIN chunks c ON c.doc=d.id JOIN words w ON w.rowid=c.seq
               JOIN vectors v ON v.seq=c.seq"""
        ).fetchall()
        total = db.execute("SELECT count(*) FROM documents").fetchone()[0]
    _require(len(rows) == total == len(expected), "Incomplete synchronized revision history")
    signatures, retired, visible = {}, {}, set()
    for row in rows:
        key = row["tenant"], row["collection"], row["title"], row["version"]
        _require(key in expected, "Unexpected synchronized source or version")
        text, current = expected.pop(key)
        eid = row["id"]
        _require(
            row["source"] == f"folder/{row['folder']}/{row['title']}"
            and row["text"] == text
            and json.loads(row["tags"]) == _TAGS
            and (row["retired_at"] is None) == current,
            "Incorrect synchronized revision or withdrawal",
        )
        # Only retired_at (first column) can change when a newer version appears.
        signatures[eid] = hashlib.sha256(json.dumps(row[1:]).encode()).hexdigest()
        if not current:
            retired[eid] = row["retired_at"]
        if key[:2] != (reader.tenant, "guides"):
            _denied(KeyError, kb.evidence, reader, eid)
            _denied(KeyError, kb.content, reader, row["doc"])
            continue
        hit = kb.evidence(reader, eid)
        _require(
            hit["document_id"] == row["doc"]
            and hit["is_current"] == current
            and hit["text"] == kb.content(reader, row["doc"]).read_text(encoding="utf8") == text,
            "Synchronized citation or original changed",
        )
        if current:
            visible.add(eid)
    for mode in ("lexical", "dense"):
        hits = kb.search(reader, _QUERY, mode=mode)
        _require({hit["id"] for hit in hits} == visible, f"Incorrect scoped {mode} sync hits")
    if previous is not None:
        _require(
            previous["rows"].items() <= signatures.items()
            and previous["retired"].items() <= retired.items(),
            "Earlier sync history or index changed",
        )
    return {"rows": signatures, "retired": retired, "epoch": epoch}


def _seed(kb, folder):
    owner, _, other = _principals()
    folder.mkdir()
    (folder / "b.txt").write_text(_B, encoding="utf8")
    # The same bytes and relative path must survive retirement in a different scope.
    _scan(kb, folder, owner, "drafts", added=1)
    _scan(kb, folder, other, added=1)
    (folder / "a.txt").write_text(_A1, encoding="utf8")
    (folder / "c.txt").write_text(_C, encoding="utf8")
    _scan(kb, folder, owner, added=3)
    (folder / "a.txt").write_text(_A2, encoding="utf8")
    (folder / "c.txt").unlink()
    _scan(kb, folder, owner, updated=1, unchanged=1, retired=1)
    return _snapshot(kb)


def _change(kb, folder, before):
    owner, reader, _ = _principals()
    _require(_snapshot(kb) == before, "Pre-existing sync history or ownership changed")
    _denied(PermissionError, _scan, kb, folder, reader)
    _scan(kb, folder, owner, unchanged=2)
    _require(_snapshot(kb) == before, "Unchanged sync modified the old catalog")
    (folder / "a.txt").write_text(_A3, encoding="utf8")
    (folder / "b.txt").rename(folder / "d.txt")
    (folder / "c.txt").write_text(_C, encoding="utf8")
    (folder / "broken.png").write_bytes(b"not an image")
    partial = _scan(kb, folder, owner, updated=2, added=1, missing=1, errors=1)
    return partial, _snapshot(kb, changed=True, previous=before)


def _retry(kb, folder, partial, interrupted):
    from omnimind.verify import verify

    owner, _, other = _principals()
    _require(_snapshot(kb, changed=True) == interrupted, "Partial sync changed before retry")
    (folder / "broken.png").unlink()
    retry = _scan(kb, folder, owner, unchanged=3, retired=1)
    final = _snapshot(kb, changed=True, withdrawn=True, previous=interrupted)
    _require(final["epoch"] == interrupted["epoch"] + 1, "Incorrect withdrawal epoch")
    repeat = _scan(kb, folder, owner, unchanged=3)
    _require(_snapshot(kb, changed=True, withdrawn=True) == final, "Repeated sync changed data")
    _require(all(verify(kb.root, who)["ok"] for who in (owner, other)), "Sync verify failed")
    return {
        "folder_revisions": len(final["rows"]),
        "partial": partial,
        "retry": retry,
        "repeat": repeat,
    }


def exercise(step, work, before=None):
    from omnimind.core import KnowledgeBase

    folder, live = work / "managed", work / "sync-live"
    rollback = work / "sync-rollback"
    if step == "seed":
        with closing(KnowledgeBase(live)) as kb:
            return _seed(kb, folder)
    if step == "rollback":
        # Rewind only the files. Replacing the directory would invalidate its stored identity.
        (folder / "d.txt").rename(folder / "b.txt")
        (folder / "c.txt").unlink()
        (folder / "a.txt").write_text(_A2, encoding="utf8")
        with closing(KnowledgeBase(rollback)) as kb:
            return _retry(kb, folder, *_change(kb, folder, before))

    from omnimind.recovery import backup, restore

    pre, post, recovered = work / "sync-pre", work / "sync-post", work / "sync-recovered"
    original = backup(live, pre)
    with closing(KnowledgeBase(live)) as kb:
        partial, interrupted = _change(kb, folder, before)
    # The upserts committed, but the failed image kept the old name searchable.
    saved = backup(live, post)
    _require(restore(post, recovered) == saved, "Partial sync snapshot mismatch")
    with closing(KnowledgeBase(recovered)) as kb:
        summary = _retry(kb, folder, partial, interrupted)
    _require(restore(pre, rollback) == original, "Old sync snapshot mismatch")
    return summary
