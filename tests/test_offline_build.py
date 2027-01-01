"""The Windows kit uses the same wheel hashes online and offline."""

import hashlib
import os
import re
import tomllib
from pathlib import Path

import pytest
from packaging.requirements import Requirement
from packaging.utils import canonicalize_name
from packaging.version import Version

from scripts.offline_windows import build


@pytest.mark.parametrize("kind", ["runtime", "build"])
def test_locks_cover_declared_requirements_for_the_release(kind):
    metadata = tomllib.loads((build.ROOT / "pyproject.toml").read_text("utf8"))
    pins = {}
    for line in (build.HERE / f"requirements-{kind}.txt").read_text("ascii").splitlines():
        if line.startswith("#"):
            continue
        match = re.fullmatch(r"([\w.-]+)==(\S+) --hash=sha256:[a-f0-9]{64}", line)
        assert match
        package = canonicalize_name(match[1])
        assert package not in pins
        pins[package] = Version(match[2])
    deps = (
        metadata["project"]["dependencies"]
        if kind == "runtime"
        else metadata["build-system"]["requires"]
    )
    for value in deps:
        dep = Requirement(value)
        assert pins[canonicalize_name(dep.name)] in dep.specifier
    assert "lamp-omnimind" not in pins
    if kind == "runtime":
        assert "hatchling" not in pins
    else:
        assert "packaging" in pins


@pytest.mark.parametrize("offline", [True, False])
def test_build_separates_tools_and_runtime_and_checks_resolution(monkeypatch, tmp_path, offline):
    local = tmp_path / "轮子 文件"
    local.mkdir()
    output = tmp_path / "kit.zip"
    calls = []
    for key in ("PYTHONPATH", "PIP_INDEX_URL", "OMNIMIND_HOME", "SOURCE_DATE_EPOCH"):
        monkeypatch.setenv(key, "unexpected")

    def capture(command, *, cwd, env, check):
        assert cwd == build.ROOT and check and env["PIP_CONFIG_FILE"] == os.devnull
        assert (
            not {"PYTHONPATH", "PIP_INDEX_URL", "OMNIMIND_HOME", "SOURCE_DATE_EPOCH"} & env.keys()
        )
        args = list(map(str, command))
        assert args[1:5] == ["-I", "-B", "-X", "utf8"]
        if "hatchling" in args:
            (Path(args[-1]) / "lamp_omnimind-1.0.0-py3-none-any.whl").touch()
        if "--output" in args:
            output.write_bytes(b"bundle")
        calls.append(args)

    monkeypatch.setattr(build.subprocess, "run", capture)
    assert build.build(output, local if offline else None) == hashlib.sha256(b"bundle").hexdigest()
    venv, tools, runtime, package, check, pack = calls
    assert "venv" in venv and "install" in tools and "download" in runtime
    assert "hatchling" in package and pack[-1] == str(output)
    for install, target in ((tools, "build"), (runtime, "runtime")):
        assert "--only-binary=:all:" in install and "--require-hashes" in install
        assert install[install.index("-r") + 1].endswith(f"requirements-{target}.txt")
        assert ("--no-index" in install) == (str(local.resolve()) in install) == offline
        assert install[0] == pack[0] and str(Path(venv[-1]) / "Scripts") in install[0]
    assert package[-1] == runtime[-1] == pack[pack.index("--wheels") + 1]
    assert {"--no-index", "--ignore-installed", "--dry-run"} <= set(check)
    assert Path(check[-1]).parent == Path(runtime[-1])
    assert not Path(venv[-1]).exists()
    with pytest.raises(ValueError, match="new"):
        build.build(output)
    with pytest.raises(ValueError, match="directory"):
        build.build(tmp_path / "other.zip", tmp_path / "missing")
    assert len(calls) == 6
