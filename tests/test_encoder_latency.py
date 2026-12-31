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


@pytest.mark.parametrize(
    "flags",
    [
        ["--encoder", "gemma"],
        ["--encoder", "e5"],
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
