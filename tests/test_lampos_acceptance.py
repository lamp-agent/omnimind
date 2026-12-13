"""Exercise the opt-in acceptance runner without a model or a Go toolchain."""

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from integrations.lampos.acceptance import accept


def test_build_uses_ephemeral_overlay_only(tmp_path, monkeypatch):
    lamp = tmp_path / "lamp"
    gateway = lamp / "gateway"
    gateway.mkdir(parents=True)
    (gateway / "business_tools_test.go").touch()
    (lamp / "go.mod").touch()
    binary = tmp_path / "work" / "agent.test.exe"
    args = argparse.Namespace(lamp=lamp, output=binary, windows_amd64=True)
    monkeypatch.setenv(accept.KEY, "synthetic")
    seen = []

    def compile_fixture(cmd, *, env, cwd, **kw):
        assert cmd[:3] == ["go", "test", "-c"] and "-mod=readonly" in cmd
        assert cwd == lamp and env["GOOS"] == "windows" and env["GOARCH"] == "amd64"
        assert env["GOPROXY"] == "off" and accept.KEY not in env
        path = Path(next(a for a in cmd if a.startswith("-overlay=")).split("=", 1)[1])
        source = Path(json.loads(path.read_bytes())["Replace"][str(gateway / accept.OVERLAY)])
        seen.extend([source, path])
        assert source.read_bytes() == (accept.HERE / "agent_test.go.in").read_bytes()
        assert not (gateway / accept.OVERLAY).exists()
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(accept.subprocess, "run", compile_fixture)
    assert accept.build(args) == 0
    assert len(seen) == 2 and all(not p.exists() for p in seen)
    args.output = lamp / "inside.exe"
    with pytest.raises(SystemExit):
        accept.build(args)


@pytest.mark.parametrize(
    "code,result,expected",
    [(0, "TestOmniMindLiveAgent", 0), (1, "TestOmniMindLiveAgent", 1), (0, "Other", 1)],
)
def test_runner_scopes_process_and_rejects_missing_success(
    tmp_path, monkeypatch, capsys, code, result, expected
):
    binary = tmp_path / "gateway.test.exe"
    binary.touch()
    args = argparse.Namespace(binary=binary, port=18080, model="fixture")
    monkeypatch.setenv(accept.KEY, "synthetic-only")
    monkeypatch.setenv("OMNIMIND_HOME", "unrelated")
    monkeypatch.setenv("LAMP_CUSTOM", "unrelated")
    monkeypatch.setenv("HTTPS_PROXY", "unused")

    def execute(cmd, *, env, cwd, **kw):
        assert cmd[0] == str(binary)
        assert "-test.run=^TestOmniMindLiveAgent$" in cmd and "-test.count=1" in cmd
        assert "synthetic-only" not in " ".join(cmd)
        assert env[accept.KEY] == "synthetic-only" and env["OMNI_ACCEPTANCE_PORT"] == "18080"
        assert not {"OMNIMIND_HOME", "LAMP_CUSTOM", "HTTPS_PROXY"}.intersection(env)
        assert Path(env["HOME"]) == Path(cwd) and cwd != tmp_path
        reply = (
            "other output\n"
            "    omnimind_live_agent_test.go:71: OMNI_CHECK result synthetic-only\n"
            f"--- PASS: {result} (0.01s)\n"
        )
        return subprocess.CompletedProcess(cmd, code, stdout=reply.encode())

    monkeypatch.setattr(accept.subprocess, "run", execute)
    assert accept.run(args) == expected
    out = capsys.readouterr().out
    assert "result [redacted]" in out
    assert "other output" not in out and "synthetic-only" not in out
    args.port = 0
    with pytest.raises(SystemExit):
        accept.run(args)
