"""Build or run the opt-in LampOS Agent API tests against local services."""

from __future__ import annotations

import argparse
import hashlib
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
SUPPORT = "TestOmniMindSupportAgent"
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


def _protocol_id() -> str:
    """Fingerprint the inputs before contacting the local model, ignoring checkout line endings."""
    normalized = hashlib.sha256()
    for value in ("support.py", "fixture.py", "agent_test.go.in", "../lamp-extension.yaml"):
        data = (HERE / value).read_text(encoding="utf8").encode("utf8")
        normalized.update(value.encode("ascii") + b"\0" + data + b"\0")
    return normalized.hexdigest()


def _report(rows, protocol, model, binary: Path):
    """Keep only a fixed set of counters and verdicts, including failed answers."""
    if __name__ == "__main__":
        sys.path.insert(0, str(HERE))
        import support
    else:
        from . import support

    from omnimind import __version__

    with binary.open("rb") as stream:
        binary_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    count = {
        "calls",
        "valid_lookups",
        "valid_reviews",
        "steps",
        "elapsed_us",
        "prompt_tokens",
        "generated_tokens",
    }
    flags = {"decision", "citations", "workflow", "passed"}
    if len(rows) != len(support.CASES) or protocol != _protocol_id():
        raise ValueError("Incomplete or changed support protocol")
    for name, row in zip(support.CASES, rows, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != count | flags | {"name"}
            or row["name"] != name
            or not all(type(row[k]) is bool for k in flags)
            or not all(type(row[k]) is int and row[k] >= 0 for k in count)
            or not 1 <= row["steps"] <= 5
            or not row["valid_lookups"] + row["valid_reviews"] <= row["calls"] <= 4
            or row["workflow"]
            != bool(
                row["valid_lookups"]
                and (
                    row["valid_reviews"]
                    if support.CASES[name][3]
                    else row["calls"] == row["valid_lookups"]
                )
            )
            or row["passed"] != (row["decision"] and row["citations"] and row["workflow"])
        ):
            raise ValueError("Invalid support measurements")
    need_id = [r for r in rows if support.CASES[r["name"]][2] in ("consistent", "conflict")]
    abstain = [r for r in rows if r not in need_id]
    elapsed = sorted(r["elapsed_us"] for r in rows)
    return {
        "protocol": "omnimind-lampos-support-v1",
        "synthetic": True,
        "protocol_sha256": protocol,
        "omnimind": __version__,
        "gateway_binary_sha256": binary_sha,
        "model_alias_sha256": hashlib.sha256(model.encode("utf8")).hexdigest(),
        "tickets": len(rows),
        "decisions_correct": sum(r["decision"] for r in rows),
        "cases_requiring_citations": len(need_id),
        "exact_citations": sum(r["citations"] for r in need_id),
        "cases_requiring_abstention": len(abstain),
        "correct_abstentions": sum(r["decision"] and r["citations"] for r in abstain),
        "workflows_verified": sum(r["workflow"] for r in rows),
        "fully_correct": sum(r["passed"] for r in rows),
        "both_actors_verified": all(
            r["passed"] for r in rows if r["name"] in {"current", "other_actor"}
        ),
        "p50_ms": elapsed[len(elapsed) // 2] / 1000,
        "max_ms": elapsed[-1] / 1000,
        "results": rows,
    }


def run(args: argparse.Namespace) -> int:
    """Keep unrelated credentials, deployment settings and proxies out of the test."""
    multiple = getattr(args, "suite", "manual") == "support"
    report = getattr(args, "report", None)
    if report and (not multiple or report.exists() or report.is_symlink()):
        raise SystemExit("Choose a new report path with --suite support.")
    test, seconds = (SUPPORT, 780) if multiple else (TEST, 180)
    protocol = _protocol_id() if multiple else None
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
                f"-test.run=^{test}$",
                "-test.v",
                "-test.count=1",
                f"-test.timeout={seconds}s",
            ],
            cwd=folder,
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=seconds + 15,
            check=False,
        )
    # Only relay explicitly marked diagnostics. Raw gateway logs and arbitrary
    # provider output are never printed, including when the test fails.
    lines = result.stdout.decode("utf8", errors="replace").splitlines()
    marker = re.compile(rf"\s*{re.escape(OVERLAY)}:\d+: OMNI_CHECK (.+)")
    row = re.compile(rf"\s*{re.escape(OVERLAY)}:\d+: OMNI_REPORT (.+)")
    records = []
    passed = False
    for line in lines:
        if match := marker.fullmatch(line):
            message = match[1]
            print(message.replace(token, "[redacted]") if token else message)
        if multiple and (match := row.fullmatch(line)):
            records.append(match[1])
        if line.startswith(f"--- PASS: {test} ("):
            passed = True
    if multiple:
        try:
            summary = _report([json.loads(raw) for raw in records], protocol, args.model, binary)
        except ValueError:
            print("Incomplete support results. Verify the gateway build and local model.")
            return 1
        if report:
            report.parent.mkdir(parents=True, exist_ok=True)
            with report.open("x", encoding="utf8") as output:
                json.dump(summary, output, indent=2, allow_nan=False)
                output.write("\n")
        for measurement in summary["results"]:
            print(
                f"{measurement['name']} workflow={measurement['workflow']} "
                f"decision={measurement['decision']} citations={measurement['citations']} "
                f"elapsed_ms={measurement['elapsed_us'] / 1000:.3f}"
            )
        print(f"Support cases fully correct {summary['fully_correct']}/{summary['tickets']}")
        passed &= summary["fully_correct"] == summary["tickets"]
    if result.returncode or not passed:
        print("Agent acceptance failed. Check the prerequisites and diagnostics in the guide.")
        return 1
    print(f"PASS {test}")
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
    execute.add_argument("--suite", choices=("manual", "support"), default="manual")
    execute.add_argument("--report", type=Path, help="New JSON output path for --suite support")
    args = parser.parse_args()
    try:
        return build(args) if args.action == "build" else run(args)
    except subprocess.TimeoutExpired:
        raise SystemExit("Agent acceptance timed out.") from None
    except OSError as err:
        raise SystemExit(f"Could not execute {args.action} ({type(err).__name__}).") from None


if __name__ == "__main__":
    raise SystemExit(main())
