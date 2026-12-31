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


def _turn(kb, ticket):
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
def test_support_report_is_complete_and_aggregate_only(tmp_path, monkeypatch, capsys, bad):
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

    monkeypatch.setattr(accept.subprocess, "run", execute)
    assert accept.run(args) == int(bad != "none")
    assert "sensitive-raw" not in capsys.readouterr().out
    if bad not in ("none", "citation"):
        assert not report.exists()
        return
    raw = report.read_text(encoding="utf8")
    result = json.loads(raw)
    assert "private-alias" not in raw
    assert result["tickets"] == 5 and result["fully_correct"] == 5 - int(bad == "citation")
    assert result["exact_citations"] == 3 - int(bad == "citation")
    assert result["correct_abstentions"] == 2 and result["p50_ms"] == 76.1
    with pytest.raises(SystemExit):
        accept.run(args)
    assert report.read_text(encoding="utf8") == raw
