"""Benchmark protocol, causal controls and fail-closed pairing."""

import copy
import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks import encoder_latency as probe


def test_real_search_probe_exercises_repeats_and_concurrent_misses(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "keep"))
    monkeypatch.setenv("OMNIMIND_ANN", "bogus")
    reports = []
    for mb in (0, 4):
        path = tmp_path / f"{mb}.json"
        args = ["--cache-mb", str(mb), "--output", str(path), "--repeats", "4"]
        probe.main(args)
        out = json.loads(path.read_text(encoding="utf8"))
        assert str(tmp_path) not in path.read_text(encoding="utf8")
        assert out["host_budget_mb"] == out["host_layers"] == 0
        assert out["cuda_limit_percent"] is None
        assert out["trials"]["new"]["encoded_rows"] == 24
        assert out["trials"]["same"]["model_calls"] == (1 if mb else 4)
        assert out["trials"]["repeat"]["model_calls"] == (0 if mb else 4)
        stats = out["trials"]["parallel"]
        assert stats["numerics"]["changed_top1"] == 0
        assert stats["numerics"]["min_cosine"] == 1
        assert stats["p95_ms"] == sorted(stats["latencies_ms"])[22]
        assert stats["workers"] == 4 and stats["calls"] == 24
        reports.append(out)
        with pytest.raises(SystemExit):
            probe.main(args)
    assert not (tmp_path / "keep").exists() and os.environ["OMNIMIND_ANN"] == "bogus"
    assert all(
        item["identical_scores"] and item["changed_rankings"] == 0
        for item in probe.compare(*reports).values()
    )
    altered = copy.deepcopy(reports[1])
    altered["panel_sha256"] = "mismatch"
    with pytest.raises(ValueError, match="panel"):
        probe.compare(reports[0], altered)
    for key, value in (("torch_threads", 2), ("platform", "other")):
        with pytest.raises(ValueError, match=key):
            probe.compare(reports[0], {**reports[1], key: value})


@pytest.mark.parametrize(
    "flags",
    [
        ["--encoder", "gemma"],
        ["--encoder", "e5"],
        ["--gemma-dtype", "float32"],
        ["--device", "cuda"],
        ["--encoder", "e5+gemma"],
        ["--batch-ms", "2"],
        ["--resident", "1"],
        ["--host-mb", "1"],
        ["--host-mb", "-1"],
        ["--host-mb", "65537"],
        ["--cuda-limit-percent", "78"],
        ["--device", "cuda", "--cuda-limit-percent", "0"],
        ["--device", "cuda", "--cuda-limit-percent", "101"],
    ],
)
def test_probe_never_selects_a_remote_or_missing_model(tmp_path, flags):
    with pytest.raises(ValueError):
        probe.main([*flags, "--output", str(tmp_path / "new.json")])
    assert not list(tmp_path.iterdir())


def test_numerical_check_follows_text_after_reordering():
    a, b = np.eye(2, dtype=np.float32)
    out = probe._agreement(
        {"first": a, "second": b}, {"second": b, "first": b}, [[1, 2], [2, 1]], [[2, 1], [2, 1]]
    )
    assert out == dict(
        min_cosine=0, mean_cosine=0.5, max_abs_error=1, changed_top1=1, changed_rankings=1
    )
    with pytest.raises(RuntimeError):
        probe._agreement({"q": a}, {"wrong": b}, [[1]], [[1]])


@pytest.mark.parametrize("dtype", [None, "float32", "bfloat16"])
def test_gemma_precision_is_explicit_and_local(tmp_path, dtype, monkeypatch):
    observed = {}

    def capture(opts):
        observed.update(probe._configure(opts))
        return {}

    monkeypatch.setattr(probe, "run", capture)
    arguments = ["--encoder", "gemma", "--gemma", str(tmp_path)]
    if dtype:
        arguments.extend(["--gemma-dtype", dtype])
    probe.main([*arguments, "--output", str(tmp_path / "example.json")])
    assert observed["OMNIMIND_GEMMA_DTYPE"] == (dtype or "bfloat16")
    assert observed["HF_HUB_OFFLINE"] == "1" and observed["OMNIMIND_GEMMA_DEVICE"] == "cpu"


def _archived(name):
    folder = Path(__file__).resolve().parents[1] / "benchmarks/results/latency"
    return json.loads((folder / f"gemma-{name}.json").read_bytes())


@pytest.mark.parametrize("profile", ["cpu", "cpu-fp32", "4090", "4090-wsl"])
def test_existing_reports_compare_without_remeasurement(profile):
    off, on, batch = (_archived(f"{profile}-{arm}") for arm in ("off", "on", "batch"))
    assert probe.compare(off, on)["same"]["model_calls"] == [4, 1]
    assert probe.compare(on, batch)["parallel"]["changed_rankings"] == 0
    with pytest.raises(ValueError, match="E5 CUDA"):
        probe.compare(on, on, compare_residency=True)


@pytest.mark.parametrize("encoder", ["e5-omni:example", "e5+gemma:v1:example"])
def test_compare_decoder_residency_requires_an_explicit_control(encoder, tmp_path, capsys):
    # Only the pairing metadata matters here. Reuse a recorded trial to avoid loading a model.
    base = dict(_archived("4090-on"), encoder=encoder, resident_layers=20, decoder_budget_mb=14000)
    for key, value in (
        ("resident_layers", 21),
        ("decoder_budget_mb", 0),
        ("gpu_device_bytes", 123),
        ("version", "different"),
    ):
        with pytest.raises(ValueError, match=key):
            probe.compare(base, {**base, key: value})
    other = dict(base, resident_layers=24, decoder_budget_mb=0)
    for key, value in (("cache_mb", 0), ("batch_ms", 6), ("gpu_device_bytes", 123)):
        with pytest.raises(ValueError, match=key):
            probe.compare(base, {**other, key: value}, compare_residency=True)
    with pytest.raises(ValueError, match="resident_layers"):
        probe.compare(base, dict(other, resident_layers=29), compare_residency=True)
    paths = [tmp_path / "auto.json", tmp_path / "fixed.json"]
    for path, report in zip(paths, (base, other), strict=True):
        path.write_text(json.dumps(report), encoding="utf8")
    probe.main(["--compare", *map(str, paths), "--compare-residency"])
    result = json.loads(capsys.readouterr().out)["new"]
    assert result["resident_layers"] == [20, 24] and result["decoder_budget_mb"] == [14000, 0]
    with pytest.raises(SystemExit):
        probe.main(["--compare-residency", "--output", str(tmp_path / "unexpected.json")])
    assert not (tmp_path / "unexpected.json").exists()


@pytest.mark.parametrize(
    ("profile", "args", "budget", "count"),
    [
        ("e5", [], 0, 0),
        ("e5", ["--resident", "20", "--host-mb", "65536"], 65536, 8),
        ("e5+gemma", ["--decoder-mb", "14000", "--host-mb", "445"], 445, 1),
    ],
)
def test_host_budget_reaches_streamed_backend(profile, args, budget, count, monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_E5_HOST_MB", "999")

    def capture(opts):
        env = probe._configure(opts)
        assert env["OMNIMIND_E5_HOST_MB"] == str(budget) and env["OMNIMIND_E5_STREAM"] == "1"
        assert env["OMNIMIND_E5_RESIDENT_LAYERS"] == str(opts.resident)
        assert env["OMNIMIND_E5_DECODER_MB"] == str(opts.decoder_mb)
        assert opts.cuda_limit_percent == 78
        e5 = SimpleNamespace(resident_layers=20, host_mb=budget, host_layers=count)
        backend = SimpleNamespace(e5=e5) if profile == "e5+gemma" else e5
        return probe._residency(opts, SimpleNamespace(_backend=backend))

    monkeypatch.setattr(probe, "run", capture)
    path = tmp_path / "profile.json"
    probe.main(
        [
            "--encoder",
            profile,
            "--device",
            "cuda",
            "--cuda-limit-percent",
            "78",
            "--e5",
            str(tmp_path),
            "--gemma",
            str(tmp_path),
            "--output",
            str(path),
            *args,
        ]
    )
    report = json.loads(path.read_bytes())
    assert report["host_budget_mb"] == budget and report["host_layers"] == count
    assert report["resident_layers"] == 20


@pytest.mark.parametrize("limit", [None, 1, 22, 78, 100])
def test_cuda_limit_only_changes_the_allocator_on_request(limit):
    calls = []
    cuda = SimpleNamespace(
        is_available=lambda: True,
        is_bf16_supported=lambda: True,
        set_per_process_memory_fraction=lambda value, device: calls.append((value, device)),
        reset_peak_memory_stats=lambda: calls.append("reset"),
        get_device_name=lambda: "test",
        get_device_properties=lambda index: SimpleNamespace(total_memory=2048),
    )
    torch = SimpleNamespace(cuda=cuda, version=SimpleNamespace(cuda="test"))
    assert probe._configure_cuda(torch, limit)["gpu_device_bytes"] == 2048
    assert calls == (["reset"] if limit is None else [(limit / 100, 0), "reset"])


def test_old_reports_and_explicit_host_comparisons():
    old = dict(_archived("4090-on"), encoder="e5+gemma:fixture", resident_layers=20)
    empty = dict(old, host_layers=0, host_budget_mb=0, cuda_limit_percent=None)
    assert probe.compare(old, empty)["new"]["identical_scores"]
    assert "host_layers" not in old
    host = dict(old, host_layers=4, host_budget_mb=2048)
    with pytest.raises(ValueError, match="host_layers"):
        probe.compare(old, host)
    with pytest.raises(ValueError, match="host_budget_mb"):
        probe.compare(host, dict(host, host_budget_mb=2100))
    result = probe.compare(old, host, compare_residency=True)["new"]
    assert result["host_layers"] == [0, 4] and result["host_budget_mb"] == [0, 2048]
    for explicit in (False, True):
        for limit in (None, 22):
            with pytest.raises(ValueError, match="cuda_limit_percent"):
                probe.compare(
                    dict(host, cuda_limit_percent=78),
                    dict(host, cuda_limit_percent=limit),
                    compare_residency=explicit,
                )


@pytest.mark.parametrize(
    "changes",
    [
        {"host_budget_mb": True},
        {"host_budget_mb": -1},
        {"host_budget_mb": 65537},
        {"host_layers": -1},
        {"host_layers": True},
        {"host_layers": 9},
        {"host_layers": 1, "host_budget_mb": 444},
        {"host_budget_mb": 0},
        {"cuda_limit_percent": True},
        {"cuda_limit_percent": 0},
        {"cuda_limit_percent": 101},
    ],
)
def test_malformed_memory_data_is_rejected_even_when_both_reports_match(changes):
    report = dict(
        _archived("4090-on"),
        encoder="e5-omni:fixture",
        resident_layers=20,
        host_layers=4,
        host_budget_mb=65536,
    )
    report.update(changes)
    with pytest.raises(ValueError, match="host_|cuda_limit_percent"):
        probe.compare(report, report, compare_residency=True)


def test_foreign_or_partial_memory_fields_are_rejected():
    cpu = _archived("cpu-on")
    for invalid in (
        dict(cpu, host_budget_mb=0),
        dict(cpu, host_budget_mb=800, host_layers=1),
        dict(cpu, cuda_limit_percent=22),
    ):
        with pytest.raises(ValueError):
            probe.compare(invalid, invalid)


def test_partial_report_is_never_published(tmp_path):
    path = tmp_path / "result.json"
    with pytest.raises(ValueError):
        probe._write_report(path, {"first": 1, "last": float("nan")})
    assert not list(tmp_path.iterdir())


def test_concurrent_writer_wins_without_overwrite(tmp_path, monkeypatch):
    path = tmp_path / "result.json"
    dump = json.dump

    def race(report, target, **kwargs):
        assert Path(target.name).parent == tmp_path and not path.exists()
        path.write_bytes(b"other result")
        dump(report, target, **kwargs)

    monkeypatch.setattr(probe.json, "dump", race)
    with pytest.raises(FileExistsError):
        probe._write_report(path, {"example": 1})
    assert path.read_bytes() == b"other result"
    assert list(tmp_path.iterdir()) == [path]
