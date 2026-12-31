"""Independent annotations, isolated question panels and aggregate-only offline reports."""

from __future__ import annotations

import hashlib
import json
import os
import sys
from copy import deepcopy

import pytest

from benchmarks import tickets
from benchmarks.tickets_data import FIXTURE, PROTOCOL, SHA256, load_panel, split_for


def panel():
    body = "📘\n故障码: E17\n处理办法: 重新选择\n故障码: E99\n处理办法: 重新选择"
    evidence = {
        "source": "secret-1",
        "version": 2,
        "code_start": body.index("E17"),
        "quote_start": body.index("处理办法"),
        "quote_end": body.index("\n故障码: E99"),
    }
    gold = {
        "code": "E17",
        "tags": ["Model-X", "v2"],
        "status": "consistent",
        "answer": "重新选择",
        "evidence": [evidence],
    }
    doc = {
        "source": "secret-1",
        "versions": ["故障码: E17\n处理办法: 关闭", body],
        "tags": gold["tags"].copy(),
        "access": "visible",
    }
    ticket = {"question": "Model-X v2 报 E17，怎么处理？", "gold": gold}
    return {
        "protocol": PROTOCOL,
        "groups": [{"group": "maple", "documents": [doc], "tickets": [ticket]}],
    }


def save(path, data):
    path.write_bytes(json.dumps(data, ensure_ascii=False).encode())
    return path


def test_freeze_and_nonoverlap(tmp_path):
    assert hashlib.sha256(FIXTURE.read_bytes()).hexdigest() == SHA256
    dev = load_panel(None)
    assert len(dev) == 2 and sum(len(g.tickets) for g in dev) == 19
    expected = panel()
    holdout = deepcopy(expected["groups"][0])
    holdout["group"] = "east"
    holdout["tickets"][0]["question"] = "E17 出现，Model-X v2 的处理办法是什么？"
    holdout["documents"][0]["source"] = holdout["tickets"][0]["gold"]["evidence"][0]["source"] = (
        "extra"
    )
    holdout["documents"][0]["versions"] = [
        s + "\n补充" for s in holdout["documents"][0]["versions"]
    ]
    expected["groups"].append(holdout)
    assert split_for("maple") == "dev" and split_for("east") == "holdout"
    path = tmp_path / "local.json"
    for _ in range(2):
        save(path, expected)
        digest = hashlib.sha256(path.read_bytes()).hexdigest().upper()
        assert [g.group for g in load_panel(path, sha256=digest)] == ["maple"]
        assert [g.group for g in load_panel(path, "holdout")] == ["east"]
        with pytest.raises(ValueError):
            load_panel(path, sha256="0" * 64)
        expected["groups"].reverse()
    holdout["documents"][0]["versions"][-1] = panel()["groups"][0]["documents"][0]["versions"][-1]
    with pytest.raises(ValueError):
        load_panel(save(path, expected))


@pytest.mark.parametrize(
    "failure",
    [
        "protocol",
        "tags",
        "private",
        "version",
        "code",
        "line",
        "truncated",
        "answer",
        "null",
        "duplicate",
        "path",
        "owner",
        "repeat",
        "unknown",
    ],
)
def test_reject_invalid_targets_before_catalog_open(tmp_path, failure):
    data = panel()
    group = data["groups"][0]
    doc = group["documents"][0]
    ticket = group["tickets"][0]
    target = ticket["gold"]
    ref = target["evidence"][0]
    body = doc["versions"][-1]
    if failure == "protocol":
        data["protocol"] = "updated"
    elif failure == "tags":
        target["tags"] = ["v9"]
    elif failure == "private":
        doc["access"] = "foreign"
    elif failure == "version":
        ref["version"] = 1
    elif failure == "code":
        ref["code_start"] += 1
    elif failure == "line":
        ref["quote_start"] = True
    elif failure == "truncated":
        ref["quote_end"] -= 1
    elif failure == "answer":
        target["answer"] = "关闭"
    elif failure == "null":
        target["status"] = "insufficient"
    elif failure == "duplicate":
        group["tickets"].append({**ticket, "question": "  " + ticket["question"].upper()})
    elif failure == "path":
        doc["source"] = "../manual.txt"
    elif failure == "owner":
        # The same literal field under another code must not satisfy this target.
        ref.update(quote_start=body.rindex("处理办法"), quote_end=len(body))
    elif failure == "repeat":
        target["evidence"].append(ref.copy())
    else:
        ticket["required_tags"] = ["v2"]
    with pytest.raises(ValueError):
        load_panel(save(tmp_path / "private.json", data))


def test_score_exact_owner_even_when_neighbor_has_same_value(tmp_path):
    group = load_panel(save(tmp_path / "file.json", panel()))[0]
    doc = group.documents[0]
    body = doc.versions[-1]
    target = group.tickets[0].gold
    ref = target.evidence[0]
    info = dict(document_id="doc", version=2, modality="text", collection="manuals")
    # An offset of two Unicode scalars separates the document and segment origins.
    hit = dict(
        info,
        id="allowed",
        is_current=True,
        source=doc.source,
        text=body[2:],
        meta={"char_start": 2},
    )
    row = dict(
        info,
        evidence_id=hit["id"],
        code="E17",
        code_start=ref.code_start - 2,
        code_end=ref.code_start + 1,
        quote_start=ref.quote_start - 2,
        quote_end=ref.quote_end - 2,
        quote=body[ref.quote_start : ref.quote_end],
        value=target.answer,
    )
    prediction = dict(
        status="consistent",
        code="E17",
        required_tags=target.tags,
        field="处理办法",
        answer=target.answer,
        citations=[row],
        missing_ids=[],
    )

    def check(*, candidate=row, source=hit, bind_code=True, **kwargs):
        response = {**prediction, "citations": [candidate], **kwargs}
        return tickets._score(response, [source], {"doc": doc}, target, bind_code=bind_code)

    assert check()["passed"] == check()["questions_with_both_spans"] == 1
    for change in [
        {"quote_start": body.rindex("处理办法") - 2, "quote_end": len(body) - 2},
        {"code_start": False},
        {"code_end": ref.code_start + 2},
        {"code": "E99"},
        {"version": 1},
        {"evidence_id": "hidden"},
        {"value": "关闭"},
        {"quote": "处理办法"},
    ]:
        r = check(candidate={**row, **change})
        assert r["text_correct"] and not r["passed"]
    old = {k: v for k, v in row.items() if not k.startswith("code")}
    assert check(candidate=old, bind_code=False)["passed"]
    assert not check(candidate=old)["passed"]
    assert not check(source={**hit, "is_current": False})["passed"]
    assert not check(required_tags=["v3"])["passed"]
    assert not check(answer="错误")["passed"]
    assert not check(missing_ids=["other"])["passed"]


def test_unsupported_guess_and_empty_timings():
    ticket = next(t for g in load_panel(None) for t in g.tickets if t.gold.status == "insufficient")
    result = dict(
        status="insufficient",
        answer="",
        code=None,
        field=None,
        required_tags=[],
        citations=[],
        missing_ids=[],
    )
    safe = tickets._score(result, [], {}, ticket.gold)
    assert safe["passed"] == safe["correct_refusals"] == 1
    guess = tickets._score(dict(result, answer="猜测"), [], {}, ticket.gold)
    assert guess["false_answers"] == 1 and not guess["passed"]
    summary = tickets._summary(safe, {"reopen": []})
    assert summary["precision_when_answering"] is None
    assert summary["latency"]["reopen"] == {"calls": 0, "p50_ms": None, "p95_ms": None}


def test_development_uses_only_question_and_read_grant(monkeypatch):
    from omnimind import ticket

    native = ticket.resolve_ticket
    seen = []

    def observe(kb, who, request, *, bind_code):
        assert request.model_fields_set == {"question", "collection"}
        assert not who.write and who.collections == {"manuals"}
        seen.append((request.question, bind_code))
        return native(kb, who, request, bind_code=bind_code)

    monkeypatch.setattr(ticket, "resolve_ticket", observe)
    report = tickets.evaluate()
    assert report["protocol"] == PROTOCOL and report["split"] == "dev"
    assert report["revision_and_scope"] == dict(
        current_segments=6,
        retired_readable=1,
        retired_review_rejections=1,
        hidden_read_rejections=2,
        hidden_review_rejections=2,
    )
    assert len(seen) == len(set(seen)) == 38
    assert sum(report["paired"].values()) == 19 and report["paired"]["bound_only"] > 0
    for key, method in report["methods"].items():
        assert method["positives"] == 7 and method["nulls"] == 12
        assert method["conflicts"] == 2
        assert method["latency"]["question"]["calls"] == method["latency"]["resolve"]["calls"] == 19
        assert method["latency"]["reopen"]["calls"] == method["citations"]
        assert (
            method["answered_with_correct_evidence"] + method["correct_refusals"]
            == method["passed"]
        )
        if key == "bound":
            assert method["questions_with_both_spans"] > 0
            assert method["answer_and_evidence_rate"] > 0
            assert method["false_answers"] == 0


def test_private_cli_reports_no_content_or_paths(monkeypatch, tmp_path, capsys):
    file = save(tmp_path / "private.json", panel())
    output = tmp_path / "reports" / "aggregate.json"
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "existing"))
    command = ["tickets", "--input", str(file), "--output", str(output)]
    monkeypatch.setattr(sys, "argv", command)
    tickets.main()
    assert not (tmp_path / "existing").exists()
    assert os.environ["OMNIMIND_ENCODER"] == "unavailable"
    raw = output.read_text("utf8")
    data = json.loads(raw)
    assert data["input"] == "local" and "fixture_sha256" not in data
    for secret in (
        "maple",
        "Model-X",
        "E17",
        "重新选择",
        "secret-1",
        "private.json",
        str(tmp_path),
    ):
        assert secret not in json.dumps(data, ensure_ascii=False)
    before = file.read_bytes()
    for wrong in (["--output", str(file)], ["--sha256", "0" * 64], ["--split", "holdout"]):
        monkeypatch.setattr(sys, "argv", command[:3] + wrong)
        with pytest.raises(SystemExit, match="2"):
            tickets.main()
        assert file.read_bytes() == before
    file.write_text('{"question":"secret-1","question":"E17"}', encoding="utf8")
    monkeypatch.setattr(sys, "argv", command)
    with pytest.raises(SystemExit, match="2"):
        tickets.main()
    captured = capsys.readouterr()
    assert not captured.out and "failed" in captured.err
    assert "E17" not in captured.err and "private.json" not in captured.err
