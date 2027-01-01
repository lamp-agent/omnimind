"""Run the offline launcher's indexing routine only against temporary catalogs."""

import hashlib
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import sysconfig
import venv
import wave
from contextlib import closing, contextmanager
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


def launch(
    home, *, check=False, audio=False, gemma=False, rgb=False, pages=True, require_existing=False
):
    # Exercise the exact embedded Python also on Linux CI. Port 0 is a temporary
    # bind probe only. Stop at the server boundary without starting a listener.
    body = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        "gemma+signal" if gemma else "local",
        "fixture-gemma" if gemma else "-",
        "cpu",
        "-",
        "0",
        "0",
        "check" if check else "serve",
        "fixture-clap" if audio else "-",
        "-",
        "yes" if audio and not check else "no",
        "-",
        "yes" if pages else "no",
        "rgb" if rgb else "jpeg",
    ]
    if require_existing:
        args.append("--require-existing")
    with (
        patch.dict(os.environ),
        patch.object(sys, "path", sys.path.copy()),
        patch.object(sys, "argv", args),
        patch("omnimind.http_runtime.run_server") as serve,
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


@pytest.mark.parametrize("check", [True, False])
@pytest.mark.parametrize(
    "case", ["missing-root", "missing-file", "directory", "zero-byte", "other-db"]
)
def test_require_existing_rejects_missing_or_invalid_catalog(tmp_path, case, check):
    home = tmp_path / "previous library"
    db = home / "catalog.sqlite3"
    if case != "missing-root":
        home.mkdir()
    error = "non-empty catalog.sqlite3"
    if case == "directory":
        db.mkdir()
    elif case == "zero-byte":
        db.touch()
    elif case == "other-db":
        # A readable settings table alone must not make an unrelated database eligible.
        with closing(sqlite3.connect(db)) as conn:
            conn.executescript("PRAGMA user_version=1; CREATE TABLE settings(key, value);")
        error = "Unrecognized catalog layout"
    before = snapshot(home) if home.exists() else None
    with patch("omnimind.core.KnowledgeBase") as create, pytest.raises(SystemExit, match=error):
        launch(home, check=check, pages=False, require_existing=True)
    create.assert_not_called()
    assert (snapshot(home) if home.exists() else None) == before
    assert not (home / "objects").exists()


def test_require_existing_accepts_initialized_catalog_with_no_documents(tmp_path):
    home = tmp_path / "empty library"
    with patch("omnimind.server.create_app", side_effect=lambda kb: kb):
        # Without the switch, a normal first launch still initializes the library.
        with closing(launch(home, pages=False)) as kb:
            assert kb.documents(OWNER) == []
        before = snapshot(home)
        with pytest.raises(SystemExit) as status:
            launch(home, pages=False, require_existing=True, check=True)
        assert status.value.code == 0 and snapshot(home) == before
        with closing(launch(home, pages=False, require_existing=True)) as kb:
            assert kb.root == home.resolve() and kb.documents(OWNER) == []


@pytest.mark.parametrize("replace", [False, True])
def test_require_existing_rechecks_catalog_after_preflight(tmp_path, replace):
    home = tmp_path / "upgraded"
    KnowledgeBase(home).close()
    db = home / "catalog.sqlite3"
    moved = tmp_path / "saved.sqlite3"

    def move_during_probe(*_):
        db.rename(moved)
        if replace:
            shutil.copyfile(moved, db)

    error = "catalog changed during startup" if replace else "non-empty catalog.sqlite3"
    with (
        patch("socket.socket.bind", side_effect=move_during_probe),
        patch("omnimind.core.KnowledgeBase") as create,
        pytest.raises(SystemExit, match=error),
    ):
        launch(home, pages=False, require_existing=True)
    create.assert_not_called()
    assert moved.is_file() and db.exists() == replace


def test_rgb_input_only_reaches_opted_in_gemma_preflight(tmp_path, monkeypatch, capsys):
    home = tmp_path / "not created"
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "inherited")
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace())
    monkeypatch.setitem(
        sys.modules,
        "transformers",
        SimpleNamespace(EmbeddingGemma2Model=None, EmbeddingGemma2Processor=None),
    )
    observed = []

    def inspect_encoder():
        observed.append(os.environ.get("OMNIMIND_IMAGE_INPUT"))
        return SimpleNamespace(name="fixture")

    monkeypatch.setattr("omnimind.embeddings.Encoder", inspect_encoder)
    for gemma, rgb in ((False, False), (True, True), (True, False)):
        with pytest.raises(SystemExit) as status:
            launch(home, check=True, gemma=gemma, rgb=rgb)
        assert status.value.code == 0 and not home.exists()
        assert os.environ["OMNIMIND_IMAGE_INPUT"] == "inherited"
        output = capsys.readouterr().out
        if gemma:
            assert ("Image input: rgb" if rgb else "Image input: jpeg") in output
    assert observed == [None, "rgb", None]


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


def windows_checkout(tmp_path, env_name):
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
    env = root / env_name
    venv.EnvBuilder(with_pip=False).create(env)
    (env / "Lib" / "site-packages" / "test-dependencies.pth").write_text(
        sysconfig.get_path("purelib") + "\n", encoding="utf8"
    )
    return root


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launchers")
def test_windows_require_existing_needs_an_explicit_directory(tmp_path, monkeypatch):
    root = windows_checkout(tmp_path, ".venv")
    # Neither a valid default profile nor an inherited CLI setting selects the upgrade target.
    default = root / ".omnimind-local"
    KnowledgeBase(default).close()
    monkeypatch.setenv("OMNIMIND_HOME", str(default))

    def run(*options):
        return subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-File",
                str(root / "scripts" / SCRIPT.name),
                "-RequireExisting",
                "-CheckOnly",
                *options,
            ],
            cwd=root,
            capture_output=True,
            timeout=120,
        )

    implicit = run()
    assert implicit.returncode != 0 and b"explicit -DataDirectory" in implicit.stderr
    home = tmp_path / "older checkout" / ".omnimind-local"
    missing = run("-DataDirectory", str(home))
    assert missing.returncode != 0 and b"non-empty catalog.sqlite3" in missing.stderr
    assert not home.exists()
    KnowledgeBase(home).close()
    before = snapshot(home)
    checked = run("-DataDirectory", str(home))
    assert checked.returncode == 0, checked.stderr
    assert b"older checkout" in checked.stdout and snapshot(home) == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launchers")
def test_windows_shortcut_check_and_powershell_index(tmp_path):
    root = windows_checkout(tmp_path, ".venv")
    home = root / ".omnimind-local"
    kb = library(home)
    before = snapshot(home)
    (root / "src" / "omnimind" / "http_runtime.py").write_text(
        "def run_server(app, **kwargs):\n    assert kwargs['host'] == '127.0.0.1'\n",
        encoding="utf8",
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


@pytest.mark.skipif(sys.platform != "win32", reason="Windows launchers")
def test_windows_rgb_shortcut_and_combined_preflight(tmp_path, monkeypatch):
    root = windows_checkout(tmp_path, ".venv-neural")
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    cmd = ("cmd.exe", "/d", "/c", "Start-OmniMind.cmd")
    ps = (
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(root / "scripts" / SCRIPT.name),
    )

    def run(*args):
        return subprocess.run(args, cwd=root, capture_output=True, timeout=120)

    missing = run(*cmd, "--rgb-images", "--check")
    assert missing.returncode != 0 and b"--rgb-images requires" in missing.stdout
    local = run(*ps, "-Environment", ".venv-neural", "-RgbImages", "-CheckOnly")
    assert local.returncode != 0 and b"-GemmaPath" in local.stderr

    # Supply only the optional imports and model fingerprints. Exercise the
    # actual batch parser, PowerShell profile selection and isolated child.
    models = root / "models"
    for folder in ("embeddinggemma-2", "clap-htsat-unfused", "opus-mt-zh-en"):
        (models / folder).mkdir(parents=True)
    (models / "embeddinggemma-2" / "model.safetensors").touch()
    stubs = {
        "uvicorn": "",
        "torch": "",
        "librosa": "",
        "safetensors": "",
        "onnxruntime": "",
        "transformers": (
            "EmbeddingGemma2Model = EmbeddingGemma2Processor = None\n"
            "ClapFeatureExtractor = ClapModel = RobertaTokenizer = None"
        ),
        "rapidocr_onnxruntime": "RapidOCR = None",
        "sentencepiece": "SentencePieceProcessor = None",
        "omnimind/gemma": (
            "import os\nclass GemmaEncoder:\n"
            "    name = 'fixture-' + os.environ.get('OMNIMIND_IMAGE_INPUT', 'default')"
        ),
        "omnimind/clap": "class ClapEncoder:\n    name = 'fixture-clap'",
        "omnimind/translation": "def _verified_directory(): return 'fixture-opus'",
    }
    for path, content in stubs.items():
        (root / "src" / f"{path}.py").write_text(content, encoding="utf8")
    default = run(*cmd, "--check")
    assert default.returncode == 0, default.stderr
    assert b"fixture-default" in default.stdout and b"Image input: jpeg" in default.stdout
    combined = run(*cmd, "--audio", "--check", "--rgb-images", "--index-pages")
    assert combined.returncode == 0, combined.stderr
    assert b"fixture-rgb" in combined.stdout and b"Image input: rgb" in combined.stdout
    assert b"fixture-clap" in combined.stdout and b"fixture-opus" in combined.stdout
    assert b"PDF scope:" in combined.stdout
    assert not (root / ".omnimind-local").exists()
    assert not (root / ".omnimind-gemma-signal").exists()
