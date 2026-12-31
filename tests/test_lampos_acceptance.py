"""Exercise the opt-in acceptance runner without a model or a Go toolchain."""

import argparse
import json
import subprocess
from pathlib import Path

import pytest

from integrations.lampos.acceptance import accept, support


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
        template = (accept.HERE / "agent_test.go.in").read_text(encoding="utf8")
        assert template.count(accept.STAMP) == 1
        assert source.read_text(encoding="utf8") == template.replace(
            accept.STAMP, accept._protocol_id()
        )
        assert f"func {accept.CONTRACT}(" in template
        assert not (gateway / accept.OVERLAY).exists()
        return subprocess.CompletedProcess(cmd, 0)

    monkeypatch.setattr(accept.subprocess, "run", compile_fixture)
    assert accept.build(args) == 0
    assert len(seen) == 2 and all(not p.exists() for p in seen)
    args.output = lamp / "inside.exe"
    with pytest.raises(SystemExit):
        accept.build(args)


def _preflight_output(protocol):
    return (
        f"    {accept.OVERLAY}:85: OMNI_PROTOCOL {protocol}\n--- PASS: {accept.CONTRACT} (0.00s)\n"
    )


def _mock_gateway(monkeypatch, execute):
    def gateway(cmd, **kw):
        env = kw["env"]
        if cmd[1] == f"-test.run=^{accept.CONTRACT}$":
            assert not any(name.startswith(("OMNI", "LAMP_")) for name in env)
            stdout = _preflight_output(accept._protocol_id()).encode()
            return subprocess.CompletedProcess(cmd, 0, stdout=stdout)
        assert env["OMNI_ACCEPTANCE_PROTOCOL"] == accept._protocol_id()
        return execute(cmd, **kw)

    monkeypatch.setattr(accept.subprocess, "run", gateway)


@pytest.mark.parametrize("suite", ["manual", "support"])
@pytest.mark.parametrize(
    "failure", ["stale", "missing", "duplicate", "failed", "timeout", "changed"]
)
def test_unverified_binary_cannot_request_model_or_earn_credit(
    tmp_path, monkeypatch, capsys, suite, failure
):
    binary = tmp_path / "gateway.test.exe"
    binary.touch()
    report = tmp_path / "report.json" if suite == "support" else None
    args = argparse.Namespace(
        binary=binary, port=18080, model="private-alias", suite=suite, report=report
    )
    monkeypatch.setenv(accept.KEY, "secret-key")
    protocol = accept._protocol_id()
    calls = []

    def gate(cmd, **kw):
        calls.append(cmd)
        assert cmd[1] == f"-test.run=^{accept.CONTRACT}$"
        assert not any(key.startswith(("OMNI", "LAMP_")) for key in kw["env"])
        assert "private-alias" not in str(cmd) and "secret-key" not in str(cmd)
        if failure == "timeout":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"], output=b"private-details")
        if failure == "changed":
            monkeypatch.setattr(accept, "_protocol_id", lambda: "b" * 64)
        text = _preflight_output("0" * 64 if failure == "stale" else protocol)
        if failure == "missing":
            text = "PASS\n"
        if failure == "duplicate":
            text += _preflight_output(protocol)
        text += "private-details\n"
        return subprocess.CompletedProcess(cmd, int(failure == "failed"), stdout=text.encode())

    monkeypatch.setattr(accept.subprocess, "run", gate)
    assert accept.run(args) == 1 and len(calls) == 1
    output = capsys.readouterr().out
    assert "Rebuild" in output and "private-" not in output
    if report:
        result = json.loads(report.read_bytes())
        reason = {"timeout": "protocol_timeout", "changed": "protocol_changed"}.get(
            failure, "protocol_mismatch"
        )
        assert result["status"] == "incomplete" and result["failure"] == reason
        assert result["scored_tickets"] == 0 and result["results"] == []
        assert "fully_correct" not in result


def test_protocol_covers_sources_and_manifest_but_ignores_checkout_newlines(tmp_path, monkeypatch):
    destination = tmp_path / "integrations" / "lampos" / "acceptance"
    destination.mkdir(parents=True)
    (tmp_path / "examples" / "policies").mkdir(parents=True)
    names = [
        "accept.py",
        "support.py",
        "transfer.py",
        "policy_cases.py",
        "fixture.py",
        "agent_test.go.in",
        "../lamp-extension.yaml",
        "../../../examples/policies/travel.txt",
    ]
    expected = accept._protocol_id()
    for name in names:
        value = (accept.HERE / name).read_text(encoding="utf8")
        (destination / name).write_text(value, encoding="utf8", newline="\r\n")
    monkeypatch.setattr(accept, "HERE", destination)
    assert accept._protocol_id() == expected
    for name in names:
        path = destination / name
        original = path.read_bytes()
        path.write_bytes(original + b"changed\n")
        assert accept._protocol_id() != expected
        path.write_bytes(original)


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
            "    omnimind_live_agent_test.go:72: OMNI_CHECK model step=1 prompt_tokens=21 "
            "generated_tokens=9 selected=[omnimind_search]\n"
            f"--- PASS: {result} (0.01s)\n"
        )
        return subprocess.CompletedProcess(cmd, code, stdout=reply.encode())

    _mock_gateway(monkeypatch, execute)
    assert accept.run(args) == expected
    out = capsys.readouterr().out
    assert "selected=[omnimind_search]" in out and "result synthetic-only" not in out
    assert "other output" not in out and "synthetic-only" not in out
    args.port = 0
    with pytest.raises(SystemExit):
        accept.run(args)


def _turn(kb, ticket, *, direct=False):
    """Recreate public event fields using the actual current catalog and review results."""
    from omnimind.evidence_review import LookupRequest, ReviewRequest, lookup, review_evidence
    from omnimind.types import Principal

    who = Principal(support.ACTORS[ticket.actor], frozenset({support.COLLECTION}))
    events = []

    def event(role, modality, **kw):
        events.append({"session_id": "fresh", "role": role, "modality": modality, **kw})

    def pair(name, args, body):
        key = f"call{len(events)}"
        call = {"ID": key, "Name": name, "Arguments": json.dumps(args)}
        event("assistant", "TOOL", tool={"ToolCalls": [call]})
        part = {"Text": json.dumps(body, ensure_ascii=False)}
        event("tool", "TOOL", tool={"ToolCallID": key, "Parts": [part]})

    event("user", "TEXT", text=ticket.inputs()["question"], participant={"actor_id": ticket.actor})
    if direct:
        from omnimind.ticket import TicketRequest, resolve_ticket

        args = {"question": ticket.inputs()["question"]}
        report = resolve_ticket(kb, who, TicketRequest(**args))
        pair(support.TICKET, args, report)
        citations = [c["evidence_id"] for c in report["citations"]]
        event("assistant", "TEXT", text=" ".join([ticket.decision, *citations]), run_id="run")
        return {"session": "fresh", "run": "run", "events": events}
    scope = {"code": ticket.code, "required_tags": list(support.TAGS)}
    hits = lookup(kb, who, LookupRequest(**scope))
    pair(support.LOOKUP, scope, hits)
    ids = [h["evidence_id"] for h in hits["hits"]]
    citations = []
    if ids:
        args = {**scope, "field": support.FIELD, "evidence_ids": ids}
        report = review_evidence(kb, who, ReviewRequest(**args), agent=True)
        pair(support.REVIEW, args, report)
        citations = [c["evidence_id"] for c in report["citations"]]
    event("assistant", "TEXT", text=" ".join([ticket.decision, *citations]), run_id="run")
    return {"session": "fresh", "run": "run", "events": events}


def test_synthetic_support_checks_citations_scope_and_order(tmp_path, monkeypatch):
    import copy
    from contextlib import closing

    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(tmp_path / "db")) as kb:
        tickets = support.seed(kb, tmp_path)
        assert [t.name for t in tickets] == list(support.CASES)
        current, missing, conflict, absent, regional = tickets
        assert current.actor != regional.actor and current.code == regional.code
        assert not current.refs.keys() & regional.refs.keys()
        assert current.refs.keys() == missing.refs.keys() and not absent.refs
        assert len(conflict.refs) == 2
        for ticket in tickets:
            case = _turn(kb, ticket)
            score = ticket.score(case)
            assert score["passed"] and score["calls"] == (2 if ticket.refs else 1)
            case["events"][-1]["text"] += " 建议尝试其他处理办法"
            assert not ticket.score(case)["decision"]

        turn = _turn(kb, current)
        for key, bad in (("code_start", 0), ("code", "E17"), ("value", "不相关"), ("version", 1)):
            malformed = copy.deepcopy(turn)
            part = malformed["events"][4]["tool"]["Parts"][0]
            body = json.loads(part["Text"])
            body["citations"][0][key] = bad
            part["Text"] = json.dumps(body)
            score = current.score(malformed)
            assert score["decision"] and score["citations"]
            assert not score["passed"] and not score["workflow"]

        # A batched proposal cannot have used the lookup receipt.
        batch = copy.deepcopy(turn)
        batch["events"][1]["tool"]["ToolCalls"] += batch["events"].pop(3)["tool"]["ToolCalls"]
        assert not current.score(batch)["workflow"]

        collision = copy.deepcopy(turn)
        collision["events"][1]["tool"]["ToolCalls"][0]["Arguments"] = '{"code":"E18"}'
        assert not current.score(collision)["workflow"]
        turn["events"][-1]["text"] = current.decision
        assert not current.score(turn)["citations"]
        for key, value in (
            ("session_id", "unknown"),
            ("run_id", "old"),
            ("text", regional.decision),
        ):
            broken = copy.deepcopy(turn)
            broken["events"][-1][key] = value
            with pytest.raises(ValueError):
                current.score(broken)
        with pytest.raises(ValueError):
            current.score(_turn(kb, regional))


def _measurements():
    for name, (_, _, kind, _, _) in support.CASES.items():
        reviews = int(kind != "empty")
        yield dict(
            name=name,
            calls=1 + reviews,
            steps=2 + reviews,
            elapsed_us=76100,
            generated_tokens=12,
            prompt_tokens=42,
            valid_lookups=1,
            valid_reviews=reviews,
            workflow=True,
            citations=True,
            decision=True,
            passed=True,
        )


@pytest.mark.parametrize("bad", ["none", "citation", "missing", "raw", "unknown"])
def test_support_report_separates_incomplete_results_from_scores(
    tmp_path, monkeypatch, capsys, bad
):
    binary = tmp_path / "gateway.test.exe"
    binary.touch()
    report = tmp_path / "results" / "report.json"
    args = argparse.Namespace(
        binary=binary, port=18080, model="private-alias", suite="support", report=report
    )
    records = list(_measurements())
    if bad == "missing":
        records.pop()
    elif bad == "raw":
        records[0]["response"] = "sensitive-raw"
    elif bad == "unknown":
        records[0]["name"] = "sensitive-raw"
    elif bad == "citation":
        records[0].update(citations=False, passed=False)

    def execute(cmd, **kw):
        assert "-test.run=^TestOmniMindSupportAgent$" in cmd
        lines = [f"{accept.OVERLAY}:55: OMNI_REPORT {json.dumps(row)}" for row in records]
        lines.append("--- PASS: TestOmniMindSupportAgent (1.00s)")
        return subprocess.CompletedProcess(cmd, 0, stdout="\n".join(lines).encode())

    _mock_gateway(monkeypatch, execute)
    assert accept.run(args) == int(bad != "none")
    assert "sensitive-raw" not in capsys.readouterr().out
    raw = report.read_text(encoding="utf8")
    result = json.loads(raw)
    assert "private-alias" not in raw and "sensitive-raw" not in raw
    assert result["planned_tickets"] == 5
    if bad not in ("none", "citation"):
        assert result["status"] == "incomplete" and "fully_correct" not in result
        assert result["scored_tickets"] == (4 if bad == "missing" else 0)
        assert result["failure"] == (
            "incomplete_results" if bad == "missing" else "invalid_results"
        )
        return
    assert result["status"] == ("passed" if bad == "none" else "failed")
    assert result["unscored_tickets"] == 0
    assert result["tickets"] == 5 and result["fully_correct"] == 5 - int(bad == "citation")
    assert result["exact_citations"] == 3 - int(bad == "citation")
    assert result["correct_abstentions"] == 2 and result["p50_ms"] == 76.1
    with pytest.raises(SystemExit):
        accept.run(args)
    assert report.read_text(encoding="utf8") == raw


@pytest.mark.parametrize(
    ("phase", "failure"),
    [
        ("model_timeout", "model_timeout"),
        ("model_http_error", "model_http_error"),
        ("model_error", "model_error"),
        ("unavailable_tool", "unavailable_tool"),
        ("scope_marker", "scope_marker"),
        ("invalid_transcript", "invalid_transcript"),
        ("verify", "incomplete_results"),
        ("model", "runner_timeout"),
        ("gateway", "suite_timeout"),
    ],
)
def test_interrupted_run_keeps_only_scored_prefix(tmp_path, monkeypatch, capsys, phase, failure):
    binary = tmp_path / "gateway.test.exe"
    binary.touch()
    report = tmp_path / "interrupted.json"
    args = argparse.Namespace(
        binary=binary, port=18080, model="sensitive-model", suite="support", report=report
    )
    prefix = list(_measurements())[:2]
    prefix[0].update(decision=False, passed=False)
    monkeypatch.setenv(accept.KEY, "sensitive-token")

    def execute(cmd, **kw):
        assert kw["timeout"] == 795 and "-test.timeout=780s" in cmd
        lines = [f"{accept.OVERLAY}:55: OMNI_REPORT {json.dumps(row)}" for row in prefix]
        lines += [
            f"{accept.OVERLAY}:10: OMNI_CHECK support decision, citation, or workflow differed",
            f"{accept.OVERLAY}:12: OMNI_STAGE 3 {phase} 2 45001000",
            f"{accept.OVERLAY}:12: OMNI_STAGE 3 sensitive-raw 2 45001000",
            f"{accept.OVERLAY}:13: OMNI_CHECK model step=7 transport error type=sensitive-token",
            f"{accept.OVERLAY}:14: OMNI_CHECK model step=7 prompt_tokens=1 "
            "generated_tokens=1 selected=[sensitive-tool]",
            "other.go:123: unexpected run status failed: sensitive-error",
        ]
        if failure == "runner_timeout":
            raise subprocess.TimeoutExpired(cmd, kw["timeout"], output="\n".join(lines).encode())
        if failure == "suite_timeout":
            lines.append(f"{accept.OVERLAY}:21: OMNI_CHECK suite timeout")
        lines.append("--- FAIL: TestOmniMindSupportAgent (51.30s)")
        return subprocess.CompletedProcess(cmd, 1, stdout="\n".join(lines).encode())

    _mock_gateway(monkeypatch, execute)
    assert accept.run(args) == 1
    raw = report.read_text(encoding="utf8")
    output = capsys.readouterr().out
    assert "sensitive-" not in output + raw and "fully correct" not in output
    result = json.loads(raw)
    assert result["status"] == "incomplete" and result["failure"] == failure
    assert result["scored_tickets"] == 2 and result["unscored_tickets"] == 3
    assert result["results"] == prefix
    assert result["pending"] == {
        "name": "conflict",
        "phase": phase,
        "step": 2,
        "elapsed_us": 45001000,
    }
    assert {"fully_correct", "p50_ms", "max_ms", "both_actors_verified"}.isdisjoint(result)


@pytest.mark.parametrize(
    ("exit_code", "terminal", "wrong", "expected"),
    [
        (1, "FAIL", False, "incomplete"),
        (1, "PASS", False, "incomplete"),
        (0, "OTHER", False, "incomplete"),
        (1, "FAIL", True, "failed"),
    ],
)
def test_full_measurements_still_require_gateway_result(
    tmp_path, monkeypatch, capsys, exit_code, terminal, wrong, expected
):
    binary = tmp_path / "gateway.test.exe"
    binary.touch()
    report = tmp_path / "complete.json"
    args = argparse.Namespace(
        binary=binary, port=18080, model="fixture", suite="support", report=report
    )

    def execute(cmd, **kw):
        rows = list(_measurements())
        if wrong:
            rows[-1].update(decision=False, passed=False)
        lines = [f"{accept.OVERLAY}:55: OMNI_REPORT {json.dumps(row)}" for row in rows]
        if wrong:
            lines.append(
                f"{accept.OVERLAY}:55: OMNI_CHECK support decision, citation, or workflow differed"
            )
        lines.append(f"--- {terminal}: TestOmniMindSupportAgent (5.00s)")
        return subprocess.CompletedProcess(cmd, exit_code, stdout="\n".join(lines).encode())

    _mock_gateway(monkeypatch, execute)
    assert accept.run(args) == 1
    assert "fully correct 5/5" not in capsys.readouterr().out
    result = json.loads(report.read_bytes())
    assert result["status"] == expected and result["scored_tickets"] == 5
    if wrong:
        assert result["fully_correct"] == 4 and result["both_actors_verified"] is False
    else:
        assert result["failure"] == "gateway_failed" and result["pending"] is None
        assert "fully_correct" not in result


@pytest.mark.parametrize(
    ("reason", "reported"),
    [
        (support.ScopeMarker("sensitive"), "scope_marker"),
        (ValueError("sensitive"), "invalid_transcript"),
    ],
)
@pytest.mark.asyncio
async def test_fixture_reports_only_fixed_failure_codes(monkeypatch, capsys, reason, reported):
    import io
    from types import SimpleNamespace

    from integrations.lampos.acceptance import fixture

    class Invalid:
        def inputs(self):
            return {}

        def score(self, _transcript, *, direct):
            raise reason

    monkeypatch.setattr(fixture.sys, "stdin", SimpleNamespace(buffer=io.BytesIO(b"{}\n")))
    await fixture.verify([Invalid()], direct=False)
    out = capsys.readouterr().out
    assert "sensitive" not in out
    assert json.loads(out.splitlines()[-1]) == {"error": reported}


@pytest.mark.parametrize("suite", ["ticket", "transfer"])
def test_direct_ticket_checks_original_question_receipt_and_final_answer(
    tmp_path, monkeypatch, suite
):
    from contextlib import closing

    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    with closing(KnowledgeBase(tmp_path / "db")) as kb:
        from integrations.lampos.acceptance import transfer

        if suite == "transfer":
            assert transfer.TAGS != support.TAGS
            assert list(transfer.CASES) == list(support.CASES)
            cases = transfer.seed(kb, tmp_path, support)
        else:
            cases = support.seed(kb, tmp_path)
        assert len(cases) == 5
        for ticket in cases:
            turn = _turn(kb, ticket, direct=True)
            result = ticket.score(turn, direct=True)
            assert result["passed"] and result["valid_tickets"] == result["calls"] == 1
            with pytest.raises(ValueError):
                ticket.score(turn)
            turn["events"][1]["tool"]["ToolCalls"][0]["Arguments"] = '{"question":"E18"}'
            assert not ticket.score(turn, direct=True)["workflow"]
            for key, value in [
                ("code", "E180"),
                ("required_tags", ["Model-X", "v3"]),
                ("reason", "truncated"),
                ("answer", "其他"),
            ]:
                changed = _turn(kb, ticket, direct=True)
                part = changed["events"][2]["tool"]["Parts"][0]
                body = json.loads(part["Text"])
                body[key] = value
                part["Text"] = json.dumps(body)
                assert not ticket.score(changed, direct=True)["workflow"]
        current = cases[0]
        for key, value in [("quote_start", 1), ("code_start", 1), ("version", 0)]:
            turn = _turn(kb, current, direct=True)
            result = turn["events"][2]["tool"]["Parts"][0]
            body = json.loads(result["Text"])
            body["citations"][0][key] = value
            result["Text"] = json.dumps(body)
            assert not current.score(turn, direct=True)["workflow"]
        turn = _turn(kb, current, direct=True)
        turn["events"][-1]["text"] = current.decision
        assert not current.score(turn, direct=True)["citations"]


def test_direct_ticket_report_does_not_accept_multi_step_counts(tmp_path):
    binary = tmp_path / "gateway"
    binary.touch()
    rows = list(_measurements())
    run = accept._Run(passed=True, records=[json.dumps(row) for row in rows])
    digest = accept._protocol_id()
    incomplete = accept._report(run, digest, "local", binary, direct=True)
    assert incomplete["failure"] == "invalid_results" and "fully_correct" not in incomplete
    for row in rows:
        del row["valid_lookups"], row["valid_reviews"]
        row.update(valid_tickets=1, calls=1, steps=2, card=True)
    run.records = [json.dumps(row) for row in rows]
    summary = accept._report(run, digest, "local", binary, direct=True)
    assert summary["protocol"] == "omnimind-lampos-ticket-v3" and summary["fully_correct"] == 5
    other = accept._report(run, digest, "local", binary, transfer=True)
    assert other["protocol"] == "omnimind-lampos-transfer-v2" and other["fully_correct"] == 5
    assert summary["cards_verified"] == 5
    rows[0].update(citations=False, passed=False)
    run.scoring_failure, run.passed = True, False
    run.records[0] = json.dumps(rows[0])
    summary = accept._report(run, digest, "local", binary, direct=True)
    assert summary["cards_verified"] == 5 and summary["fully_correct"] == 4
    assert summary["status"] == "failed"
    rows[0].update(calls=2)
    run.records[0] = json.dumps(rows[0])
    assert accept._report(run, digest, "local", binary, direct=True)["status"] == "incomplete"
