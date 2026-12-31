"""Rehearse an offline upgrade and rollback using two trusted OmniMind source trees."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from contextlib import closing
from pathlib import Path

_CURRENT = "Maple pressure valve"
_OLD = "Willow pressure valve"
_UPDATE = "Juniper service interval"


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _principals():
    from omnimind.types import Principal

    return (
        Principal("support", frozenset({"*"}), True),
        Principal("support", frozenset({"guides"})),
        Principal("other", frozenset({"*"}), True),
    )


def _seed(work):
    from PIL import Image

    from omnimind.core import KnowledgeBase

    owner, _, other = _principals()
    refs = {}
    with closing(KnowledgeBase(work / "live")) as kb:
        # Duplicate current text in other scopes. Matching the query alone must not grant access.
        for key, who, collection, text in (
            ("old", owner, "guides", _OLD),
            ("current", owner, "guides", _CURRENT),
            ("draft", owner, "drafts", _CURRENT),
            ("foreign", other, "guides", _CURRENT),
        ):
            path = work / "manual.txt"
            path.write_text(text, encoding="utf8")
            doc = kb.ingest(who, path, collection, source="manual")
            refs[key] = kb.segments(who, doc["id"])[0]["id"]
        picture = work / "valve.png"
        Image.new("RGB", (72, 48), "orange").save(picture)
        doc = kb.ingest(owner, picture, "guides")
        refs["image"] = kb.segments(owner, doc["id"])[0]["id"]
        kb.bind_media(owner, refs["current"], refs["image"], start=0, end=5)
        return {"refs": refs, "before": _check(kb, refs)}


def _denied(error, function, *args):
    try:
        function(*args)
    except error:
        return
    raise RuntimeError(f"Grant check failed for {function.__name__}")


def _check(kb, refs, *, updated=False):
    """Compare stable logical rows, without comparing database pages or derived caches."""
    from omnimind.verify import verify

    owner, reader, other = _principals()
    old, current, image = (kb.evidence(reader, refs[key]) for key in ("old", "current", "image"))
    versions = kb.versions(reader, current["document_id"])
    _require(
        [row["id"] for row in versions] == [current["document_id"], old["document_id"]]
        and [row["version"] for row in versions] == [2, 1]
        and current["is_current"]
        and not old["is_current"],
        "Revision history changed",
    )
    for hit, text in ((old, _OLD), (current, _CURRENT)):
        original = kb.content(reader, hit["document_id"])
        _require(hit["text"] == original.read_text(encoding="utf8") == text, "Original changed")
    attached = kb.attachments(reader, current["id"])
    _require(
        len(attached) == 1
        and attached[0]["id"] == image["id"]
        and attached[0]["scores"]["anchor_text"] == "Maple"
        and attached[0]["scores"]["binding"]
        == {"text_id": current["id"], "media_id": image["id"], "start": 0, "end": 5}
        and kb.preview(reader, image["id"]),
        "Attachment or preview changed",
    )
    for mode in ("lexical", "dense"):
        hits = kb.search(reader, _CURRENT, mode=mode, modalities=["text"])
        _require([h["id"] for h in hits] == [current["id"]], f"Incorrect scoped {mode} hits")
    for key, authorized in (("draft", owner), ("foreign", other)):
        hidden = kb.evidence(authorized, refs[key])
        _denied(KeyError, kb.evidence, reader, hidden["id"])
        _denied(KeyError, kb.content, reader, hidden["document_id"])
    _denied(PermissionError, kb.documents, reader, "drafts")
    _denied(PermissionError, kb.unbind_media, reader, current["id"], image["id"])

    reports = [verify(kb.root, who) for who in (owner, other)]
    _require(all(report["ok"] for report in reports), "Library verification failed")
    with kb.connection() as db:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        _require(
            version == 1
            and db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            and not db.execute("PRAGMA foreign_key_check").fetchone(),
            "Unexpected schema version or database integrity failure",
        )
        rows = db.execute(
            """SELECT c.seq,c.id,c.doc,c.text,c.meta,d.digest,d.tenant,d.collection,d.source,
                      d.title,d.tags,d.version,d.created_at,d.retired_at,w.rowid,w.heading,w.body,
                      hex(v.vec),hex(p.jpeg)
               FROM chunks c JOIN documents d ON d.id=c.doc JOIN words w ON w.rowid=c.seq
               JOIN vectors v ON v.seq=c.seq LEFT JOIN previews p ON p.seq=c.seq
               ORDER BY c.seq"""
        ).fetchall()
        has_sync = db.execute(
            "SELECT 1 FROM sqlite_schema WHERE type='table' AND name='folder_revisions'"
        ).fetchone()
        folders = (
            db.execute("SELECT count(*) FROM folder_revisions").fetchone()[0] if has_sync else 0
        )
    _require(
        len(rows) == len(refs) + int(updated) and folders == int(updated),
        "Wrong number of stored revisions",
    )
    # Compare old evidence even after the new release has also appended rows.
    original = [list(row) for row in rows if row["id"] in refs.values()]
    _require(len(original) == len(refs), "Old evidence IDs changed")
    signature = hashlib.sha256(json.dumps(original).encode()).hexdigest()
    return {
        "user_version": version,
        "revisions": sum(r["revisions"] for r in reports),
        "segments": sum(r["segments"] for r in reports),
        "bindings": sum(r["media_bindings"] for r in reports),
        "folder_revisions": folders,
        "signature": signature,
    }


def _upgrade(work, seed):
    from omnimind.core import KnowledgeBase
    from omnimind.folder_sync import sync_folder
    from omnimind.recovery import backup, restore

    owner, _, _ = _principals()
    live, recovered = work / "live", work / "recovered"
    pre, post = work / "pre", work / "post"
    # Capture the old catalog before the new KnowledgeBase constructor can touch its schema.
    before = backup(live, pre)
    _require(before["tenants"] == 2 and before["objects"] == 3, "Missing retained originals")
    folder = work / "incoming"
    folder.mkdir()
    (folder / "service.txt").write_text(_UPDATE, encoding="utf8")
    with closing(KnowledgeBase(live)) as kb:
        _require(_check(kb, seed["refs"]) == seed["before"], "Upgrade changed old data")
        result = sync_folder(kb, owner, folder, "updates")
        _require(result["ok"] and result["counts"]["added"] == 1, "New publication failed")
        upgraded = _check(kb, seed["refs"], updated=True)
        _require(upgraded["signature"] == seed["before"]["signature"], "Old evidence changed")
        update_id = kb.search(owner, _UPDATE, collection="updates", mode="lexical")[0]["id"]

    after = backup(live, post)
    _require(after["tenants"] == 2 and after["objects"] == 4, "Missing upgraded originals")
    _require(restore(post, recovered) == after, "Upgraded snapshot mismatch")
    with closing(KnowledgeBase(recovered)) as kb:
        restored = _check(kb, seed["refs"], updated=True)
        _require(restored == upgraded, "Recovered library changed")
        _require(kb.evidence(owner, update_id)["text"] == _UPDATE, "Missing new evidence")
        for mode in ("lexical", "dense"):
            hits = kb.search(owner, _UPDATE, collection="updates", mode=mode)
            _require([h["id"] for h in hits] == [update_id], f"Missing upgraded {mode} hit")
        result = sync_folder(kb, owner, folder, "updates", dry_run=True)
        _require(result["ok"] and result["counts"]["unchanged"] == 1, "Lost sync ownership")

    _require(restore(pre, work / "rollback") == before, "Pre-upgrade snapshot mismatch")
    return {"upgraded": upgraded, "restored": restored}


def _rollback(work, seed):
    from omnimind.core import KnowledgeBase
    from omnimind.verify import verify

    owner, _, _ = _principals()
    with closing(KnowledgeBase(work / "rollback")) as kb:
        check = _check(kb, seed["refs"])
        _require(check == seed["before"] and not kb.documents(owner, "updates"), "Rollback changed")
        path = work / "rollback.txt"
        path.write_text("Cedar inspection", encoding="utf8")
        doc = kb.ingest(owner, path, "guides")
        hits = kb.search(owner, "Cedar", mode="lexical")
        _require(
            hits and hits[0]["document_id"] == doc["id"] and verify(kb.root, owner)["ok"],
            "Old release cannot publish after rollback",
        )
        return check


def _worker():
    step, source, version, seed = json.load(sys.stdin)
    sys.path.insert(0, source)
    import omnimind

    _require(
        Path(omnimind.__file__).resolve() == Path(source) / "omnimind" / "__init__.py"
        and omnimind.__version__ == version,
        "Imported package does not match the requested source tree and version",
    )
    print(json.dumps(_exercise(step, Path.cwd(), version, seed)))


def _exercise(step, work, version, seed):
    if step == "seed":
        result = _seed(work)
        has_sync = _release(version) >= (0, 17, 0)
    else:
        result = {"upgrade": _upgrade, "rollback": _rollback}[step](work, seed)
        # Do not ask a release without sync support to process the newer catalog.
        has_sync = "folder_sync" in seed
    if has_sync:
        from benchmarks import upgrade_sync

        result["folder_sync"] = upgrade_sync.exercise(
            step, work, seed["folder_sync"] if seed else None
        )
    return result


def _run_step(step, work, source, version, seed=None):
    # No server grants, client settings, user model configuration or import paths are inherited.
    env = {
        key: os.environ[key]
        for key in ("PATH", "SYSTEMROOT", "WINDIR", "LD_LIBRARY_PATH")
        if key in os.environ
    }
    env.update({key: str(work) for key in ("HOME", "USERPROFILE", "TMPDIR", "TMP", "TEMP")})
    env.update(
        OMNIMIND_ENCODER="local",
        CUDA_VISIBLE_DEVICES="",
        HF_HUB_OFFLINE="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    launch = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from benchmarks.upgrade import _worker; _worker()"
    )
    proc = subprocess.run(
        [
            sys.executable,
            "-I",
            "-B",
            "-X",
            "utf8",
            "-c",
            launch,
            str(Path(__file__).resolve().parents[1]),
        ],
        input=json.dumps([step, str(source), version, seed]),
        capture_output=True,
        cwd=work,
        env=env,
        encoding="utf8",
        timeout=120,
    )
    if proc.returncode:
        raise RuntimeError(f"{step} failed under OmniMind {version}\n{proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _version(source):
    manifest = source.parent / "pyproject.toml"
    if not (source / "omnimind" / "__init__.py").is_file() or not manifest.is_file():
        raise ValueError("Expected the src directory of a trusted OmniMind checkout")
    project = tomllib.loads(manifest.read_text(encoding="utf8")).get("project", {})
    version = project.get("version")
    if (
        project.get("name") != "lamp-omnimind"
        or not isinstance(version, str)
        or not re.fullmatch(r"\d+\.\d+\.\d+", version)
    ):
        raise ValueError("Expected an OmniMind release with a numeric version")
    return version


def _release(version):
    return tuple(map(int, version.split(".")))


def _rehearse(previous_src, current_src, previous, current):
    with tempfile.TemporaryDirectory(prefix="omnimind-upgrade-") as tmp:
        work = Path(tmp)
        seed = _run_step("seed", work, previous_src, previous)
        phases = _run_step("upgrade", work, current_src, current, seed)
        rollback = _run_step("rollback", work, previous_src, previous, seed)
    sync = None
    if "folder_sync" in seed:
        restored = phases.pop("folder_sync")
        rolled_back = rollback.pop("folder_sync")
        _require(restored == rolled_back, "Folder sync behavior differs after rollback")
        sync = {
            "before": len(seed["folder_sync"]["rows"]),
            "restored": restored,
            "rolled_back": rolled_back,
        }
    checks = {"before": seed["before"], **phases, "rolled_back": rollback}
    for row in checks.values():
        del row["signature"]
    if sync is not None:
        checks["folder_sync"] = sync
    return checks


def run(previous_src: Path, current_src: Path) -> dict:
    previous_src, current_src = previous_src.resolve(), current_src.resolve()
    previous, current = _version(previous_src), _version(current_src)
    if _release(previous) >= _release(current):
        raise ValueError("The previous source must have a lower version than the current source")
    checks = _rehearse(previous_src, current_src, previous, current)
    return {"ok": True, "previous": previous, "current": current, "rollback_write": True, **checks}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--previous-src", type=Path, required=True, help="Older checkout's src directory"
    )
    parser.add_argument(
        "--current-src", type=Path, default=Path(__file__).resolve().parents[1] / "src"
    )
    args = parser.parse_args()
    print(json.dumps(run(args.previous_src, args.current_src), indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
