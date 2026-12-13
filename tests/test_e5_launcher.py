"""Exercise the E5 launch profile without a GPU, real weights or a listening service."""

import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from omnimind import clap, e5

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    for key in ("E5_PATH", "E5_DEVICE", "E5_STREAM", "GEMMA_PATH", "GEMMA_DEVICE", "IMAGE_INPUT"):
        monkeypatch.setenv("OMNIMIND_" + key, "inherited")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "http://127.0.0.1:8123/v1/chat/completions")
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "fixture")
    # The files are discoverable but importing them, hashing real weights or
    # configuring an actual inference session is unnecessary for preflight.
    source = tmp_path / "src"
    source.mkdir()
    for name in (
        "torch",
        "torchvision",
        "transformers",
        "safetensors",
        "librosa",
        "rapidocr_onnxruntime",
    ):
        (source / f"{name}.py").write_text("raise AssertionError('unexpected model import')\n")
    monkeypatch.syspath_prepend(str(source))
    path = tmp_path / "model snapshot"
    path.mkdir()
    for name in e5._FILES:
        (path / name).write_bytes(b"placeholder")
    return path


def child(home, path, *options, check=True, extras=False):
    body = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        "e5" if path else "local",
        str(path or "-"),
        "cuda:2" if path else "cpu",
        "-",
        "frames" if extras else "0",
        "8765",
        "check" if check else "serve",
        str(home.parent / "clap") if extras else "-",
        "-",
        "no",
        "-",
        "yes" if extras else "no",
        "rgb" if extras else "jpeg",
        *options,
    ]
    with (
        patch.dict(os.environ),
        patch.object(sys, "path", sys.path.copy()),
        patch.object(sys, "argv", args),
        patch("socket.socket.bind") as bind,
        patch("socket.socket.connect") as connect,
        patch("uvicorn.run") as serve,
    ):
        with pytest.raises(SystemExit) as status:
            exec(compile(body, str(SCRIPT), "exec"), {"__name__": "__main__"})
        settings = {k: v for k, v in os.environ.items() if k.startswith("OMNIMIND_")}
    bind.assert_not_called()
    connect.assert_not_called()
    serve.assert_not_called()
    return status.value.code, settings


def test_e5_preflight_isolates_the_profile_and_optional_experts(snapshot, tmp_path, capsys):
    home = tmp_path / "no data"
    sound = tmp_path / "clap"
    sound.mkdir()
    for filename in (*clap._FILES, "model.safetensors"):
        (sound / filename).write_bytes(b"fixture")
    code, settings = child(home, snapshot, "--fact-reader", "--e5-stream", extras=True)
    assert code == 0 and not home.exists()
    assert settings["OMNIMIND_ENCODER"] == "e5"
    assert settings["OMNIMIND_E5_PATH"] == str(snapshot)
    assert settings["OMNIMIND_E5_DEVICE"] == "cuda:2"
    assert settings["OMNIMIND_E5_STREAM"] == "1"
    assert settings["OMNIMIND_IMAGE_INPUT"] == "rgb"
    assert settings["OMNIMIND_AUDIO_MODE"] == "hybrid"
    assert settings["OMNIMIND_OCR"] == "frames"
    assert settings["OMNIMIND_ANSWER_READER"] == "fact"
    assert not any(k.startswith("OMNIMIND_GEMMA_") for k in settings)
    assert os.environ["OMNIMIND_E5_PATH"] == "inherited"
    output = capsys.readouterr().out
    assert "E5 checksums, CUDA and BF16 support not checked" in output
    assert "device=cuda:2 | streaming=on" in output and e5.NAME in output
    assert "Image input: rgb" in output and "Audio: hybrid" in output
    assert "PDF scope:" in output and "Answer reader: fact" in output


def test_e5_and_stream_are_opt_in(snapshot, tmp_path):
    home = tmp_path / "empty"
    code, settings = child(home, snapshot)
    assert code == 0 and "OMNIMIND_E5_STREAM" not in settings
    assert "OMNIMIND_IMAGE_INPUT" not in settings and "OMNIMIND_ANSWER_URL" not in settings
    code, settings = child(home, None)
    assert code == 0 and settings["OMNIMIND_ENCODER"] == "local"
    assert not any(k.startswith("OMNIMIND_E5_") for k in settings)
    assert "-E5Stream" in child(home, None, "--e5-stream")[0]
    assert not home.exists()


def test_e5_checks_snapshot_before_creating_a_catalog(snapshot, tmp_path):
    home = tmp_path / "no catalog"
    # Every file is nonempty, but no placeholder passes the real startup checksums.
    assert "checksum" in child(home, snapshot, check=False)[0]
    shard = next(snapshot.glob("*.safetensors"))
    shard.write_bytes(b"")
    assert shard.name in child(home, snapshot)[0]
    shard.unlink()
    assert shard.name in child(home, snapshot)[0]
    assert not home.exists()


@pytest.mark.parametrize("encoder", [e5.NAME, "local-v2"])
def test_e5_preflight_compares_catalog_identity_without_writing(snapshot, tmp_path, encoder):
    home = tmp_path / "catalog"
    home.mkdir()
    database = home / "catalog.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE settings(key TEXT, value TEXT)")
        db.execute("INSERT INTO settings VALUES('encoder', ?)", (encoder,))
        db.commit()
    before = database.read_bytes()
    code, _ = child(home, snapshot)
    if encoder == e5.NAME:
        assert code == 0
    else:
        assert "Encoder mismatch" in code
    assert list(home.iterdir()) == [database] and database.read_bytes() == before


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher")
def test_powershell_selects_a_separate_e5_profile_and_rejects_conflicts(snapshot, tmp_path):
    # The script resolves default data directories beside its checkout.
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    shutil.copy2(SCRIPT, scripts)
    shutil.copytree(
        ROOT / "src" / "omnimind",
        tmp_path / "src" / "omnimind",
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    command = [
        "powershell.exe",
        "-NoProfile",
        "-NonInteractive",
        "-File",
        str(scripts / SCRIPT.name),
        "-CheckOnly",
        "-Environment",
        sys.prefix,
    ]

    def run(*args):
        return subprocess.run([*command, *args], capture_output=True, timeout=60)

    default = run("-E5Path", str(snapshot))
    assert default.returncode == 0, default.stderr
    assert b"device=cuda | streaming=off" in default.stdout
    assert b".omnimind-e5" in default.stdout and b"Image input: jpeg" in default.stdout
    custom = tmp_path / "chosen directory"
    selected = run(
        "-Encoder",
        "e5",
        "-E5Path",
        str(snapshot),
        "-Device",
        "cuda:3",
        "-E5Stream",
        "-RgbImages",
        "-FactReader",
        "-DataDirectory",
        str(custom),
    )
    assert selected.returncode == 0, selected.stderr
    assert b"device=cuda:3 | streaming=on" in selected.stdout
    assert b"chosen directory" in selected.stdout and b"Answer reader: fact" in selected.stdout
    assert b"Image input: rgb" in selected.stdout
    for args in (
        ("-Encoder", "e5"),
        ("-E5Stream",),
        ("-E5Path", str(snapshot), "-Device", "cpu"),
        ("-E5Path", str(snapshot), "-GemmaPath", str(snapshot)),
        ("-E5Path", str(snapshot), "-Encoder", "local"),
        ("-E5Path", str(snapshot), "-Encoder", "gemma+signal"),
        ("-GemmaPath", str(snapshot), "-E5Stream"),
    ):
        assert run(*args).returncode != 0, args
    assert not custom.exists() and not list(tmp_path.glob(".omnimind-*"))
