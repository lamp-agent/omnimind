"""Build or run one opt-in LampOS Agent API test against local services."""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
TEST = "TestOmniMindLiveAgent"
KEY = "OMNIMIND_ACCEPTANCE_API_KEY"
OVERLAY = "omnimind_live_agent_test.go"


def build(args: argparse.Namespace) -> int:
    """Compile the Go test package without installing or editing LampOS."""
    lamp, output = args.lamp.resolve(), args.output.resolve()
    target = lamp / "gateway" / OVERLAY
    if (
        not (lamp / "gateway" / "business_tools_test.go").is_file()
        or not (lamp / "go.mod").is_file()
    ):
        raise SystemExit("Expected a LampOS checkout containing the remote business Agent fixture.")
    if target.exists() or output.is_relative_to(lamp) or output.is_dir():
        raise SystemExit("Use an unused virtual test name and an output file outside LampOS.")
    if (args.windows_amd64 or os.name == "nt") and output.suffix.lower() != ".exe":
        raise SystemExit("Specify a Windows .exe output path.")
    env = {
        key: value
        for key, value in os.environ.items()
        if not key.upper().startswith(("OMNI", "LAMP_")) and key not in {"GOOS", "GOARCH"}
    }
    env.update(
        GOWORK="off",
        GOFLAGS="",
        GOTOOLCHAIN="local",
        GOPROXY="off",
        GONOPROXY="none",
        GOMAXPROCS="1",
        GOMEMLIMIT="200MiB",
        CGO_ENABLED="0",
    )
    if args.windows_amd64:
        env.update(GOOS="windows", GOARCH="amd64")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="omni-build-") as folder:
        source = Path(folder).resolve() / OVERLAY
        shutil.copyfile(HERE / "agent_test.go.in", source)
        overlay = source.with_name("overlay.json")
        overlay.write_text(json.dumps({"Replace": {str(target): str(source)}}), encoding="utf8")
        result = subprocess.run(
            [
                "go",
                "test",
                "-c",
                "-p=1",
                "-vet=off",
                "-mod=readonly",
                "-buildvcs=false",
                f"-overlay={overlay}",
                "-o",
                str(output),
                "./gateway",
            ],
            cwd=lamp,
            env=env,
            check=False,
        )
        return result.returncode


def run(args: argparse.Namespace) -> int:
    """Keep unrelated credentials, deployment settings and proxies out of the test."""
    binary = args.binary.resolve()
    if not binary.is_file() or os.name == "nt" and binary.suffix.lower() != ".exe":
        raise SystemExit("Expected the gateway test executable built by this script.")
    if not 1 <= args.port <= 65535 or not args.model.strip() or len(args.model.encode()) > 256:
        raise SystemExit("Specify a local TCP port and a model name of 1 to 256 bytes.")
    keep = {
        "SYSTEMROOT",
        "WINDIR",
        "SYSTEMDRIVE",
        "COMSPEC",
        "PATH",
        "PROCESSOR_ARCHITECTURE",
        "HOMEDRIVE",
        "HOMEPATH",
        "USERPROFILE",
        "APPDATA",
        "LOCALAPPDATA",
        "PROGRAMDATA",
        "LANG",
        "LC_ALL",
        "LC_CTYPE",
        "LD_LIBRARY_PATH",
    }
    env = {key: value for key, value in os.environ.items() if key.upper() in keep}
    token = os.environ.get(KEY, "")
    if token:
        env[KEY] = token
    with tempfile.TemporaryDirectory(prefix="omni-agent-") as folder:
        env.update(
            TMP=folder,
            TEMP=folder,
            TMPDIR=folder,
            HOME=folder,
            GOMAXPROCS="1",
            GOMEMLIMIT="128MiB",
            OPENBLAS_NUM_THREADS="1",
            OMP_NUM_THREADS="1",
            MKL_NUM_THREADS="1",
            OMNI_ACCEPTANCE_BRIDGE=str(HERE.parent),
            OMNI_ACCEPTANCE_PYTHON=os.path.abspath(sys.executable),
            OMNI_ACCEPTANCE_MODEL=args.model,
            OMNI_ACCEPTANCE_PORT=str(args.port),
        )
        result = subprocess.run(
            [
                str(binary),
                f"-test.run=^{TEST}$",
                "-test.v",
                "-test.count=1",
                "-test.timeout=180s",
            ],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=195,
            check=False,
        )
    # Only relay explicitly marked diagnostics. Raw gateway logs and arbitrary
    # provider output are never printed, including when the test fails.
    lines = result.stdout.decode("utf8", errors="replace").splitlines()
    marker = re.compile(rf"\s*{re.escape(OVERLAY)}:\d+: OMNI_CHECK (.+)")
    passed = False
    for line in lines:
        if match := marker.fullmatch(line):
            message = match[1]
            print(message.replace(token, "[redacted]") if token else message)
        if line.startswith(f"--- PASS: {TEST} ("):
            passed = True
    if result.returncode or not passed:
        print("Agent acceptance failed. Check the prerequisites and diagnostics in the guide.")
        return 1
    print(f"PASS {TEST}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    compile_test = actions.add_parser("build", help="Build the isolated Go test offline")
    compile_test.add_argument("--lamp", required=True, type=Path, help="LampOS checkout")
    compile_test.add_argument("--output", required=True, type=Path, help="Test executable path")
    compile_test.add_argument("--windows-amd64", action="store_true", help="Target 64-bit Windows")
    execute = actions.add_parser("run", help="Run only the model-driven Agent test")
    execute.add_argument("--binary", type=Path, required=True, help="Locally built test executable")
    execute.add_argument("--model", required=True, help="Model alias on your local server")
    execute.add_argument("--port", type=int, required=True, help="HTTP model port on 127.0.0.1")
    args = parser.parse_args()
    try:
        return build(args) if args.action == "build" else run(args)
    except subprocess.TimeoutExpired:
        raise SystemExit("Agent acceptance timed out.") from None
    except OSError as err:
        raise SystemExit(f"Could not execute {args.action} ({type(err).__name__}).") from None


if __name__ == "__main__":
    raise SystemExit(main())
