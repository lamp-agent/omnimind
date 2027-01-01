"""Fact-reader opt-in and offline preflight for the Windows launcher."""

import os
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"
ENDPOINT = "http://127.0.0.1:9123/v1/chat/completions"
KEY = "synthetic-test-key-please-do-not-print"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", ENDPOINT)
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "fixture-alias")
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", KEY)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "quote")
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    monkeypatch.setenv("OMNIMIND_SPAN_PATH", "unused")
    monkeypatch.setenv("OMNIMIND_TENANT", "fixture")


def check(home, *, fact=True, port=8765, span="-"):
    # Exercise the same child on non-Windows CI, including the old positional invocation.
    body = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        "local",
        "-",
        "cpu",
        "-",
        "0",
        str(port),
        "check",
        "-",
        "-",
        "no",
        span,
        "no",
        "jpeg",
    ]
    if fact:
        args.append("--fact-reader")
    with (
        patch.dict(os.environ),
        patch.object(sys, "path", sys.path.copy()),
        patch.object(sys, "argv", args),
        patch("socket.socket.connect") as connect,
        patch("socket.socket.connect_ex") as connect_ex,
        patch("omnimind.http_runtime.run_server") as serve,
    ):
        with pytest.raises(SystemExit) as status:
            exec(compile(body, str(SCRIPT), "exec"), {"__name__": "__main__"})
        settings = {k: v for k, v in os.environ.items() if k.startswith("OMNIMIND_")}
    connect.assert_not_called()
    connect_ex.assert_not_called()
    serve.assert_not_called()
    assert not home.exists()
    assert KEY not in str(status.value.code)
    return status.value.code, settings


@pytest.mark.parametrize(("port", "with_key"), [(1, False), (65535, True)])
def test_explicit_fact_reader_preserves_only_selected_settings(
    tmp_path, monkeypatch, capsys, port, with_key
):
    endpoint = ENDPOINT.replace("9123", str(port))
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", endpoint)
    expected = {
        "OMNIMIND_ANSWER_READER": "fact",
        "OMNIMIND_ANSWER_URL": endpoint,
        "OMNIMIND_ANSWER_MODEL": "fixture-alias",
    }
    if with_key:
        expected["OMNIMIND_ANSWER_API_KEY"] = KEY
    else:
        monkeypatch.delenv("OMNIMIND_ANSWER_API_KEY")
    code, child = check(tmp_path / "not created")
    assert code == 0
    assert {k: v for k, v in child.items() if k.startswith("OMNIMIND_ANSWER_")} == expected
    assert "OMNIMIND_SPAN_PATH" not in child and child["OMNIMIND_TENANT"] == "fixture"
    assert os.environ["OMNIMIND_ANSWER_READER"] == "quote"
    out, err = capsys.readouterr()
    assert "Answer reader: fact" in out and "connectivity not checked" in out
    assert KEY not in out + err


def test_ordinary_launch_discards_inherited_reader(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "https://example.invalid/v1/chat/completions")
    code, child = check(tmp_path / "not created", fact=False)
    assert code == 0 and not any(k.startswith("OMNIMIND_ANSWER_") for k in child)
    out, err = capsys.readouterr()
    assert "Answer reader:" not in out and KEY not in out + err


@pytest.mark.parametrize(
    "value",
    [
        None,
        ENDPOINT.replace("http:", "https:"),
        ENDPOINT.replace("127.0.0.1", "localhost"),
        ENDPOINT.replace("127.0.0.1", "[::1]"),
        ENDPOINT.replace("127.0.0.1", "example.invalid"),
        ENDPOINT.replace("127.0.0.1", "user@127.0.0.1"),
        ENDPOINT.replace(":9123", ""),
        ENDPOINT.replace("9123", "0"),
        ENDPOINT.replace("9123", "65536"),
        ENDPOINT.replace("9123", "09123"),
        ENDPOINT.replace("chat/completions", "responses"),
        ENDPOINT + "/",
        ENDPOINT + "?key=" + KEY,
        ENDPOINT + "#fragment",
        ENDPOINT + "\n",
        " " + ENDPOINT,
    ],
)
def test_fact_rejects_missing_or_noncanonical_url(tmp_path, monkeypatch, value):
    if value is None:
        monkeypatch.delenv("OMNIMIND_ANSWER_URL")
    else:
        monkeypatch.setenv("OMNIMIND_ANSWER_URL", value)
    code, _ = check(tmp_path / "not created")
    assert "OMNIMIND_ANSWER_URL" in code


def test_fact_requires_separate_port_reader_and_explicit_model(tmp_path, monkeypatch):
    home = tmp_path / "not created"
    assert "-Port" in check(home, port=9123)[0]
    assert "-SpanPath" in check(home, span="fixture")[0]
    monkeypatch.delenv("OMNIMIND_ANSWER_MODEL")
    assert "OMNIMIND_ANSWER_MODEL" in check(home)[0]
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", " \t ")
    assert "OMNIMIND_ANSWER_MODEL" in check(home)[0]


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher")
def test_powershell_fact_switch_and_page_preflight(tmp_path):
    home = tmp_path / "empty library"
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(SCRIPT),
        "-Environment",
        sys.prefix,
        "-DataDirectory",
        str(home),
        "-FactReader",
        "-CheckOnly",
    ]

    def run(*args):
        result = subprocess.run([*command, *args], capture_output=True, timeout=60)
        assert KEY.encode() not in result.stdout + result.stderr
        assert not home.exists()
        return result

    valid = run("-IndexPages")
    assert valid.returncode == 0, valid.stderr
    assert b"Answer reader: fact" in valid.stdout and b"connectivity not checked" in valid.stdout
    assert b"PDF scope:" in valid.stdout
    conflict = run("-SpanPath", str(tmp_path))
    assert conflict.returncode != 0 and b"-SpanPath" in conflict.stderr
    same_port = run("-Port", "9123")
    assert same_port.returncode != 0 and b"-Port" in same_port.stderr
