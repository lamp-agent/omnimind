"""Exercise the E5 launch profile without a GPU, real weights or a listening service."""

import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import pytest

from omnimind import clap, e5, gemma
from omnimind.embeddings import Encoder
from omnimind.query_cache import QueryCache

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "start-local.ps1"


@pytest.fixture
def snapshot(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in tuple(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    for key in (
        "E5_PATH",
        "E5_DEVICE",
        "E5_STREAM",
        "E5_RESIDENT_LAYERS",
        "E5_DECODER_MB",
        "E5_HOST_MB",
        "QUERY_BATCH_MS",
        "QUERY_BATCH_SIZE",
        "QUERY_CACHE_MB",
        "QUERY_CACHE_TTL",
        "GEMMA_PATH",
        "GEMMA_DEVICE",
        "GEMMA_DTYPE",
        "GEMMA_BATCH_SIZE",
        "IMAGE_INPUT",
    ):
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


@pytest.fixture
def gemma_snapshot(tmp_path):
    path = tmp_path / "gemma snapshot"
    path.mkdir()
    for name in gemma._SNAPSHOT:
        (path / name).write_bytes(b"tiny gemma fixture")
    return path


def child(home, path, *options, check=True, extras=False, second=None):
    body = SCRIPT.read_text(encoding="utf8").split("@'\n", 1)[1].split("\n'@ |", 1)[0]
    encoder = "e5" if path else "local"
    if second:
        encoder = "e5+gemma"
        options = (str(second), *options)
    args = [
        "-",
        str(ROOT / "src"),
        str(home),
        encoder,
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
        patch("omnimind.http_runtime.run_server") as serve,
    ):
        with pytest.raises(SystemExit) as status:
            exec(compile(body, str(SCRIPT), "exec"), {"__name__": "__main__"})
        settings = {k: v for k, v in os.environ.items() if k.startswith("OMNIMIND_")}
    bind.assert_not_called()
    connect.assert_not_called()
    serve.assert_not_called()
    return status.value.code, settings


def test_e5_budget_and_query_groups(snapshot, tmp_path, capsys, monkeypatch):
    code, settings = child(
        tmp_path / "no data",
        snapshot,
        "--e5-stream",
        "--e5-decoder-mb=8192",
        "--e5-host-mb=04096",
        "--query-batch-ms=6",
        "--query-batch-size=3",
    )
    assert code == 0
    assert settings["OMNIMIND_E5_DECODER_MB"] == "8192"
    assert settings["OMNIMIND_E5_HOST_MB"] == "4096"
    assert os.environ["OMNIMIND_E5_HOST_MB"] == "inherited"
    assert (
        settings["OMNIMIND_QUERY_BATCH_MS"] == "6" and settings["OMNIMIND_QUERY_BATCH_SIZE"] == "3"
    )
    text = capsys.readouterr().out
    assert "E5 decoder budget: 8192 MiB" in text and "up to 3 in 6 ms" in text
    assert "E5 host cache budget: 4096 MiB" in text
    # Check that the exact child settings configure the actual encoder and query scheduler.
    digest = hashlib.sha256(b"placeholder").hexdigest()
    monkeypatch.setattr(e5, "_FILES", dict.fromkeys(e5._FILES, digest))
    with patch.dict(os.environ, settings):
        model = Encoder()
        assert model._backend.decoder_mb == 8192 and model._backend.resident_layers == 0
        assert model._backend.host_mb == 4096
        assert model._backend.streaming and model._backend._model is None
        batch = QueryCache(model)._batch
        assert batch.seconds == 0.006 and batch.size == 3
    assert not (tmp_path / "no data").exists()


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
    assert settings["OMNIMIND_E5_RESIDENT_LAYERS"] == "0"
    assert settings["OMNIMIND_E5_DECODER_MB"] == "0"
    assert settings["OMNIMIND_E5_HOST_MB"] == "0"
    assert settings["OMNIMIND_QUERY_BATCH_MS"] == "0"
    assert settings["OMNIMIND_QUERY_BATCH_SIZE"] == "4"
    assert settings["OMNIMIND_QUERY_CACHE_MB"] == "4"
    assert settings["OMNIMIND_QUERY_CACHE_TTL"] == "300"
    assert settings["OMNIMIND_IMAGE_INPUT"] == "rgb"
    assert settings["OMNIMIND_AUDIO_MODE"] == "hybrid"
    assert settings["OMNIMIND_OCR"] == "frames"
    assert settings["OMNIMIND_ANSWER_READER"] == "fact"
    assert not any(k.startswith("OMNIMIND_GEMMA_") for k in settings)
    assert os.environ["OMNIMIND_E5_PATH"] == "inherited"
    output = capsys.readouterr().out
    assert "E5 checksums, CUDA and BF16 support not checked" in output
    assert "device=cuda:2 | streaming=on" in output and e5.NAME in output
    assert "E5 resident layers: 0/28" in output
    assert "E5 host cache budget:" not in output
    assert "Text query cache: on | 4 MiB | TTL 300 s" in output
    assert "Image input: rgb" in output and "Audio: hybrid" in output
    assert "PDF scope:" in output and "Answer reader: fact" in output


def test_e5_and_stream_are_opt_in(snapshot, tmp_path):
    home = tmp_path / "empty"
    code, settings = child(home, snapshot)
    assert code == 0 and "OMNIMIND_E5_STREAM" not in settings
    assert "OMNIMIND_E5_RESIDENT_LAYERS" not in settings
    assert "OMNIMIND_E5_HOST_MB" not in settings
    assert "OMNIMIND_IMAGE_INPUT" not in settings and "OMNIMIND_ANSWER_URL" not in settings
    code, settings = child(home, None, "--e5-host-mb=0")
    assert code == 0 and settings["OMNIMIND_ENCODER"] == "local"
    assert settings["OMNIMIND_QUERY_CACHE_MB"] == "0"
    assert settings["OMNIMIND_QUERY_CACHE_TTL"] == "300"
    assert not any(k.startswith("OMNIMIND_E5_") for k in settings)
    assert "-E5Stream" in child(home, None, "--e5-stream")[0]
    assert "-QueryBatchMS" in child(home, None, "--query-cache-mb=4", "--query-batch-ms=1")[0]
    assert not home.exists()


def test_host_cache_can_run_without_a_gpu_residency_setting(snapshot, tmp_path):
    code, settings = child(tmp_path / "empty", snapshot, "--e5-stream", "--e5-host-mb=1")
    assert code == 0
    assert settings["OMNIMIND_E5_HOST_MB"] == "1"
    assert settings["OMNIMIND_E5_DECODER_MB"] == settings["OMNIMIND_E5_RESIDENT_LAYERS"] == "0"


@pytest.mark.parametrize(
    ("option", "mb", "ttl"),
    [("--query-cache-mb=0", "0", "300"), ("--query-cache-ttl=0", "4", "0")],
)
def test_either_zero_disables_the_query_cache(snapshot, tmp_path, capsys, option, mb, ttl):
    code, settings = child(tmp_path / "empty", snapshot, option)
    assert code == 0
    assert settings["OMNIMIND_QUERY_CACHE_MB"] == mb
    assert settings["OMNIMIND_QUERY_CACHE_TTL"] == ttl
    assert "Text query cache: off" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("options", "message"),
    [
        (("--e5-resident-layers=1",), "-E5Stream"),
        (("--e5-decoder-mb=1",), "-E5Stream"),
        (("--e5-host-mb=1",), "-E5Stream"),
        (("--e5-stream", "--e5-host-mb=65537"), "-E5HostMB"),
        (("--e5-stream", "--e5-host-mb=-1"), "-E5HostMB"),
        (("--e5-stream", "--e5-host-mb=1.5"), "-E5HostMB"),
        (("--e5-stream", "--e5-decoder-mb=65537"), "-E5DecoderMB"),
        (("--e5-stream", "--e5-decoder-mb=1024", "--e5-resident-layers=2"), "-E5DecoderMB"),
        (
            ("--e5-stream", "--e5-host-mb=4", "--e5-decoder-mb=1024", "--e5-resident-layers=2"),
            "-E5DecoderMB",
        ),
        (("--query-batch-ms=9",), "-QueryBatchMS"),
        (("--query-batch-size=1",), "-QueryBatchSize"),
        (("--query-batch-size=9",), "-QueryBatchSize"),
        (("--query-batch-ms=3", "--query-cache-mb=0"), "-QueryBatchMS"),
        (("--query-batch-ms=3", "--query-cache-ttl=0"), "-QueryBatchMS"),
        (("--e5-stream", "--e5-resident-layers=29"), "-E5ResidentLayers"),
        (("--query-cache-mb=257",), "-QueryCacheMB"),
        (("--query-cache-ttl=86401",), "-QueryCacheTTL"),
        (("--query-cache-mb=-1",), "-QueryCacheMB"),
        (("--query-cache-ttl=0.5",), "-QueryCacheTTL"),
        (("--query-cache-mb=4", "--query-cache-mb=0"), "Duplicate"),
        (("--e5-stream=0",), "Unexpected"),
    ],
)
def test_reject_invalid_runtime_options(snapshot, tmp_path, options, message):
    home = tmp_path / "empty"
    assert message in child(home, snapshot, *options)[0]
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


def catalog(home, encoder):
    home.mkdir()
    database = home / "catalog.sqlite3"
    with closing(sqlite3.connect(database)) as db:
        db.execute("CREATE TABLE settings(key TEXT, value TEXT)")
        db.execute("INSERT INTO settings VALUES('encoder', ?)", (encoder,))
        db.commit()
    return database


@pytest.mark.parametrize("encoder", [e5.NAME, "local-v2"])
def test_e5_preflight_compares_catalog_identity_without_writing(snapshot, tmp_path, encoder):
    home = tmp_path / "catalog"
    database = catalog(home, encoder)
    before = database.read_bytes()
    code, _ = child(home, snapshot)
    if encoder == e5.NAME:
        assert code == 0
    else:
        assert "Encoder mismatch" in code
    assert list(home.iterdir()) == [database] and database.read_bytes() == before


def test_dual_preflight_uses_shared_cuda_and_real_gemma_fingerprint(
    snapshot, gemma_snapshot, tmp_path, capsys
):
    from omnimind._embeddings.dual import dual_name

    home = tmp_path / "dual catalog"
    name = dual_name("gemma2:768:v1:bfloat16:" + gemma._fingerprint(gemma_snapshot))
    database = catalog(home, name)
    before = database.read_bytes()
    code, settings = child(
        home,
        snapshot,
        "--e5-stream",
        "--fact-reader",
        "--e5-resident-layers=28",
        "--e5-host-mb=65536",
        "--query-cache-mb=256",
        "--query-cache-ttl=86400",
        second=gemma_snapshot,
    )
    assert code == 0
    assert settings["OMNIMIND_ENCODER"] == "e5+gemma"
    assert settings["OMNIMIND_E5_DEVICE"] == settings["OMNIMIND_GEMMA_DEVICE"] == "cuda:2"
    assert settings["OMNIMIND_E5_PATH"] == str(snapshot)
    assert settings["OMNIMIND_E5_STREAM"] == "1"
    assert settings["OMNIMIND_E5_RESIDENT_LAYERS"] == "28"
    assert settings["OMNIMIND_E5_HOST_MB"] == "65536"
    assert settings["OMNIMIND_QUERY_CACHE_MB"] == "256"
    assert settings["OMNIMIND_QUERY_CACHE_TTL"] == "86400"
    assert settings["OMNIMIND_GEMMA_PATH"] == str(gemma_snapshot)
    assert settings["OMNIMIND_GEMMA_DTYPE"] == "bfloat16"
    assert settings["OMNIMIND_GEMMA_BATCH_SIZE"] == "4"
    assert settings["OMNIMIND_ANSWER_READER"] == "fact"
    assert os.environ["OMNIMIND_GEMMA_DTYPE"] == "inherited"
    output = capsys.readouterr().out
    assert name in output and "Image input: jpeg" in output
    assert "EmbeddingGemma 2 | device=cuda:2 | dtype=bfloat16 | batch=4" in output
    (gemma_snapshot / "model.safetensors").write_bytes(b"different snapshot")
    assert "Encoder mismatch" in child(home, snapshot, second=gemma_snapshot)[0]
    assert "Encoder mismatch" in child(home, snapshot)[0]
    assert list(home.iterdir()) == [database] and database.read_bytes() == before


def test_dual_preflight_checks_both_snapshots_and_never_creates_a_catalog(
    snapshot, gemma_snapshot, tmp_path
):
    home = tmp_path / "empty"
    # A presence-only E5 preflight must never bypass full verification while serving.
    assert "checksum" in child(home, snapshot, second=gemma_snapshot, check=False)[0]
    weights = gemma_snapshot / "model.safetensors"
    weights.write_bytes(b"")
    assert weights.name in child(home, snapshot, second=gemma_snapshot)[0]
    weights.unlink()
    assert weights.name in child(home, snapshot, second=gemma_snapshot)[0]
    weights.write_bytes(b"restored fixture")
    shard = next(snapshot.glob("*.safetensors"))
    shard.unlink()
    assert shard.name in child(home, snapshot, second=gemma_snapshot)[0]
    assert not home.exists()


@pytest.fixture
def powershell(snapshot, tmp_path):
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

    return run


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher")
def test_powershell_selects_a_separate_e5_profile_and_rejects_conflicts(
    snapshot, tmp_path, powershell
):
    run = powershell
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
        "-E5ResidentLayers",
        "2",
        "-E5HostMB",
        "4096",
        "-QueryCacheMB",
        "8",
        "-QueryCacheTTL",
        "120",
        "-RgbImages",
        "-FactReader",
        "-DataDirectory",
        str(custom),
    )
    assert selected.returncode == 0, selected.stderr
    assert b"device=cuda:3 | streaming=on" in selected.stdout
    assert b"E5 resident layers: 2/28" in selected.stdout
    assert b"E5 host cache budget: 4096 MiB" in selected.stdout
    assert b"Text query cache: on | 8 MiB | TTL 120 s" in selected.stdout
    assert b"chosen directory" in selected.stdout and b"Answer reader: fact" in selected.stdout
    assert b"Image input: rgb" in selected.stdout
    for args in (
        ("-Encoder", "e5"),
        ("-E5Stream",),
        ("-E5Path", str(snapshot), "-E5ResidentLayers", "1"),
        ("-E5Path", str(snapshot), "-E5HostMB", "1"),
        ("-E5Path", str(snapshot), "-E5Stream", "-E5HostMB", "1.5"),
        ("-QueryCacheMB", "0.5"),
        ("-QueryCacheTTL", "86401"),
        ("-E5Path", str(snapshot), "-Device", "cpu"),
        ("-E5Path", str(snapshot), "-GemmaPath", str(snapshot)),
        ("-E5Path", str(snapshot), "-Encoder", "local"),
        ("-E5Path", str(snapshot), "-Encoder", "gemma+signal"),
        ("-GemmaPath", str(snapshot), "-E5Stream"),
    ):
        assert run(*args).returncode != 0, args
    assert not custom.exists() and not list(tmp_path.glob(".omnimind-*"))


@pytest.mark.skipif(sys.platform != "win32", reason="Windows PowerShell launcher")
def test_powershell_dual_requires_explicit_selection_and_both_snapshots(
    snapshot, gemma_snapshot, tmp_path, powershell
):
    both = ("-E5Path", str(snapshot), "-GemmaPath", str(gemma_snapshot))
    dual = ("-Encoder", "e5+gemma")
    result = powershell(
        *dual,
        *both,
        "-Device",
        "cuda:1",
        "-E5Stream",
        "-E5DecoderMB",
        "65536",
        "-E5HostMB",
        "65536",
        "-QueryBatchMS",
        "8",
        "-QueryBatchSize",
        "8",
        "-RgbImages",
    )
    assert result.returncode == 0, result.stderr
    assert b".omnimind-e5-gemma" in result.stdout and b"Image input: rgb" in result.stdout
    assert b"E5-Omni | device=cuda:1 | streaming=on" in result.stdout
    assert b"E5 decoder budget: 65536 MiB" in result.stdout
    assert b"E5 host cache budget: 65536 MiB" in result.stdout
    assert b"Text query grouping: up to 8 in 8 ms" in result.stdout
    assert b"Text query cache: on | 4 MiB | TTL 300 s" in result.stdout
    assert b"EmbeddingGemma 2 | device=cuda:1 | dtype=bfloat16 | batch=4" in result.stdout
    default = powershell(*dual, *both)
    assert default.returncode == 0, default.stderr
    assert b"E5-Omni | device=cuda | streaming=off" in default.stdout
    assert b"E5 decoder budget:" not in default.stdout
    assert b"E5 host cache budget:" not in default.stdout
    assert b"Text query grouping:" not in default.stdout
    assert b"EmbeddingGemma 2 | device=cuda |" in default.stdout
    for args in (
        both,
        ("-Encoder", "e5", *both),
        ("-Encoder", "gemma+signal", *both),
        (*dual, "-E5Path", str(snapshot)),
        (*dual, "-GemmaPath", str(gemma_snapshot)),
        (*dual, *both, "-Device", "cpu"),
    ):
        assert powershell(*args).returncode != 0, args
    assert not list(tmp_path.glob(".omnimind-*"))
