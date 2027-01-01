"""Local owner commands tested through the installed Typer argument contract."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import sys
from contextlib import closing
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from omnimind import cli, folder_sync

SYNC = ("sync-folder", "./manuals", "-c", "support", "--tag", "Model-X", "--tag", "v2")


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    for name in tuple(os.environ):
        if name.startswith("OMNIMIND_"):
            monkeypatch.delenv(name)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "live"))
    monkeypatch.setenv("OMNIMIND_TENANT", "helpdesk")
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    source = tmp_path / "manuals"
    source.mkdir()
    (source / "指引.txt").write_text("故障码: E17\n处理办法: 打开帮助页", encoding="utf8")
    return source


def _result(*args):
    return CliRunner().invoke(cli.app, list(args))


def _report(*args, status=0):
    result = _result(*args)
    assert result.exit_code == status, result.exception
    return json.loads(result.stdout)


def _grant(workspace, monkeypatch, *, write):
    token = "local-ops-fixture"
    entry = {
        "tenant": "helpdesk",
        "subject": "operator",
        "collections": ["support"],
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "write": write,
    }
    access = workspace.parent / "grants.json"
    access.write_text(json.dumps({"tokens": [entry]}), encoding="utf8")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_TOKEN", token)
    return access


@pytest.mark.parametrize(
    "args",
    [
        ("lookup", "E17", "-c", "manuals"),
        ("ticket", "Maple v2 报 E17 怎么办？"),
        ("policy", "TR-1", "--department", "Sales", "--on", "2026-10-08", "--field", "limit"),
        ("quotes", "Teal ripples"),
        ("search", "E17"),
        ("ask", "Where is the exhibit?"),
        ("evidence", "missing"),
        ("versions", "missing"),
        ("attachments", "missing"),
        ("serve", "--require-existing"),
        ("status", "--require-existing"),
        ("cache-plan",),
        ("page-index",),
        ("audio-index",),
    ],
)
def test_failed_read_keeps_the_restore_destination_available(workspace, args, monkeypatch):
    monkeypatch.setattr(
        "omnimind.http_runtime.run_server", lambda *a, **kw: pytest.fail("started with no library")
    )
    target = cli.home()
    assert not target.exists()
    failed = _result(*args)
    assert isinstance(failed.exception, ValueError), failed.output
    assert "Library not found" in str(failed.exception)
    assert not target.exists()


@pytest.mark.parametrize("placeholder", ["empty", "other", "invalid"])
def test_existing_catalog_rejects_placeholders_before_initialization(
    workspace, monkeypatch, placeholder
):
    monkeypatch.setattr(
        "omnimind.http_runtime.run_server", lambda *a, **kw: pytest.fail("launched with no catalog")
    )
    root = cli.home()
    root.mkdir()
    path = root / "catalog.sqlite3"
    if placeholder == "other":
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE unrelated(a TEXT)")
            db.execute("PRAGMA user_version=1")
    else:
        path.write_bytes(b"" if placeholder == "empty" else b"not a database")
    original = path.read_bytes()
    for args in (
        ("serve", "--require-existing"),
        ("status", "--require-existing"),
        ("lookup", "E17"),
    ):
        result = _result(*args)
        assert isinstance(result.exception, ValueError), result.output
        assert "catalog" in str(result.exception)
        assert path.read_bytes() == original and not (root / "objects").exists()


def test_guarded_start_uses_the_existing_library(workspace, monkeypatch):
    import asyncio

    import httpx

    _report(*SYNC)
    assert _report("status", "--require-existing")["tenant"] == "helpdesk"
    called = []

    async def probe(app):
        transport = httpx.ASGITransport(app=app)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client,
        ):
            response = await client.post(
                "/api/lookup", json={"code": "E17", "collection": "support"}
            )
            assert response.status_code == 200
            called.append(response.json()["hits"][0]["evidence_id"])

    monkeypatch.setattr(
        "omnimind.http_runtime.run_server", lambda app, **kw: asyncio.run(probe(app))
    )
    result = _result("serve", "--require-existing")
    assert result.exit_code == 0, result.exception
    assert called == [_report("lookup", "E17")["hits"][0]["evidence_id"]]


@pytest.mark.parametrize("name", ["OMNIMIND_HOME", "OMNIMIND_ACCESS_FILE"])
@pytest.mark.parametrize("value", [None, "", "relative"])
def test_shared_factory_requires_explicit_paths(workspace, monkeypatch, name, value):
    from omnimind.server import create_shared_app

    root = cli.home()
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(workspace.parent / "access.json"))
    if value is None:
        monkeypatch.delenv(name)
    else:
        monkeypatch.setenv(name, value)
    with pytest.raises(ValueError, match=name):
        create_shared_app()
    assert not root.exists()
    assert not (workspace.parent / ".omnimind").exists()


def test_shared_factory_checks_catalog_and_serves_the_expected_grant(workspace, monkeypatch):
    import asyncio

    import httpx

    from omnimind.server import create_shared_app

    root = cli.home()
    grant = _report("grant", "helpdesk", "agent", "-c", "support")
    path = workspace.parent / "access.json"
    path.write_text(json.dumps(grant["access_file"]), encoding="utf8")
    with monkeypatch.context() as settings:
        settings.setenv("OMNIMIND_ACCESS_FILE", str(path))
        with pytest.raises(ValueError, match="Library not found"):
            create_shared_app()
        assert not root.exists()
        root.mkdir()
        catalog = root / "catalog.sqlite3"
        catalog.touch()
        with pytest.raises(ValueError, match="existing OmniMind catalog"):
            create_shared_app()
        assert catalog.stat().st_size == 0
        catalog.unlink()
    _report(*SYNC)
    current = _report("lookup", "E17")["hits"][0]["evidence_id"]
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(path))

    async def probe():
        app = create_shared_app()
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="https://kb.example"
            ) as client,
        ):
            assert (await client.get("/healthz")).status_code == 204
            assert (await client.get("/api/status")).status_code == 401
            client.headers["Authorization"] = "Bearer " + grant["token"]
            info = (await client.get("/api/status")).raise_for_status().json()
            assert info["tenant"] == "helpdesk" and not info["write"]
            result = await client.post("/api/lookup", json={"code": "E17", "collection": "support"})
            assert result.raise_for_status().json()["hits"][0]["evidence_id"] == current

    asyncio.run(probe())


def test_restore_expectations_distinguish_missing_scope_and_missing_hit(workspace, monkeypatch):
    _report(*SYNC)
    assert _report("verify", "-c", "support", "--require-nonempty")["ok"]
    assert _report("verify", "-c", "missing")["revisions"] == 0
    for collection, tenant in (("missing", "helpdesk"), ("support", "another")):
        monkeypatch.setenv("OMNIMIND_TENANT", tenant)
        bad = _report("verify", "-c", collection, "--require-nonempty", status=2)
        assert not bad["ok"] and bad["issues"] == {"empty_scope": 1}
        assert bad["examples"] == [] and bad["revisions"] == 0
        miss = _report("lookup", "E17", "-c", collection, "--require-hit", status=2)
        assert miss == {"hits": [], "truncated": False}

    monkeypatch.setenv("OMNIMIND_TENANT", "helpdesk")
    assert _report("lookup", "E170")["hits"] == []
    assert _report("lookup", "E170", "--require-hit", status=2)["hits"] == []
    assert _report("lookup", "E17", "--tag", "v3", "--require-hit", status=2)["hits"] == []


def test_plan_cache_works_for_an_existing_reader_without_an_encoder(workspace, monkeypatch):
    _report(*SYNC)
    _report("ingest", "./manuals", "-c", "other")
    _grant(workspace, monkeypatch, write=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    plan = _report("cache-plan", "--cache-mb", "0", "--spill-mb", "1")
    assert plan["temporary_file_segments"] == plan["documents"] == plan["segments"] == 1
    assert plan["sqlite_segments"] == plan["memory_segments"] == 0
    assert _report("cache-plan", "-c", "support")["memory_segments"] == 1
    assert isinstance(_result("cache-plan", "-c", "other").exception, PermissionError)
    assert _result("cache-plan", "--cache-mb", "-1").exit_code == 2
    assert _result("cache-plan", "--spill-mb", "65537").exit_code == 2


def test_preview_warns_about_an_independent_directory_import(workspace):
    manual = _report("ingest", "./manuals", "-c", "support")
    (workspace / "指引.txt").write_text("故障码: E25\n处理办法: 等待", encoding="utf8")
    preview = _report(*SYNC, "--dry-run")
    [entry] = preview["items"]
    assert entry == {
        "path": "指引.txt",
        "action": "added",
        "other_source_document_id": manual["id"],
    }
    assert _report("verify")["revisions"] == 1
    assert _report(*SYNC)["items"][0]["document_id"] != manual["id"]
    again = _report(*SYNC, "--dry-run")["items"][0]
    assert again["action"] == "unchanged"
    assert again["other_source_document_id"] == manual["id"]
    (workspace / "指引.txt").unlink()
    assert _report(*SYNC, "--retire-missing", "--allow-empty")["counts"]["retired"] == 1
    assert _report("lookup", "E17", "-c", "support")["hits"][0]["document_id"] == manual["id"]
    assert _report("lookup", "E25", "-c", "support")["hits"] == []


def test_preview_import_lookup_and_retire(workspace):
    keep = workspace / "other.txt"
    keep.write_text("故障码: E170", encoding="utf8")
    plan = _report(*SYNC, "--dry-run")
    assert plan["ok"] and plan["dry_run"] and plan["counts"]["added"] == 2
    assert _report(*SYNC)["counts"]["added"] == 2
    assert _report(*SYNC)["counts"]["unchanged"] == 2

    query = ("lookup", "E17", "-c", "support", "--tag", "Model-X", "--tag", "v2")
    [hit] = _report(*query)["hits"]
    assert hit["version"] == 1 and "打开帮助页" in hit["quote"]
    (workspace / "指引.txt").unlink()
    assert _report(*SYNC)["counts"]["missing"] == 1
    assert _report(*SYNC, "--retire-missing", "--dry-run")["counts"]["retired"] == 1
    assert _report(*query)["hits"] == [hit]
    assert _report(*SYNC, "--retire-missing")["counts"]["retired"] == 1
    assert not _report(*query)["hits"]

    keep.unlink()
    guarded = _report(*SYNC, "--retire-missing", status=1)
    assert not guarded["ok"] and guarded["counts"]["retired"] == 0
    applied = _report(*SYNC, "--retire-missing", "--allow-empty")
    assert applied["ok"] and applied["counts"]["retired"] == 1
    assert _report("verify")["revisions"] == 2


def test_backup_restore_verify_and_resume_sync(workspace, monkeypatch):
    sync = ("sync-folder", "./manuals", "--collection", "manuals")
    _report(*sync)
    query = ("lookup", "E17", "-c", "manuals")
    [original] = _report(*query)["hits"]
    snap = "snapshot-01"
    target = "recovered-01"
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    saved = _report("backup", snap)
    assert saved["ok"] and saved["tenants"] == saved["objects"] == saved["revisions"] == 1
    assert _report("restore", snap, target) == saved
    for args in (("backup", snap), ("restore", snap, target)):
        assert isinstance(_result(*args).exception, FileExistsError)

    monkeypatch.setenv("OMNIMIND_HOME", str(workspace.parent / target))
    assert _report("verify")["ok"]
    eid = original["evidence_id"]
    assert _report(*query, "--expect-evidence", eid)["hits"] == [original]
    assert _report("evidence", eid)["is_current"]
    assert _report("evidence", eid, "--related") == []
    assert _report("attachments", eid) == []
    assert _report("versions", original["document_id"])[0]["version"] == 1
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    assert _report(*sync, "--resume", "--dry-run")["counts"]["unchanged"] == 1
    assert _report(*sync, "--resume")["counts"]["unchanged"] == 1
    (workspace / "指引.txt").write_text("故障码: E17\n处理办法: 重试", encoding="utf8")
    assert _report(*sync)["counts"]["updated"] == 1
    updated = _report(*query, "--require-hit")
    assert updated["hits"][0]["version"] == 2
    assert _report(*query, "--expect-evidence", eid, status=2) == updated
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    assert not _report("evidence", eid)["is_current"]
    assert [v["version"] for v in _report("versions", original["document_id"])] == [2, 1]
    monkeypatch.setenv("OMNIMIND_HOME", str(workspace.parent / "live"))
    assert _report(*query)["hits"] == [original]


@pytest.mark.parametrize("option", ["OMNIMIND_ACCESS_FILE", "OMNIMIND_TOKEN", "OMNIMIND_MCP_TOKEN"])
def test_non_owner_environment_cannot_copy_an_entire_library(workspace, monkeypatch, option):
    monkeypatch.setenv(option, "client-only")
    for args in (("backup", "snapshot"), ("restore", "snapshot", "copy")):
        result = _result(*args)
        assert isinstance(result.exception, PermissionError)
        assert not (workspace.parent / args[-1]).exists()


def test_owner_command_reports_a_safe_error_to_the_shell(workspace, monkeypatch, capsys):
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "private-ops-fixture")
    monkeypatch.setattr(sys, "argv", ["omnimind", "backup", "snapshot-01"])
    with pytest.raises(SystemExit) as exit_status:
        cli.main()
    assert exit_status.value.code == 1
    output = capsys.readouterr()
    assert "local owner" in output.err
    assert "private-ops-fixture" not in output.err and not output.out
    assert not (workspace.parent / "snapshot-01").exists()


@pytest.mark.parametrize(
    "args",
    [
        ("sync-folder", "./manuals"),
        (*SYNC, "--watch", "0"),
        (*SYNC, "--watch", "30", "--dry-run"),
        (*SYNC, "--allow-empty"),
    ],
)
def test_invalid_sync_options_do_not_initialize_catalog(workspace, args):
    assert _result(*args).exit_code == 2
    assert not (workspace.parent / "live").exists()


def test_read_and_wrong_collection_rejected_before_initialization(workspace, monkeypatch):
    _grant(workspace, monkeypatch, write=False)
    assert isinstance(_result(*SYNC, "--dry-run").exception, PermissionError)
    _grant(workspace, monkeypatch, write=True)
    assert isinstance(
        _result("sync-folder", "./manuals", "-c", "private").exception, PermissionError
    )
    assert not (workspace.parent / "live").exists()


def test_watch_runs_immediately_then_stops_on_revocation(workspace, monkeypatch):
    access = _grant(workspace, monkeypatch, write=True)
    waits = []

    def revoke(interval):
        assert len(waits) < 2, "polling continued after revocation"
        waits.append(interval)
        if len(waits) == 1:
            (workspace / "new.txt").write_text("E44", encoding="utf8")
        else:
            (workspace / "unauthorized.txt").write_text("E45", encoding="utf8")
            access.write_text('{"tokens":[]}', encoding="utf8")

    monkeypatch.setattr(folder_sync, "time", SimpleNamespace(sleep=revoke))
    result = _result(*SYNC, "--watch", "30")
    assert isinstance(result.exception, PermissionError)
    assert waits == [30, 30]
    first, second = (json.loads(line) for line in result.stdout.splitlines())
    assert first["counts"]["added"] == second["counts"]["added"] == 1
    assert second["counts"]["unchanged"] == 1
    _grant(workspace, monkeypatch, write=True)
    assert _report("verify")["revisions"] == 2


def test_early_grant_change_does_not_switch_watched_tenant(workspace, monkeypatch):
    original = cli._kb

    def change_during_initialization(**kwargs):
        kb = original(**kwargs)
        monkeypatch.setenv("OMNIMIND_TENANT", "other")
        return kb

    monkeypatch.setattr(cli, "_kb", change_during_initialization)
    monkeypatch.setattr(
        folder_sync,
        "time",
        SimpleNamespace(
            sleep=lambda _: pytest.fail("The watcher should reject a changed initial grant")
        ),
    )
    result = _result(*SYNC, "--watch", "30")
    assert isinstance(result.exception, PermissionError)
    assert _report("verify")["revisions"] == 0


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_no_catalog_written_inside_sync_source(workspace, monkeypatch, args):
    home = workspace / "nested"
    monkeypatch.setenv("OMNIMIND_HOME", str(home))
    result = _result(*SYNC, *args)
    assert result.exit_code != 0
    assert not home.exists()


def test_sync_reports_partial_failures_and_nonzero_status(workspace):
    broken = workspace / "broken.pdf"
    broken.write_text("incomplete", encoding="utf8")
    failed = _report(*SYNC, status=1)
    assert not failed["ok"] and failed["counts"]["added"] == failed["counts"]["errors"] == 1
    broken.unlink()
    assert _report(*SYNC)["counts"]["unchanged"] == 1


def test_cli_version_never_loads_library_or_grants(workspace, monkeypatch):
    from omnimind import __version__

    monkeypatch.setenv("OMNIMIND_ENCODER", "deliberately-missing")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(workspace / "missing-grants.json"))
    for args in (["--version"], ["--version", "serve"], ["--version", "status"]):
        result = _result(*args)
        assert result.exit_code == 0, result.exception
        assert result.stdout.strip() == f"OmniMind {__version__}"
    assert not cli.home().exists()


def test_status_and_version_identify_the_same_release(workspace):
    from omnimind import __version__

    assert _report("status")["version"] == __version__
    assert (cli.home() / "catalog.sqlite3").is_file()


def test_resume_does_not_bootstrap_a_missing_library(workspace):
    for args in ((), ("--dry-run",), ("--watch", "1")):
        result = _result(*SYNC, "--resume", *args)
        assert isinstance(result.exception, ValueError)
        assert "Library not found" in str(result.exception)
        assert not (workspace.parent / "live").exists()


def test_resume_requires_same_source_collection_and_tenant(workspace, monkeypatch):
    _report(*SYNC)
    sibling = workspace.parent / "manuals-copy"
    sibling.mkdir()
    (sibling / "manual.txt").write_text("Other data", encoding="utf8")
    for tenant, folder, collection in (
        ("different", "./manuals", "support"),
        ("helpdesk", "./manuals", "other"),
        ("helpdesk", "./manuals-copy", "support"),
    ):
        monkeypatch.setenv("OMNIMIND_TENANT", tenant)
        for args in ((), ("--dry-run",)):
            report = _report("sync-folder", folder, "-c", collection, "--resume", *args, status=1)
            assert not report["ok"] and report["counts"]["added"] == 0
            assert report["items"] == [
                {"path": ".", "action": "errors", "reason": "sync_history_not_found"}
            ]
    assert _report(*SYNC, "--resume")["counts"]["unchanged"] == 1
    assert _report("verify")["revisions"] == 1
