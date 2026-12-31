"""Validate comparison evidence without running a scale trial during CI."""

from copy import deepcopy

import pytest

from benchmarks import ann_pair


def test_overlap_counts_order_changes_and_missing_hits():
    stats = ann_pair._agreement([["a", "b"], ["c", "d"], []], [["b", "a"], ["c"], []])
    assert stats == dict(matching_ids=3, exact_ids=4, identical_lists=1, overlap=0.75)
    assert ann_pair._agreement([[]], [[]])["overlap"] is None


@pytest.mark.parametrize("other", [[], [["a", "a"]], [["a"], ["b"]]])
def test_invalid_list_comparison(other):
    with pytest.raises(ValueError):
        ann_pair._agreement([["a", "b"]], other)


@pytest.mark.parametrize("field", ["targets_sha256", "usearch", "modes"])
def test_cross_run_incompatibility(field):
    sample = dict(modes={"dense": {"rankings": [["a"]]}}, usearch="v1", targets_sha256="same")
    changed = deepcopy(sample)
    changed[field] = {} if field == "modes" else "different"
    with pytest.raises(RuntimeError):
        ann_pair._summarize([sample, changed])


def test_reports_discard_raw_synthetic_ids():
    sample = dict(modes={"dense": {"rankings": [["a"]]}}, usearch="v1", targets_sha256="same")
    trials = [deepcopy(sample) for _ in range(3)]
    ann_pair._summarize(trials)
    for trial in trials:
        assert "rankings" not in trial["modes"]["dense"]
        assert trial["modes"]["dense"]["vs_previous_exact"]["overlap"] == 1


def test_worker_uses_requested_engine(tmp_path):
    pytest.importorskip("usearch")
    from benchmarks import scale

    root = tmp_path / "fixture"
    folder = tmp_path / "scratch"
    folder.mkdir()
    scale.build(root, 211, 32)
    scale._copy(root, folder)
    options = dict(folder=str(folder), rows=211, dim=32, calls=4)
    for engine, count in (("exact", 0), ("usearch", 10)):
        options["group_by"] = "document" if engine == "exact" else "evidence"
        result = ann_pair._run(ann_pair._ROOT / "src", engine, options, 1)
        assert result["version"] == scale.__version__
        assert result["engine"] == engine
        assert result["graph_queries"] == count
        for mode in result["modes"].values():
            assert len(mode["rankings"]) == 4
