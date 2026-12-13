"""No external dataset, model, network call or optional dependency needed."""

import hashlib
import io
import json
import math
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from benchmarks import vidore_data as data
from benchmarks import vidore_score as score


class Column(list):
    def to_pylist(self):
        return list(self)


class Rows(Column):
    def __getitem__(self, key):
        return Column(row[key] for row in self)


@pytest.fixture
def toy(monkeypatch):
    rows = {
        "queries": [
            {"query_id": 1, "language": "english", "query": "a", "answer": "never pass"},
            {"query_id": 2, "language": "english", "query": "b", "answer": "never pass"},
            {"query_id": 3, "language": "french", "query": "c", "answer": "never pass"},
        ],
        "corpus": [
            {"corpus_id": i, "markdown": f"page {i}", "doc_id": "never pass"} for i in (2, 10, 21)
        ],
        "qrels": [
            {"query_id": 1, "corpus_id": 10, "score": 2},
            {"query_id": 1, "corpus_id": 2, "score": 1},
            {"query_id": 2, "corpus_id": 21, "score": 1},
            {"query_id": 3, "corpus_id": 21, "score": 1},
        ],
    }

    def read_columns(data_dir, part, columns):
        return Rows({k: row[k] for k in columns} for row in rows[part])

    monkeypatch.setattr(data, "read_columns", read_columns)
    monkeypatch.setattr(score, "read_columns", read_columns)
    return rows


def test_inputs_omit_supervision_and_filter_by_language(toy):
    del toy["qrels"]
    pages, queries = data.load_inputs()
    assert len(pages) == 3
    assert all(set(p) == {"corpus_id", "markdown"} for p in pages)
    assert [q["query_id"] for q in queries] == [1, 2]
    assert all(set(q) == {"query_id", "language", "query"} for q in queries)
    assert len(data.load_inputs(languages=None)[1]) == 3
    with pytest.raises(ValueError, match="Languages"):
        data.load_inputs(languages="chinese")


def test_graded_gain_empty_results_and_macro_mean(toy):
    run = {1: [2, 10], "2": [], 3: [21]}
    report = score.evaluate(run, languages=None, require_complete=True)
    discount = 1.0 / math.log2(3)
    expected = (1 + 2 * discount) / (2 + discount)
    assert report["overall"]["ndcg_cut_10"] == pytest.approx((expected + 1) / 3)
    en = report["by_language"]["english"]
    assert en["num_queries"] == 2
    assert en["ndcg_cut_10"] == pytest.approx(expected / 2)
    assert en["ndcg_cut_1"] == 0.25
    assert en["recall_1"] == 0.25
    assert en["P_10"] == 0.1
    assert en["map_cut_10"] == 0.5
    assert report["by_language"]["french"]["ndcg_cut_10"] == 1
    assert report["coverage"] == {"pages": 3, "queries": 3, "submitted": 3, "nonempty": 2}


def test_cutoff_and_normalization():
    gold = {str(i): 1 for i in range(11)}
    ranking = [str(i) for i in range(11)]
    metrics = score.metrics_for_query(ranking, gold)
    assert metrics["ndcg_cut_10"] == 1
    assert metrics["recall_10"] == metrics["map_cut_10"] == 10 / 11
    assert score.metrics_for_query(ranking, {"10": 2})["ndcg_cut_10"] == 0


def test_trec_breaks_ties_by_descending_string_id(toy):
    run = {1: {10: 0.5, 2: 0.5, 21: 0.3}, 2: {21: 0.1}}
    assert score.evaluate(run) == score.evaluate({"1": ["2", "10", "21"], "2": [21]})


def test_missing_query_zero_or_rejected(toy):
    result = score.evaluate({1: [10, 2]})
    assert result["overall"]["ndcg_cut_10"] == 0.5
    assert result["coverage"]["submitted"] == 1
    with pytest.raises(ValueError, match="Expected 2"):
        score.evaluate({1: [10, 2]}, require_complete=True)


def test_optional_trec_cross_check_requires_dependency(toy, monkeypatch):
    monkeypatch.setitem(sys.modules, "pytrec_eval", None)
    with pytest.raises(RuntimeError, match="pytrec-eval-terrier"):
        score.evaluate({}, verify_trec=True)


def test_trec_cross_check_preserves_order_and_detects_disagreement(toy, monkeypatch):
    class Reference:
        def __init__(self, gold, metrics):
            self.metrics = metrics

        def evaluate(self, predictions):
            assert predictions == {"1": {"10": 10.0, "2": 9.0}, "2": {}}
            return {qid: dict.fromkeys(self.metrics, 0.0) for qid in predictions}

    monkeypatch.setitem(sys.modules, "pytrec_eval", SimpleNamespace(RelevanceEvaluator=Reference))
    with pytest.raises(ValueError, match="discrepancy"):
        score.evaluate({"1": [10, 2]}, verify_trec=True)


@pytest.mark.parametrize(
    "run",
    [
        {1: [2, "2"]},
        {1: [999]},
        {1: {2: float("nan")}},
        {1: {2: float("inf")}},
        {1: {2: True}},
        {1: {2: 1, "2": 2}},
        {1: [], "1": []},
        {3: []},
        {True: []},
        {1: [True]},
        {1: "21"},
        {1: None},
        {1: {2, 10}},
    ],
)
def test_invalid_rankings_fail(toy, run):
    with pytest.raises(ValueError):
        score.evaluate(run)


def test_duplicate_qrels_rejected(toy):
    toy["qrels"].append(toy["qrels"][0])
    with pytest.raises(ValueError, match="judgment"):
        score.evaluate({})


def test_cli_rejects_duplicate_json_keys(tmp_path, monkeypatch):
    run = tmp_path / "rankings.json"
    run.write_text('{"1":{"2":1,"2":2}}', encoding="utf-8")
    monkeypatch.setattr(sys, "argv", ["score", str(run)])
    with pytest.raises(ValueError, match="Duplicate JSON key"):
        score.main()


def test_cli_has_provenance_and_no_per_query_content(tmp_path, monkeypatch, toy, capsys):
    run = tmp_path / "rankings.json"
    run.write_bytes(b'{"1":[10,2],"2":[21]}')
    monkeypatch.setattr(sys, "argv", ["score", str(run)])
    score.main()
    report = json.loads(capsys.readouterr().out)
    assert report["dataset"] == "vidore/vidore_v3_hr"
    assert report["split"] == "test"
    assert report["revision"] == data.SPLITS["hr"]["revision"]
    assert report["run_sha256"] == hashlib.sha256(run.read_bytes()).hexdigest()
    assert report["overall"]["ndcg_cut_10"] == 1
    assert "rankings" not in report


def test_manifest_shards_are_pinned_in_order():
    assert sum(len(list(data.sources(Path("hr"), part))) for part in data.PARTS) == 3
    paths = list(data.sources(Path("finance_en"), "corpus"))
    assert len(paths) == 3
    for index, (path, url, size, digest) in enumerate(paths):
        assert path.name == f"test-{index:05}-of-00003.parquet"
        assert "/resolve/" + data.SPLITS["finance_en"]["revision"] + "/" in url
        assert path.name in url
        assert size > 0 and len(bytes.fromhex(digest)) == 32
    with pytest.raises(ValueError):
        list(data.sources(Path("other"), "corpus"))


def test_download_is_opt_in_and_verified_before_publish(tmp_path, monkeypatch):
    folder = tmp_path / "hr"
    target = folder / "queries.parquet"
    content = b"verified"
    calls = []

    def fetch(url, timeout):
        calls.append(url)
        return io.BytesIO(content)

    digest = hashlib.sha256(content).hexdigest()
    monkeypatch.setitem(data.SPLITS["hr"], "queries", (1, (len(content), digest)))
    monkeypatch.setattr(data.urllib.request, "urlopen", fetch)
    with pytest.raises(FileNotFoundError):
        data.prepare(folder, ["queries"])
    assert calls == []
    content = b"mismatch"
    with pytest.raises(ValueError, match="SHA-256"):
        data.prepare(folder, ["queries"], download=True)
    assert list(folder.iterdir()) == []
    content = b"verified"
    data.prepare(folder, ["queries"], download=True)
    assert target.read_bytes() == content
    assert data.verified_paths(folder, "queries") == [target]
    target.write_bytes(b"wrong")
    with pytest.raises(ValueError, match="SHA-256"):
        data.prepare(folder, ["queries"], download=True)
    assert len(calls) == 2
    assert target.read_bytes() == b"wrong"
