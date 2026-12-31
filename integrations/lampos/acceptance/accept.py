"""Build or run the opt-in LampOS Agent API tests against local services."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONTRACT = "TestOmniMindAcceptanceContract"
STAMP = "__OMNIMIND_PROTOCOL_SHA256__"
TEST = "TestOmniMindLiveAgent"
SUPPORT = "TestOmniMindSupportAgent"
TICKET = "TestOmniMindTicketAgent"
TRANSFER = "TestOmniMindTransferAgent"
POLICY = "TestOmniMindPolicyAgent"
SUITES = {
    "manual": TEST,
    "support": SUPPORT,
    "ticket": TICKET,
    "transfer": TRANSFER,
    "policy": POLICY,
}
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
        template = (HERE / "agent_test.go.in").read_text(encoding="utf8")
        if template.count(STAMP) != 1:
            raise SystemExit("Expected one protocol stamp in the Go test template.")
        source.write_text(
            template.replace(STAMP, _protocol_id(template)), encoding="utf8", newline="\n"
        )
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


def _protocol_id(template: str | None = None) -> str:
    """Fingerprint the inputs before contacting the local model, ignoring checkout line endings."""
    normalized = hashlib.sha256()
    for value in (
        "accept.py",
        "support.py",
        "transfer.py",
        "policy_cases.py",
        "fixture.py",
        "agent_test.go.in",
        "../lamp-extension.yaml",
        "../../../examples/policies/travel.txt",
    ):
        text = (
            template
            if value == "agent_test.go.in" and template is not None
            else (HERE / value).read_text(encoding="utf8")
        )
        data = text.encode("utf8")
        normalized.update(value.encode("ascii") + b"\0" + data + b"\0")
    return normalized.hexdigest()


# Do not relay general Go test output, even lines carrying a diagnostic prefix.
_SOURCE = rf"\s*{re.escape(OVERLAY)}:\d+: "
_STAMP = re.compile(_SOURCE + r"OMNI_PROTOCOL (.+)")
_CHECK = re.compile(_SOURCE + r"OMNI_CHECK (.+)")
_ROW = re.compile(_SOURCE + r"OMNI_REPORT (.+)")
_STAGE = re.compile(_SOURCE + r"OMNI_STAGE ([1-5]) ([a-z_]+) ([0-5]) ([0-9]{1,9})")
_PHASES = {"submit", "prepare", "model", "gateway", "verify"}
_FAILURES = {
    "model_timeout",
    "model_http_error",
    "model_error",
    "unavailable_tool",
    "scope_marker",
    "input_rejected",
    "invalid_transcript",
}
_TOOL = r"omnimind_(?:lookup|review|search|evidence|ticket|policy)"
_COUNTERS = re.compile(
    r"model step=(?:[1-9]|1[0-9]|2[0-5]) prompt_tokens=[0-9]{1,19} generated_tokens=[0-9]{1,19} "
    rf"selected=\[(?:{_TOOL}(?: {_TOOL}){{0,3}})?\]"
    r"|Agent API valid manual results=[0-4]/[0-4] search=[0-4] verified_reads=[0-4] "
    r"final_sku=(?:true|false) exact_citation=(?:true|false)"
)


@dataclass
class _Run:
    passed: bool = False
    scoring_failure: bool = False
    failure: str | None = None
    progress: tuple[int, str, int, int] | None = None
    records: list[str] = field(default_factory=list)


def _read_run(data: bytes, test: str, code: int | None, token: str) -> _Run:
    """Allow only the overlay's known counters, stages and validated verdict rows."""
    run = _Run()
    passed = failed = wrong = False
    for line in data.decode("utf8", errors="replace").splitlines():
        if match := _CHECK.fullmatch(line):
            message = match[1]
            if _COUNTERS.fullmatch(message):
                print(message.replace(token, "[redacted]") if token else message)
            elif message == "support decision, citation, or workflow differed":
                wrong = True
            elif message == "protocol mismatch":
                run.failure = "protocol_mismatch"
            elif message == "suite timeout":
                run.failure = "suite_timeout"
            elif message == "the temporary knowledge service exited unsuccessfully":
                run.failure = run.failure or "fixture_failed"
        elif match := _STAGE.fullmatch(line):
            if match[2] in _PHASES | _FAILURES:
                run.progress = int(match[1]), match[2], int(match[3]), int(match[4])
        elif match := _ROW.fullmatch(line):
            run.records.append(match[1])
        elif line.startswith(f"--- PASS: {test} ("):
            passed = True
        elif line.startswith(f"--- FAIL: {test} ("):
            failed = True
        elif line.startswith("panic: test timed out after "):
            run.failure = "suite_timeout"
    if code is None:
        run.failure = "runner_timeout"
    if run.progress and run.progress[1] in _FAILURES and run.progress[0] > len(run.records):
        run.failure = run.failure or run.progress[1]
    run.passed = code == 0 and passed and not failed and not run.failure
    run.scoring_failure = code == 1 and failed and not passed and wrong and not run.failure
    return run


def _workflow(row, needs_review, direct_counter):
    calls = row["calls"]
    if calls > 4:
        return False
    if direct_counter:
        valid = row[direct_counter]
        return valid <= calls and row["workflow"] == (valid == calls == 1)
    lookups, reviews = row["valid_lookups"], row["valid_reviews"]
    return lookups + reviews <= calls and row["workflow"] == bool(
        lookups and (reviews if needs_review else calls == lookups)
    )


def _validated_rows(records, cases, direct=False, *, policy=False):
    """Accept only a contiguous prefix of the fixed suite, with no extra fields."""
    direct = direct or policy
    rows = [json.loads(raw) for raw in records]
    if len(rows) > len(cases):
        raise ValueError("Too many support results")
    count = {
        "calls",
        "steps",
        "elapsed_us",
        "prompt_tokens",
        "generated_tokens",
    }
    direct_counter = "valid_policies" if policy else "valid_tickets" if direct else None
    count.update({direct_counter} if direct_counter else {"valid_lookups", "valid_reviews"})
    flags = {"decision", "citations", "workflow", "passed"}
    if direct:
        flags.add("card")
    for name, row in zip(list(cases)[: len(rows)], rows, strict=True):
        if (
            not isinstance(row, dict)
            or set(row) != count | flags | {"name"}
            or row["name"] != name
            or not all(type(row[k]) is bool for k in flags)
            or not all(type(row[k]) is int and 0 <= row[k] < 2**63 for k in count)
            or not 1 <= row["steps"] <= 5
            or not _workflow(row, cases[name][3], direct_counter)
            or direct
            and row["card"]
            and not row["workflow"]
            or row["passed"] != (row["decision"] and row["citations"] and row["workflow"])
        ):
            raise ValueError("Invalid support measurements")
    return rows


def _report(
    run: _Run,
    protocol: str,
    model: str,
    binary: Path,
    *,
    direct=False,
    transfer=False,
    policy=False,
):
    """Never issue suite metrics for an interrupted or unverified run."""
    if __name__ == "__main__":
        sys.path.insert(0, str(HERE))
        import policy_cases
        import support
        import transfer as other
    else:
        from . import policy_cases, support
        from . import transfer as other

    from omnimind import __version__

    with binary.open("rb") as stream:
        binary_sha = hashlib.file_digest(stream, "sha256").hexdigest()
    direct = direct or transfer or policy
    if policy:
        cases, suite_id = policy_cases.CASES, "omnimind-lampos-policy-v1"
    elif transfer:
        cases, suite_id = other.CASES, "omnimind-lampos-transfer-v2"
    else:
        cases = support.CASES
        suite_id = "omnimind-lampos-ticket-v3" if direct else "omnimind-lampos-support-v1"
    names = list(cases)
    failure = run.failure
    try:
        rows = _validated_rows(run.records, cases, direct, policy=policy)
    except (ValueError, RecursionError):
        rows, failure = [], "invalid_results"
    if protocol != _protocol_id():
        rows, failure = [], "protocol_changed"
    correct = sum(r["passed"] for r in rows)
    if len(rows) != len(names):
        failure = failure or "incomplete_results"
    elif not run.passed and not (run.scoring_failure and correct < len(names)):
        failure = failure or "gateway_failed"
    metadata = {
        "protocol": suite_id,
        "synthetic": True,
        "protocol_sha256": protocol,
        "omnimind": __version__,
        "gateway_binary_sha256": binary_sha,
        "model_alias_sha256": hashlib.sha256(model.encode("utf8")).hexdigest(),
        "planned_tickets": len(names),
        "scored_tickets": len(rows),
        "unscored_tickets": len(names) - len(rows),
        "results": rows,
    }
    if failure:
        pending = None
        if run.progress and failure not in {"invalid_results", "protocol_changed"}:
            ordinal, phase, step, elapsed = run.progress
            if ordinal == len(rows) + 1 and ordinal <= len(names):
                pending = {
                    "name": names[ordinal - 1],
                    "phase": phase,
                    "step": step,
                    "elapsed_us": elapsed,
                }
        return {**metadata, "status": "incomplete", "failure": failure, "pending": pending}
    need_id = [r for r in rows if cases[r["name"]][2] in ("consistent", "conflict")]
    abstain = [r for r in rows if r not in need_id]
    elapsed = sorted(r["elapsed_us"] for r in rows)
    return {
        **metadata,
        "status": "passed" if correct == len(names) else "failed",
        "tickets": len(rows),
        "decisions_correct": sum(r["decision"] for r in rows),
        "cases_requiring_citations": len(need_id),
        "exact_citations": sum(r["citations"] for r in need_id),
        "cases_requiring_abstention": len(abstain),
        "correct_abstentions": sum(r["decision"] and r["citations"] for r in abstain),
        "workflows_verified": sum(r["workflow"] for r in rows),
        **({"cards_verified": sum(r["card"] for r in rows)} if direct else {}),
        "fully_correct": correct,
        "both_actors_verified": all(
            r["passed"] for r in rows if r["name"] in {"current", "other_actor"}
        ),
        "p50_ms": elapsed[len(elapsed) // 2] / 1000,
        "max_ms": elapsed[-1] / 1000,
    }


def _invoke(binary: Path, test: str, seconds: int, folder: str, env: dict[str, str]):
    return subprocess.run(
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


def _preflight(binary: Path, folder: str, env: dict[str, str], protocol: str) -> str | None:
    """Run the offline contract before passing any service settings or credentials."""
    try:
        result = _invoke(binary, CONTRACT, 15, folder, env)
    except subprocess.TimeoutExpired:
        return "protocol_timeout"
    lines = result.stdout.decode("utf8", errors="replace").splitlines()
    stamps = [stamp[1] for line in lines if (stamp := _STAMP.fullmatch(line))]
    if (
        result.returncode
        or stamps != [protocol]
        or sum(line.startswith(f"--- PASS: {CONTRACT} (") for line in lines) != 1
        or any(line.startswith(f"--- FAIL: {CONTRACT} (") for line in lines)
    ):
        return "protocol_mismatch"
    return None if _protocol_id() == protocol else "protocol_changed"


def run(args: argparse.Namespace) -> int:
    """Keep unrelated credentials, deployment settings and proxies out of the test."""
    suite = getattr(args, "suite", "manual")
    direct = suite in ("ticket", "transfer", "policy")
    multiple = suite == "support" or direct
    report = getattr(args, "report", None)
    if report and (not multiple or report.exists() or report.is_symlink()):
        raise SystemExit(
            "Choose a new report path with --suite support, ticket, transfer or policy."
        )
    test = SUITES[suite]
    seconds = 780 if multiple else 180
    protocol = _protocol_id()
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
        )
        failure = _preflight(binary, folder, env, protocol)
        if failure:
            execution = _Run(failure=failure)
        else:
            live_env = dict(
                env,
                OMNI_ACCEPTANCE_BRIDGE=str(HERE.parent),
                OMNI_ACCEPTANCE_PYTHON=os.path.abspath(sys.executable),
                OMNI_ACCEPTANCE_MODEL=args.model,
                OMNI_ACCEPTANCE_PORT=str(args.port),
                OMNI_ACCEPTANCE_PROTOCOL=protocol,
            )
            if token:
                live_env[KEY] = token
            try:
                result = _invoke(binary, test, seconds, folder, live_env)
                execution = _read_run(result.stdout, test, result.returncode, token)
            except subprocess.TimeoutExpired as err:
                execution = _read_run(err.stdout or b"", test, None, token)
            if protocol != _protocol_id():
                execution = _Run(failure="protocol_changed")
    if execution.failure in {"protocol_mismatch", "protocol_changed", "protocol_timeout"}:
        print("Gateway contract could not be verified. Rebuild with accept.py build and retry.")
    if multiple:
        summary = _report(
            execution,
            protocol,
            args.model,
            binary,
            direct=direct,
            transfer=suite == "transfer",
            policy=suite == "policy",
        )
        label = "Policy" if suite == "policy" else "Support"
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
        if summary["status"] == "incomplete":
            print(
                f"Incomplete {label.lower()} results ({summary['failure']}). "
                f"Scored {summary['scored_tickets']}/{summary['planned_tickets']}."
            )
            if pending := summary["pending"]:
                print(
                    f"Last checkpoint {pending['name']} phase={pending['phase']} "
                    f"step={pending['step']} elapsed_ms={pending['elapsed_us'] / 1000:.3f}"
                )
            return 1
        print(f"{label} cases fully correct {summary['fully_correct']}/{summary['tickets']}")
        if direct:
            print(f"Backend cards verified {summary['cards_verified']}/{summary['tickets']}")
            if summary["cards_verified"] != summary["tickets"]:
                return 1
        if summary["status"] != "passed":
            return 1
    if not execution.passed:
        if execution.failure:
            print(f"Failure category {execution.failure}")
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
    execute.add_argument("--suite", choices=tuple(SUITES), default="manual")
    execute.add_argument(
        "--report",
        type=Path,
        help="New JSON output path for --suite support, ticket, transfer or policy",
    )
    args = parser.parse_args()
    try:
        return build(args) if args.action == "build" else run(args)
    except subprocess.TimeoutExpired:
        raise SystemExit("Agent acceptance timed out.") from None
    except OSError:
        raise SystemExit(f"Could not execute {args.action}.") from None


if __name__ == "__main__":
    raise SystemExit(main())
