"""Benchmark protocol, causal controls and fail-closed pairing."""

import copy
import json
import os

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
