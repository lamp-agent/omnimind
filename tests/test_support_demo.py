"""Run the offline handover and verify its temporary boundary."""

import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from omnimind import support_demo
from omnimind.cli import app


def test_support_demo_with_unrelated_machine_settings(tmp_path, monkeypatch):
    existing = tmp_path / "existing"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(support_demo.tempfile, "tempdir", str(tmp_path))
    unrelated = {
        "OMNIMIND_HOME": str(existing),
        "OMNIMIND_ACCESS_FILE": str(tmp_path / "missing-grants.json"),
        "OMNIMIND_ENCODER": "unknown",
        "OMNIMIND_AUDIO_MODE": "unknown",
        "OMNIMIND_OCR": "unknown",
        "OMNIMIND_IMAGE_INPUT": "unknown",
        "OMNIMIND_VLM_URL": "invalid",
        "OMNIMIND_ASR_MODEL": str(tmp_path / "missing-model"),
    }
    for key, value in unrelated.items():
        monkeypatch.setenv(key, value)
    run = CliRunner().invoke(app, ["demo"])
    assert run.exit_code == 0, run.exception
    report = json.loads(run.stdout)
    assert report["filters"] == {"code": "E17", "required_tags": ["Model-X", "v2"]}
    assert report["before"]["status"] == "conflict"
    assert report["after"]["status"] == "matched"
    before, after = [
        {e["title"]: e for e in report[phase]["citations"]} for phase in ("before", "after")
    ]
    assert before.keys() == after.keys() == {"用户手册", "客服速查表"}
    assert before["用户手册"] == after["用户手册"]
    prior, current = before["客服速查表"], after["客服速查表"]
    assert prior["version"] == 1 and current["version"] == 2
    for citation in (*before.values(), *after.values()):
        assert citation["code"] == "E17"
        assert citation["code_start"] < citation["code_end"] <= citation["quote_start"]
        assert citation["quote_end"] - citation["quote_start"] == len(citation["quote"])
    assert "打开设置页" in prior["quote"] and "打开帮助页" in current["quote"]
    history = report["history"]
    assert history["evidence_id"] == prior["evidence_id"] != current["evidence_id"]
    assert prior["quote"] in history["text"]
    assert not history["is_current"] and not history["accepted_for_current_review"]
    assert report["controls"] == {"v2 / E170": ["其他故障码"], "v3 / E17": ["新版手册"]}
    assert report["access"] == {"staff_hits": 2, "editor_hits": 3, "staff_can_read_internal": False}
    assert "内部工单" not in run.stdout
    assert all(os.environ[key] == value for key, value in unrelated.items())
    assert not existing.exists()
    assert not list(tmp_path.glob("omnimind-demo-*"))


def test_support_demo_cleans_up_after_interrupted_child(monkeypatch):
    monkeypatch.setenv("OMNIMIND_TOKEN", "sample-only")
    monkeypatch.setenv("MODEL_ENDPOINT", "sample-only")
    folders = []

    def fail(cmd, *, cwd, env, **_):
        assert "-I" in cmd
        assert "OMNIMIND_TOKEN" not in env and "MODEL_ENDPOINT" not in env
        assert env["OMNIMIND_ENCODER"] == "local"
        folders.append(Path(cwd))
        assert Path(env["OMNIMIND_HOME"]).parent == folders[0]
        return subprocess.CompletedProcess(cmd, 1, stdout=b"partial output")

    monkeypatch.setattr(support_demo.subprocess, "run", fail)
    with pytest.raises(RuntimeError, match="offline support"):
        support_demo.run_demo()
    assert len(folders) == 1 and not folders[0].exists()
