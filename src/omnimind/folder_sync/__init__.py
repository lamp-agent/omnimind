"""One-pass and polling sync from a local folder into a versioned collection."""

from __future__ import annotations

import json
import math
import os
import sqlite3
import tempfile
import time
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from ..media import modality_for
from ..originals import Changed, InvalidOriginal, Originals
from ..storage import ClockNotAdvanced, scope
from ..types import Principal
from .catalog import CatalogView, Conflict
from .files import scan

if TYPE_CHECKING:
    from ..core import KnowledgeBase

__all__ = ["sync_folder", "watch_folder"]

_ACTIONS = ("added", "updated", "unchanged", "missing", "retired", "skipped", "errors")


class _GrantChanged(PermissionError):
    pass


def catalog_exists(root: Path) -> bool:
    """Only an absent catalog is new. Propagate permission and invalid path errors."""
    try:
        (root / "catalog.sqlite3").lstat()
    except FileNotFoundError:
        return False
    return True


def _tags(tags):
    if tags is None:
        return []
    if (
        not isinstance(tags, list)
        or len(tags) > 48
        or any(not isinstance(tag, str) or not tag.strip() or len(tag) > 80 for tag in tags)
    ):
        raise ValueError("Invalid tags")
    return sorted({tag.strip() for tag in tags})


def _publish(catalog, tree, key, row, tags, check_grant, dry_run, originals):
    if row and row["folder"] != catalog.folder:
        raise Conflict
    relative, fingerprint = tree.files[key]
    path = Path(relative)
    suffix = path.suffix.lower()
    title = path.name.strip()
    source = catalog.prefix + key
    if len(source) > 512 or not title:
        raise ValueError("Invalid source name")
    digest = None
    if (
        row
        and row["retired_at"] is None
        and row["title"] == title
        and row["extractor"] == catalog.kb._extractor_for(modality_for(path))
        and row["size"] == fingerprint[2]
        and json.loads(row["tags"]) == tags
    ):
        digest = tree.read(key)
        if digest == row["digest"]:
            return "unchanged", row

    action = "added" if row is None else "updated"
    if dry_run:
        if digest is None:
            digest = tree.read(key)
        if originals is not None:
            originals.check(digest, suffix, fingerprint[2], required=False)
        return action, None

    # Give the media parsers a stable, private copy. Unchanged files never
    # reach this path. Check the live path again after potentially slow inference.
    claimed = False

    def claim(db, old, doc):
        nonlocal claimed
        tree.check_file(key)
        check_grant()
        catalog.claim(db, old, doc, key, row, tree.identity)
        claimed = True

    with tempfile.TemporaryDirectory(prefix="folder-", dir=catalog.kb.root) as scratch:
        snapshot = Path(scratch) / ("input" + suffix)
        copied = tree.read(key, snapshot)
        if digest is not None and copied != digest:
            raise Changed
        originals.check(copied, suffix, fingerprint[2], required=False)
        check_grant()
        doc = catalog.kb.ingest(
            catalog.who,
            snapshot,
            catalog.collection,
            source=source,
            title=title,
            tags=tags,
            _before_publish=claim,
            _originals=originals,
        )
        if not claimed:
            # An identical upload won the race. Never adopt its document ID.
            raise Conflict
        originals.check(copied, suffix, fingerprint[2])
        return action, doc


def sync_folder(
    kb: KnowledgeBase | Path,
    who: Principal,
    folder: Path,
    collection: str,
    *,
    tags: list[str] | None = None,
    dry_run: bool = False,
    retire_missing: bool = False,
    allow_empty: bool = False,
    resume: bool = False,
    authorize: Callable[[], Principal] | None = None,
) -> dict:
    """Sync once. A bare library path is only valid for a first preview without a catalog."""

    def check_grant():
        if authorize is not None:
            try:
                active = authorize()
            except (OSError, KeyError, ValueError, TypeError) as exc:
                raise _GrantChanged("Folder sync grant unavailable") from exc
            if active != who:
                raise _GrantChanged("Folder sync grant changed")

    if not who.write:
        raise PermissionError("Read-only grant")
    if not isinstance(collection, str):
        raise ValueError("Choose one collection")
    scope(who, collection)
    check_grant()
    if not all(type(flag) is bool for flag in (dry_run, retire_missing, allow_empty, resume)):
        raise ValueError("Expected boolean sync options")
    if allow_empty and not retire_missing:
        raise ValueError("--allow-empty requires --retire-missing")
    labels = _tags(tags)
    root = Path(os.path.abspath(folder))
    if isinstance(kb, Path):
        data = kb.resolve()
        if not dry_run or catalog_exists(data):
            raise ValueError("Only a new library preview accepts a path without a catalog")
        kb = None
    else:
        data = kb.root
    if root.is_relative_to(data) or data.is_relative_to(root):
        raise ValueError("Keep the source folder and index in separate directory trees")
    catalog = CatalogView.for_folder(kb, who, collection, root)
    counts = dict.fromkeys(_ACTIONS, 0)
    items = []
    report = {
        "ok": True,
        "dry_run": dry_run,
        "collection": collection,
        "folder_id": catalog.folder,
        "started_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "counts": counts,
        "items": items,
    }

    other_sources = {}

    def record(path, action, doc=None, reason=None):
        item = {"path": path, "action": action}
        if doc is not None:
            item.update(document_id=doc["id"], version=doc["version"])
        if reason:
            item["reason"] = reason
        if action != "errors" and path in other_sources:
            item["other_source_document_id"] = other_sources[path]
        items.append(item)
        counts[action] += 1
        if action == "errors":
            report["ok"] = False

    try:
        tree = scan(root)
        heads = catalog.latest(tree.identity) if kb is not None else {}
        # Retired revisions still establish sync ownership after a restore.
        if resume and not any(row["folder"] == catalog.folder for row in heads.values()):
            record(".", "errors", reason="sync_history_not_found")
            return report
        if kb is not None and dry_run:
            other_sources = catalog.other_sources(
                root.name, (path for path, _ in tree.files.values())
            )
    except (Changed, OSError):
        record(".", "errors", reason="folder_unavailable_or_replaced")
        return report
    except sqlite3.Error:
        record(".", "errors", reason="catalog_unavailable")
        return report

    counts["skipped"] = tree.skipped
    for path, reason in tree.errors:
        record(path, "errors", reason=reason)

    current = {
        key: row
        for key, row in heads.items()
        if row["folder"] == catalog.folder and row["retired_at"] is None
    }
    missing = {key: row for key, row in current.items() if key not in tree.files}
    verify_bytes = bool(retire_missing and missing and report["ok"] and (tree.files or allow_empty))
    originals = Originals(kb.objects, full=verify_bytes) if kb is not None else None
    # Check all current heads first. A renamed file with the same bytes could
    # otherwise recreate a missing object and mask the damage before withdrawal.
    invalid = set()
    for key, row in current.items():
        try:
            originals.check(row["digest"], row["suffix"], row["size"])
        except InvalidOriginal:
            invalid.add(key)
            missing.pop(key, None)
            relative = tree.files[key][0] if key in tree.files else key
            record(relative, "errors", reason="invalid_original")
    present = {}
    latest_present = ""
    for key in sorted(tree.files):
        if key in invalid:
            continue
        relative, _ = tree.files[key]
        try:
            action, doc = _publish(
                catalog, tree, key, heads.get(key), labels, check_grant, dry_run, originals
            )
            if retire_missing and not dry_run:
                present[key] = doc["id"]
                latest_present = max(latest_present, doc["created_at"])
            record(relative, action, doc=doc)
        except _GrantChanged:
            raise
        except Changed:
            record(relative, "errors", reason="file_changed")
        except Conflict:
            record(relative, "errors", reason="source_conflict")
        except InvalidOriginal:
            record(relative, "errors", reason="invalid_original")
        except ClockNotAdvanced:
            record(relative, "errors", reason="clock_not_advanced")
        except (OSError, sqlite3.Error, ValueError, RuntimeError):
            record(relative, "errors", reason="read_or_index_failed")

    check_grant()
    if kb is None and catalog_exists(data):
        record(".", "errors", reason="catalog_changed")
    if retire_missing and missing and report["ok"]:
        if not tree.files and not allow_empty:
            record(".", "errors", reason="empty_folder")
        else:
            try:
                if scan(root) != tree:
                    raise Changed
                if dry_run:
                    for key in missing:
                        tree.check_missing(key)
                    originals.recheck()
                else:
                    catalog.retire(tree, missing, check_grant, present, originals, latest_present)
            except _GrantChanged:
                raise
            except Conflict as exc:
                if exc.keys:
                    # Do not report the superseded IDs as current.
                    stale = {tree.files[key][0] for key in exc.keys}
                    for index, item in enumerate(items):
                        if item["path"] in stale:
                            counts[item["action"]] -= 1
                            counts["errors"] += 1
                            items[index] = {
                                "path": item["path"],
                                "action": "errors",
                                "reason": "source_conflict",
                            }
                    report["ok"] = False
                else:
                    record(".", "errors", reason="retirement_cancelled")
            except ClockNotAdvanced:
                record(".", "errors", reason="clock_not_advanced")
            except (Changed, OSError, sqlite3.Error):
                record(".", "errors", reason="retirement_cancelled")
    for key in sorted(missing):
        action = "retired" if retire_missing and report["ok"] else "missing"
        record(key, action, doc=missing[key])
    return report


def watch_folder(
    kb: KnowledgeBase,
    authorize: Callable[[], Principal],
    folder: Path,
    collection: str,
    *,
    tags: list[str] | None = None,
    retire_missing: bool = False,
    allow_empty: bool = False,
    resume: bool = False,
    interval: float = 30,
) -> Iterator[dict]:
    """Run immediately, then wait between scans. Never switch grants during polling."""
    if type(interval) not in (int, float) or not math.isfinite(interval) or interval < 1:
        raise ValueError("Use a polling interval of at least one second")
    who = authorize()
    while True:
        yield sync_folder(
            kb,
            who,
            folder,
            collection,
            tags=tags,
            retire_missing=retire_missing,
            allow_empty=allow_empty,
            resume=resume,
            authorize=authorize,
        )
        time.sleep(interval)
