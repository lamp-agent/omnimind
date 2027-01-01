"""Check the launcher's vector budgets and per-grant limits without starting a server."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from omnimind.server import create_app

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"
RAM = "OMNIMIND_CACHE_MB"
DISK = "OMNIMIND_VECTOR_SPILL_MB"
RATE = "OMNIMIND_REQUESTS_PER_MINUTE"
INFLIGHT = "OMNIMIND_MAX_INFLIGHT"
AUDIT = "OMNIMIND_AUDIT"
UPLOAD = "OMNIMIND_MAX_UPLOAD_MB"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for k in list(os.environ):
        if k.startswith("OMNIMIND_"):
            monkeypatch.delenv(k)
    for key in (RAM, DISK, RATE, INFLIGHT, AUDIT):
        monkeypatch.setenv(key, "inherited")


def _launch(home, action, options):
    source = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        "local",
        "-",
        "cpu",
        "-",
        "0",
        "8765",
        action,
        "-",
        "-",
        "no",
        "-",
        "no",
        "jpeg",
        *options,
    ]
    with (
        patch.dict(os.environ),
        patch.object(sys, "path", sys.path.copy()),
        patch.object(sys, "argv", args),
        patch("socket.socket.bind") as bind,
        patch("omnimind.http_runtime.run_server") as serve,
        patch("omnimind.server.create_app", wraps=create_app) as create,
    ):
        try:
            exec(compile(source, str(SCRIPT), "exec"), {"__name__": "__main__"})
        except SystemExit as status:
            bind.assert_not_called()
            serve.assert_not_called()
            create.assert_not_called()
            if status.code != 0:
                raise
            assert action == "check"
        else:
            assert action == "serve"
            serve.assert_called_once()
            kb = create.call_args.args[0]
            try:
                assert kb._retriever._budget == int(os.environ[RAM]) * 1024**2
                assert kb._retriever._cache.disk_limit == int(os.environ[DISK]) * 1024**2
                assert kb._retriever._cache._root == home
                assert kb._retriever.candidate_cache.capacity == int(
                    os.environ["OMNIMIND_CANDIDATE_CACHE_ENTRIES"]
                )
                app = serve.call_args.args[0]
                boundary = next(m.kwargs for m in app.user_middleware if "usage" in m.kwargs)
                usage = boundary["usage"]
                assert usage.limit == int(os.environ[RATE])
                assert usage.concurrency == int(os.environ[INFLIGHT])
                assert usage.audit == (os.environ[AUDIT] == "1")
                assert boundary["max_bytes"] == int(os.getenv(UPLOAD, "512")) * 1024**2
            finally:
                kb.close()
        return {k: v for k, v in os.environ.items() if k.startswith("OMNIMIND_")}


@pytest.mark.parametrize(
    ("options", "expected"),
    [
        ((), ("64", "0", "0")),
        (("--vector-cache-mb=0", "--vector-spill-mb=256"), ("0", "256", "0")),
        (("--vector-cache-mb=065", "--query-cache-mb=8"), ("65", "0", "8")),
        (("--vector-spill-mb=0",), ("64", "0", "0")),
        (("--vector-cache-mb=65536", "--vector-spill-mb=65536"), ("65536", "65536", "0")),
    ],
)
def test_check_and_serve_share_budgets(options, expected, tmp_path, capsys):
    home = tmp_path / "data"
    for action in ("check", "serve"):
        settings = _launch(home, action, options)
        assert (settings[RAM], settings[DISK], settings["OMNIMIND_QUERY_CACHE_MB"]) == expected
        assert home.exists() == (action == "serve")
        assert not list(home.glob("vectors-*"))
        ram, disk, _ = expected
        message = f"Indexed vectors: RAM {ram} MiB | Temporary disk {disk} MiB"
        assert message in capsys.readouterr().out
        assert os.environ[RAM] == os.environ[DISK] == "inherited"


@pytest.mark.parametrize(
    ("options", "inherited", "expected"),
    [
        ((), None, ("0", "0", "0", "512")),
        (("--requests-per-minute=0", "--max-inflight=0"), "22", ("0", "0", "0", "22")),
        (
            ("--requests-per-minute=00120", "--max-inflight=4", "--max-upload-mb=64", "--audit"),
            "22",
            ("120", "4", "1", "64"),
        ),
        (
            ("--requests-per-minute=60000", "--max-inflight=4096"),
            None,
            ("60000", "4096", "0", "512"),
        ),
    ],
)
def test_grant_limits_are_explicit_and_upload_limit_is_preserved(
    tmp_path, monkeypatch, capsys, options, inherited, expected
):
    home = tmp_path / "library"
    if inherited:
        monkeypatch.setenv(UPLOAD, inherited)
    monkeypatch.setenv("OMNIMIND_LAMP_CONFIG", "unrelated")
    monkeypatch.setenv("OMNIMIND_TOKEN", "synthetic-never-display")
    for action in ("check", "serve"):
        settings = _launch(home, action, options)
        assert (
            settings[RATE],
            settings[INFLIGHT],
            settings[AUDIT],
            settings.get(UPLOAD, "512"),
        ) == expected
        assert not {"OMNIMIND_LAMP_CONFIG", "OMNIMIND_TOKEN"}.intersection(settings)
        assert all(os.environ[key] == "inherited" for key in (RATE, INFLIGHT, AUDIT))
        assert os.getenv(UPLOAD) == inherited
        assert home.exists() == (action == "serve")
        output = capsys.readouterr()
        assert "synthetic-never-display" not in output.out + output.err
        rate, inflight, audit, upload = expected
        assert (
            f"requests/min {int(rate) or 'off'} | In flight {int(inflight) or 'off'}" in output.out
        )
        assert (
            f"Upload limit: {upload} MiB/file | Audit: {'on' if int(audit) else 'off'}"
            in output.out
        )


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("--requests-per-minute=60001",), "-RequestsPerMinute"),
        (("--max-inflight=4097",), "-MaxInflight"),
        (("--requests-per-minute=0.5",), "-RequestsPerMinute"),
        (("--max-inflight=-1",), "-MaxInflight"),
        (("--max-upload-mb=0",), "-MaxUploadMB"),
        (("--max-upload-mb=0.1",), "-MaxUploadMB"),
        (("--audit=1",), "Unexpected"),
        (("--audit", "--audit"), "Duplicate"),
        (("--max-inflight=8", "--max-inflight=1"), "Duplicate"),
        ((), "OMNIMIND_MAX_UPLOAD_MB"),
    ],
)
def test_invalid_limits_fail_before_check_or_serve(tmp_path, monkeypatch, options, message):
    home = tmp_path / "untouched"
    monkeypatch.setenv(UPLOAD, "private-invalid-setting")
    for action in ("check", "serve"):
        with pytest.raises(SystemExit, match=message) as exc:
            _launch(home, action, options)
        assert "private-invalid-setting" not in str(exc.value)
        assert not home.exists()


@pytest.mark.parametrize("option", ["--vector-cache-mb", "--vector-spill-mb"])
@pytest.mark.parametrize("bad", ["65537", "-1", "1.5", "", "1e2"])
def test_reject_invalid_budgets_before_opening_catalog(option, bad, tmp_path):
    home = tmp_path / "untouched"
    with pytest.raises(SystemExit, match="integer from 0 to 65536"):
        _launch(home, "serve", [f"{option}={bad}"])
    assert not home.exists()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher")
def test_powershell_forwards_both_memory_and_disk_budgets(tmp_path):
    home = tmp_path / "unused"
    base = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(SCRIPT),
        "-Environment",
        sys.prefix,
        "-DataDirectory",
        str(home),
        "-CheckOnly",
    ]
    run = subprocess.run(
        [
            *base,
            "-VectorCacheMB",
            "128",
            "-VectorSpillMB",
            "192",
            "-RequestsPerMinute",
            "120",
            "-MaxInflight",
            "4",
            "-Audit",
            "-MaxUploadMB",
            "64",
        ],
        capture_output=True,
        timeout=60,
    )
    assert run.returncode == 0, run.stderr
    assert b"Indexed vectors: RAM 128 MiB | Temporary disk 192 MiB" in run.stdout
    assert b"Per grant: requests/min 120 | In flight 4" in run.stdout
    assert b"Upload limit: 64 MiB/file | Audit: on" in run.stdout
    for option in (
        "-VectorCacheMB",
        "-VectorSpillMB",
        "-RequestsPerMinute",
        "-MaxInflight",
        "-MaxUploadMB",
    ):
        invalid = subprocess.run([*base, option, "1.5"], capture_output=True, timeout=60)
        assert invalid.returncode != 0
    assert not home.exists()


@pytest.mark.parametrize("action", ["check", "serve"])
def test_candidate_cache_is_opt_in_and_capped(tmp_path, monkeypatch, action, capsys):
    name = "OMNIMIND_CANDIDATE_CACHE_ENTRIES"
    monkeypatch.setenv(name, "63")
    home = tmp_path / "library"
    assert _launch(home, action, ())[name] == "0"
    settings = _launch(home, action, ("--candidate-cache-entries=128", "--query-cache-ttl=60"))
    assert settings[name] == "128"
    assert "Candidate cache: 128 entries | TTL 60 s" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="CandidateCacheEntries"):
        _launch(home, action, ("--candidate-cache-entries=1025",))
