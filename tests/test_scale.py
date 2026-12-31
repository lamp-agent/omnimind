"""Exercise the benchmark with small, reproducible catalog copies."""

from __future__ import annotations

import copy
import json
import os
import sqlite3
import sys
from contextlib import closing

import pytest

from benchmarks import scale, scale_compare


@pytest.fixture
def fixture(tmp_path):
    directory = tmp_path / "frozen"
    manifest = scale.build(directory, 211, 32)
    return directory, manifest


def test_frozen_fixture_has_hidden_controls(fixture):
    root, seal = fixture
    assert (
        seal["corpus_sha256"] == "c285d32d6d6c3e37b5bd3d702e45408ab0b69d35dbae8cfab57d4fd3fa2fa297"
    )
    assert seal["public_documents"] == 3
    assert scale._schedule(211, 8) == [0, 61, 167, 211, 69, 152, 41, 211]
    with closing(
        sqlite3.connect((root / scale.DATA).as_uri() + "?mode=ro&immutable=1", uri=True)
    ) as db:
        assert db.execute("SELECT count(*) FROM vectors").fetchone() == (217,)
        assert db.execute(
            "SELECT count(*) FROM words WHERE words MATCH 'MX00000000'"
        ).fetchone() == (4,)
        assert db.execute(
            "SELECT count(*) FROM words WHERE words MATCH 'MX00000211'"
        ).fetchone() == (3,)
    with pytest.raises(FileExistsError):
        scale.build(root, 12, 16)


def test_scale_cli_replay(tmp_path, fixture, monkeypatch):
    root, original = fixture
    output = tmp_path / "results" / "scale.json"
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "unused"))
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "invalid")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "invalid")
    argv = ["scale", "run", str(root), "--calls", "8", "--output", str(output)]
    monkeypatch.setattr(sys, "argv", argv)
    scale.main()
    assert os.getenv("OMNIMIND_AUDIO_MODE") == "invalid" and not (tmp_path / "unused").exists()
    assert scale._sha(root / scale.DATA) == original["index_sha256"]
    assert set(x.name for x in tmp_path.iterdir()) == {"frozen", "results"}
    report = json.loads(output.read_bytes())
    assert report["fixture"] == original
    assert (
        report["targets_sha256"]
        == "e6026be2962e695c2f29cf11cfec9609e90d3dc3dd3ec63d84976ceeae6c9c62"
    )
    assert report["ann_bytes"] == 0
    assert set(report["modes"]) == set(scale.MODES)
    for name, mode in report["modes"].items():
        assert mode["first"]["calls"] == mode["first"]["top1_hits"] == 1
        assert [r["workers"] for r in mode["warm"]] == [1, 4, 8]
        assert len({r["rankings_sha256"] for r in mode["warm"]}) == 1
        for run in mode["warm"]:
            assert run["calls"] == 8
            assert run["top1_hits"] == run["positives"] == 6
            assert run["negatives"] == 2
            if name in ("lexical", "lookup"):
                assert run["negative_empty"] == 2
            assert run["peak_rss_bytes_to_date"] > 0
            assert run["calls_per_second"] > 0
            assert 0 <= run["p50_ms"] <= run["p95_ms"] <= run["max_ms"]
    # Neither an existing report nor a file within the sealed fixture can be used as output.
    for target in (output, root / "extra.json"):
        monkeypatch.setattr(sys, "argv", [*argv[:-1], str(target)])
        with pytest.raises(SystemExit, match="2"):
            scale.main()


def test_refuse_a_changed_catalog(fixture):
    root, _ = fixture
    with (root / scale.DATA).open("r+b") as stream:
        stream.write(b"CHANGED")
    with pytest.raises(ValueError, match="checksum"):
        scale.replay(root)


def test_abort_on_wrong_scope_or_unexpected_hits(monkeypatch):
    record = {
        "evidence_id": "private-1",
        "collection": "internal",
        "version": 1,
        "document_id": "private",
    }
    payload = {"truncated": False, "hits": [record]}
    monkeypatch.setattr(scale, "lookup", lambda *args: payload)

    def query():
        return scale._query(None, "lookup", None, 0, 99, False)

    with pytest.raises(RuntimeError, match="out-of-scope"):
        query()
    record.update(evidence_id="row-00000001", collection="manuals", document_id="manual-00000000")
    with pytest.raises(RuntimeError, match="revision"):
        query()
    record["version"] = 2
    with pytest.raises(RuntimeError, match="wrong record set"):
        query()
    payload["truncated"] = True
    with pytest.raises(RuntimeError, match="truncated"):
        query()


@pytest.mark.parametrize(
    "settings",
    [
        {"workers": [2, 2]},
        {"workers": [0]},
        {"workers": [1, 4, 8], "calls": 4},
        {"modes": ["unknown"]},
        {"cache_mb": -1},
        {"cache_mb": 65537},
        {"cache_mb": True},
        {"spill_mb": 65537},
        {"spill_mb": True},
        {"calls": 3},
        {"engine": "unknown"},
    ],
)
def test_validate_run_before_copy(tmp_path, settings):
    with pytest.raises(ValueError):
        scale.replay(tmp_path / "missing", **settings)


def test_ann_reuses_graph_between_modes(fixture):
    pytest.importorskip("usearch")
    root, _ = fixture
    report = scale.replay(
        root, modes=("dense", "hybrid"), calls=4, workers=(1, 2), engine="usearch"
    )
    assert report["ann_bytes"] > 0
    assert not report["modes"]["dense"]["ann_before_first"]
    assert report["modes"]["hybrid"]["ann_before_first"]
    assert not (root / "ann-v1").exists()


def test_comparison_requires_paired_runs(fixture, tmp_path, monkeypatch, capsys):
    root, _ = fixture
    settings = dict(modes=("dense",), calls=4, workers=(1,))
    old = scale.replay(root, **settings, cache_mb=0)
    new = scale.replay(root, **settings, cache_mb=1)
    result = scale_compare.compare(old, new)
    assert result["all_rankings_equal"] and result["cache_mb"] == [0, 1]
    with pytest.raises(ValueError, match="targets"):
        scale_compare.compare(old, {**new, "targets_sha256": "different"})
    other = copy.deepcopy(new)
    other["fixture"]["index_sha256"] = "unpaired"
    with pytest.raises(ValueError, match="index"):
        scale_compare.compare(old, other)
    new["modes"]["dense"]["warm"][0]["rankings_sha256"] = "different"
    paths = [tmp_path / name for name in ("a", "b")]
    for path, report in zip(paths, (old, new), strict=True):
        scale._write(path, report)
    monkeypatch.setattr(sys, "argv", ["scale_compare", *map(str, paths)])
    with pytest.raises(SystemExit, match="1"):
        scale_compare.main()
    assert not json.loads(capsys.readouterr().out)["all_rankings_equal"]
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--allow-rank-changes"])
    scale_compare.main()
    assert not json.loads(capsys.readouterr().out)["modes"]["dense"]["warm"][0]["same_rankings"]
