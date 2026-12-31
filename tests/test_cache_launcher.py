"""The launcher controls both indexed vector budgets independently of the shell."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"
RAM = "OMNIMIND_CACHE_MB"
DISK = "OMNIMIND_VECTOR_SPILL_MB"


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for k in list(os.environ):
        if k.startswith("OMNIMIND_"):
            monkeypatch.delenv(k)
    monkeypatch.setenv(RAM, "inherited")
    monkeypatch.setenv(DISK, "inherited")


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
        patch("uvicorn.run") as serve,
        patch("omnimind.server.create_app") as create,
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
            finally:
                kb.close()
        return os.environ[RAM], os.environ[DISK], os.environ["OMNIMIND_QUERY_CACHE_MB"]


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
        assert _launch(home, action, options) == expected
        assert home.exists() == (action == "serve")
        ram, disk, _ = expected
        message = f"Indexed vectors: RAM {ram} MiB | Temporary disk {disk} MiB"
        assert message in capsys.readouterr().out
        assert os.environ[RAM] == os.environ[DISK] == "inherited"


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
        [*base, "-VectorCacheMB", "128", "-VectorSpillMB", "192"], capture_output=True, timeout=60
    )
    assert run.returncode == 0, run.stderr
    assert b"Indexed vectors: RAM 128 MiB | Temporary disk 192 MiB" in run.stdout
    for option in ("-VectorCacheMB", "-VectorSpillMB"):
        invalid = subprocess.run([*base, option, "1.5"], capture_output=True, timeout=60)
        assert invalid.returncode != 0
    assert not home.exists()
