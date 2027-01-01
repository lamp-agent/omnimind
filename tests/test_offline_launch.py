"""Check the unpacked Windows edition without an installer or network access."""

import hashlib
import json
import sys
from pathlib import Path

import pytest

from scripts.offline_windows import run


@pytest.fixture
def unpacked(tmp_path):
    root = tmp_path / "个人 资料"
    folder = root / "wheels"
    folder.mkdir(parents=True)
    path = folder / "lamp_omnimind-1.2.3-py3-none-any.whl"
    path.write_bytes(b"example")
    spec = {
        "version": "1.2.3",
        "python": "3.12",
        "wheels": [{"filename": path.name, "sha256": hashlib.sha256(b"example").hexdigest()}],
    }
    (root / run.MANIFEST).write_text(json.dumps(spec), encoding="utf8")
    return root, path


@pytest.mark.parametrize("issue", ["altered", "wrong_version", "missing", "name", "platform"])
def test_bad_media_stops_before_venv_or_installer(unpacked, issue, monkeypatch):
    root, wheel = unpacked
    path = root / run.MANIFEST
    data = json.loads(path.read_bytes())
    if issue == "altered":
        wheel.write_bytes(b"replacement")
    elif issue == "missing":
        wheel.unlink()
    elif issue == "name":
        data["wheels"][0]["filename"] = "../" + wheel.name
    elif issue == "wrong_version":
        data["version"] = "1.2.4"
    else:
        data["python"] = "3.13"
    path.write_text(json.dumps(data), encoding="utf8")
    monkeypatch.setattr(run.subprocess, "run", lambda *a, **k: pytest.fail("created a runtime"))
    with pytest.raises((FileNotFoundError, ValueError)):
        run._prepare(root, {})
    assert not (root / "runtime").exists()


def test_do_not_replace_an_unrelated_installation(unpacked):
    root, _ = unpacked
    runtime = root / "runtime"
    runtime.mkdir()
    keep = runtime / "notes.txt"
    keep.write_bytes(b"keep")
    with pytest.raises(ValueError, match="fresh folder"):
        run._prepare(root, {})
    assert list(runtime.iterdir()) == [keep]
    assert keep.read_bytes() == b"keep"


def test_installer_uses_only_local_wheels_and_checks_before_reuse(unpacked, monkeypatch):
    root, wheel = unpacked
    runs = []
    exe = root / "runtime" / "Scripts" / "python.exe"

    def observe(cmd, *, env, cwd, check, stdout):
        assert stdout == sys.stderr
        assert env["PIP_NO_INDEX"] == "1" and check and cwd == root
        runs.append(cmd)
        if "venv" in cmd:
            exe.parent.mkdir()
            exe.touch()

    monkeypatch.setattr(run.subprocess, "run", observe)
    monkeypatch.setattr(run.subprocess, "check_output", lambda *a, **k: "OmniMind 1.2.3\n")
    for _ in range(2):
        assert run._prepare(root, run._environment())[0] == exe
    create, install, check = runs
    assert create[0] == sys.executable and "venv" in create
    assert install[0] == exe
    assert {"--no-index", "--no-deps", "--only-binary=:all:"} <= set(install)
    assert install[-1] == str(wheel.relative_to(root))
    assert check[-1] == "check"
    wheel.write_bytes(b"later change")
    with pytest.raises(ValueError, match="checksum"):
        run._prepare(root, run._environment())
    assert len(runs) == 3


@pytest.mark.parametrize("mode", ["tour", "personal", "create"])
@pytest.mark.parametrize("no_browser", [False, True])
def test_occupied_port_preserves_launch_mode(mode, no_browser):
    with run.socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        with pytest.raises(ValueError) as caught:
            run._check_port(mode, port, no_browser=no_browser)
        message = str(caught.value)
        assert f"127.0.0.1:{port}" in message
        retry = message.splitlines()[-1]
        other = 8878 if port == 8877 else 8877
        expected = rf".\OmniMind.cmd --{mode} --port {other}"
        assert retry == expected + (" --no-browser" if no_browser else "")
    run._check_port(mode, 0)


def test_personal_library_uses_its_own_path_and_rechecks_existing_folders(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "unrelated"))
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", "grants.json")
    monkeypatch.setenv("OMNIMIND_MCP_URL", "https://invalid.example")
    monkeypatch.setenv("PIP_EXTRA_INDEX_URL", "https://invalid.example")
    env = run._environment()
    assert env["OMNIMIND_ENCODER"] == "local"
    for key in ("OMNIMIND_HOME", "OMNIMIND_ACCESS_FILE", "OMNIMIND_MCP_URL", "PIP_EXTRA_INDEX_URL"):
        assert key not in env
    with pytest.raises(ValueError, match="README"):
        run._personal(env)
    assert run._personal(env, create=True) == ["serve"]
    folder = Path(env["OMNIMIND_HOME"])
    assert folder == tmp_path / "OmniMind" / "Offline" / "Library"
    assert not folder.exists()
    folder.mkdir(parents=True)
    assert run._personal(env) == ["serve", "--require-existing"]
    with pytest.raises(ValueError, match="existing library"):
        run._personal(env, create=True)
    assert not list(folder.iterdir())
    with pytest.raises(ValueError, match="application data"):
        run._personal({})


@pytest.mark.parametrize(
    "choice, mode", [("0", None), ("1", "tour"), ("2", "personal"), ("4", "create")]
)
def test_interactive_check_returns_to_menu(monkeypatch, capsys, choice, mode):
    selections = iter(["3", choice])
    monkeypatch.setattr("builtins.input", lambda prompt: next(selections))
    installs = []
    calls = []
    monkeypatch.setattr(run, "_prepare", lambda *a: installs.append(1) or ["launcher"])
    monkeypatch.setattr(run.subprocess, "call", lambda cmd, **kw: calls.append(cmd) or 0)
    assert run._select(None, {}) == (mode, ["launcher"] if mode else 0)
    assert installs == [1]
    assert calls == [["launcher", "tour", "--check"]]
    assert "自检通过" in capsys.readouterr().out


@pytest.mark.parametrize("returncode", [0, 1])
def test_check_flag_preserves_status_without_menu(monkeypatch, capsys, returncode):
    monkeypatch.setattr(run, "_menu", lambda: pytest.fail("unexpected prompt"))
    monkeypatch.setattr(run, "_prepare", lambda *a: ["launcher"])
    monkeypatch.setattr(run.subprocess, "call", lambda *a, **kw: returncode)
    assert run._select("check", {}) == (None, returncode)
    assert not capsys.readouterr().out
