"""Run the offline launcher's indexing routine only against temporary catalogs."""

import hashlib
import json
import os
import shutil
import socket
import subprocess
import sys
import sysconfig
import venv
import wave
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import httpx
import pytest
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"
OWNER = Principal("local", frozenset({"*"}), True)
TOKEN = "synthetic-launcher-test"


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")


def grant(path, *, write=True, collection="public"):
    rule = {
        "sha256": hashlib.sha256(TOKEN.encode()).hexdigest(),
        "tenant": "local",
        "subject": "tester",
        "write": write,
        "collections": [collection],
    }
    path.write_text(json.dumps({"tokens": [rule]}), encoding="utf8")


def library(home):
    kb = KnowledgeBase(home)
    path = home.parent / "exhibit.pdf"
    # Both coverage and indexing should ignore the first, archived revision.
    for wings in (("Archived",), ("North", "South")):
        pdf = Canvas(str(path))
        for wing in wings:
            pdf.drawString(72, 700, f"{wing} hall")
            pdf.showPage()
        pdf.save()
        kb.ingest(OWNER, path, "public")
    return kb


def launch(home, *, check=False, audio=False):
    # Exercise the exact embedded Python also on Linux CI. Port 0 is a temporary
    # bind probe only. Stop at the server boundary without starting a listener.
    body = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        "local",
        "-",
        "cpu",
        "-",
        "0",
        "0",
        "check" if check else "serve",
        "fixture-clap" if audio else "-",
        "-",
        "yes" if audio and not check else "no",
        "-",
        "yes",
    ]
    with (
        patch.dict(os.environ),
        patch.object(sys, "path", sys.path.copy()),
        patch.object(sys, "argv", args),
        patch("uvicorn.run") as serve,
    ):
        try:
            exec(compile(body, str(SCRIPT), "exec"), {"__name__": "__main__"})
        except SystemExit:
            serve.assert_not_called()
            raise
        assert "OMNIMIND_TOKEN" not in os.environ
        serve.assert_called_once()
        return serve.call_args.args[0]


def snapshot(home):
    return {p.name: p.read_bytes() for p in home.iterdir() if p.is_file()}


def test_preflight_avoids_creation_and_respects_read_only_grants(tmp_path, monkeypatch, capsys):
    home = tmp_path / "no data yet"
    with pytest.raises(SystemExit) as status:
        launch(home, check=True)
    assert status.value.code == 0 and not home.exists()
    with pytest.raises(SystemExit, match="existing catalog"):
        launch(home)
    assert not home.exists()

    kb = library(home)
    kb.ingest(OWNER, tmp_path / "exhibit.pdf", "private")
    with kb.connection(write=True) as db:
        db.execute("DROP TABLE page_vectors")  # A pre-page-index catalog.
    before = snapshot(home)
    access = tmp_path / "grants.json"
    grant(access, write=False)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    with pytest.raises(SystemExit) as status:
        launch(home, check=True)
    assert status.value.code == 0 and "coverage not checked" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="valid bearer token"):
        launch(home)
    monkeypatch.setenv("OMNIMIND_TOKEN", TOKEN)
    with pytest.raises(SystemExit) as status:
        launch(home, check=True)
    assert status.value.code == 0 and "PDF pages indexed: 0/2" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="write grant"):
        launch(home)
    assert snapshot(home) == before


@pytest.mark.asyncio
async def test_page_and_audio_backfills_share_only_the_authorized_scope(
    tmp_path, monkeypatch, capsys
):
    kb = library(tmp_path / "index")
    pdf = tmp_path / "exhibit.pdf"
    kb.ingest(OWNER, pdf, "private")
    kb.ingest(Principal("other", frozenset({"*"}), True), pdf, "public")
    path = tmp_path / "sample.wav"
    with wave.open(str(path), "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(b"\x11\x22" * 16000)
    for group in ("public", "private"):
        kb.ingest(OWNER, path, group)

    class Sound:
        name, dimension = "fixture", 2

        def encode(self, segments):
            return [[1, 0] for _ in segments]

    # Replace only model dependencies. Use the real audio decoder and both writers.
    monkeypatch.setattr("omnimind.clap.ClapEncoder", Sound)
    for package in ("librosa", "safetensors", "torch"):
        monkeypatch.setitem(sys.modules, package, SimpleNamespace())
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(ClapFeatureExtractor=None, ClapModel=None, RobertaTokenizer=None),
    )
    access = tmp_path / "grants.json"
    grant(access)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_TOKEN", TOKEN)
    with pytest.raises(SystemExit, match="Audio coverage incomplete"):
        launch(kb.root, check=True, audio=True)
    app = launch(kb.root, audio=True)
    output = capsys.readouterr().out
    assert "Indexed 1 sound windows" in output and "Added 2" in output and TOKEN not in output
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1") as client:
        query = {"query": "North hall"}
        assert (await client.post("/api/search/pages", json=query)).status_code == 401
        response = await client.post(
            "/api/search/pages", json=query, headers={"Authorization": f"Bearer {TOKEN}"}
        )
        assert response.status_code == 200, response.text
        scores = response.json()[0]["scores"]
        assert scores["page_count"] == scores["page_views_indexed"] == 2
    with kb.connection() as db:
        for table, count in (("audio_vectors", 1), ("page_vectors", 2)):
            rows = db.execute(
                f"SELECT d.tenant,d.collection FROM {table} v JOIN chunks c ON c.seq=v.seq JOIN documents d ON c.doc=d.id"
            )
            assert [tuple(row) for row in rows] == [("local", "public")] * count
    launch(kb.root, audio=True)
    assert "Added 0, reused 2" in capsys.readouterr().out


def test_changed_grant_during_page_inference_stops_publication(tmp_path, monkeypatch):
    kb = library(tmp_path / "library")
    access = tmp_path / "grants.json"
    grant(access)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_TOKEN", TOKEN)
    encode = KnowledgeBase.encode

    def change_scope(self, items):
        vectors = encode(self, items)
        grant(access, collection="different")
        return vectors

    monkeypatch.setattr(KnowledgeBase, "encode", change_scope)
    with pytest.raises(SystemExit, match="grant changed"):
        launch(kb.root)
    with kb.connection() as db:
        assert not db.execute("SELECT 1 FROM page_vectors").fetchone()


def test_loss_of_write_access_rolls_back_only_the_active_page(tmp_path, monkeypatch):
    kb = library(tmp_path / "library")
    access = tmp_path / "grants.json"
    grant(access)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_TOKEN", TOKEN)
    original = KnowledgeBase.connection

    @contextmanager
    def revoke_on_second_page(self, write=False):
        with original(self, write=write) as db:
            if write and db.execute("SELECT count(*) FROM page_vectors").fetchone()[0] == 1:

                def on_statement(statement):
                    if statement.strip().startswith("INSERT INTO page_vectors"):
                        grant(access, write=False)

                db.set_trace_callback(on_statement)
            yield db

    monkeypatch.setattr(KnowledgeBase, "connection", revoke_on_second_page)
    with pytest.raises(SystemExit, match="grant changed"):
        launch(kb.root)
    with kb.connection() as db:
        assert db.execute("SELECT count(*) FROM page_vectors").fetchone()[0] == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launchers")
def test_windows_shortcut_check_and_powershell_index(tmp_path):
    # The shortcut always picks a profile relative to its own checkout.
    # Copy the launcher and sources, never invoke the developer's default library.
    root = tmp_path / "checkout with spaces"
    (root / "scripts").mkdir(parents=True)
    shutil.copy2(SCRIPT, root / "scripts")
    shutil.copy2(ROOT / "Start-OmniMind.cmd", root)
    shutil.copytree(
        ROOT / "src" / "omnimind",
        root / "src" / "omnimind",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    env = root / ".venv"
    venv.EnvBuilder(with_pip=False).create(env)
    (env / "Lib" / "site-packages" / "test-dependencies.pth").write_text(
        sysconfig.get_path("purelib") + "\n", encoding="utf8"
    )
    home = root / ".omnimind-local"
    kb = library(home)
    before = snapshot(home)
    (root / "src" / "uvicorn.py").write_text(
        "def run(app, **kwargs):\n    assert kwargs['host'] == '127.0.0.1'\n", encoding="utf8"
    )

    def run(*cmd):
        result = subprocess.run(cmd, cwd=root, capture_output=True, timeout=120)
        assert result.returncode == 0, result.stderr
        return result.stdout

    assert b"PDF pages indexed: 0/2" in run(
        "cmd.exe", "/d", "/c", "Start-OmniMind.cmd", "--index-pages", "--check"
    )
    assert snapshot(home) == before
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = str(probe.getsockname()[1])
    out = run(
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(root / "scripts" / SCRIPT.name),
        "-IndexPages",
        "-Port",
        port,
    )
    assert b"PDF pages indexed: 2/2" in out
    hits = kb.search_pages(OWNER, "North hall")
    assert hits[0]["scores"]["page_views_indexed"] == 2
