"""Check the full and two-tool extensions through separate local LampOS gateways."""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import tomllib
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--lamp", required=True, type=Path, help="LampOS checkout")
    lamp = parser.parse_args().lamp.resolve()
    target = lamp / "gateway" / "omnimind_agents_test.go"
    if not (lamp / "gateway" / "business_tools.go").is_file() or target.exists():
        parser.error("Expected a LampOS checkout with an unused gateway test path")
    with (ROOT.parents[1] / "pyproject.toml").open("rb") as project:
        if version("lamp-omnimind") != tomllib.load(project)["project"]["version"]:
            parser.error("Install the matching OmniMind package before running this check")
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("OMNI", "LAMP_")) and k.upper() not in {"GOOS", "GOARCH"}
    }
    env.update(
        GOWORK="off",
        GOTOOLCHAIN="local",
        GOFLAGS="",
        GOPROXY="off",
        GONOPROXY="none",
        CGO_ENABLED="0",
        GOMAXPROCS="1",
        GOMEMLIMIT="200MiB",
        OMNI_ACCEPTANCE_BRIDGE=str(ROOT),
        OMNI_ACCEPTANCE_PYTHON=sys.executable,
    )
    with tempfile.TemporaryDirectory(prefix="omnimind-agents-") as tmp:
        overlay = Path(tmp).resolve() / "overlay.json"
        source = ROOT / "smoke" / "agents_test.go.in"
        overlay.write_text(json.dumps({"Replace": {str(target): str(source)}}), encoding="utf8")
        process = subprocess.run(
            [
                "go",
                "test",
                f"-overlay={overlay}",
                "-mod=readonly",
                "-p=1",
                "-vet=off",
                "-buildvcs=false",
                "-count=1",
                "-v",
                "-run",
                "^TestOmniMindAgentCollections$",
                "-timeout=120s",
                "./gateway",
            ],
            cwd=lamp,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            check=False,
        )
        sys.stdout.buffer.write(process.stdout)
        if not process.returncode:
            for name in (
                "TestOmniMindAgentCollections",
                "TestOmniMindAgentCollections/FullExtension",
                "TestOmniMindAgentCollections/AgentAPI",
            ):
                if f"--- PASS: {name} ".encode() not in process.stdout:
                    raise SystemExit(f"Missing successful Agent check: {name}")
        return process.returncode


if __name__ == "__main__":
    raise SystemExit(main())
