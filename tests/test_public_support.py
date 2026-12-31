"""Tiny fictional data only. No model files, network access or Arrow needed in CI."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import sys
from unittest.mock import patch

import pytest

from benchmarks import public_support as run
from benchmarks import public_support_data as data


def test_ranking_metrics_at_ten():
    scores = run._score(["n", "p", "n2", "p2"], {"p", "p2", "p3"})
    assert scores["hit@1"] == 0 and scores["hit@10"] == 1
    assert scores["mrr@10"] == 0.5
    assert scores["recall@10"] == 2 / 3
    ideal = 1 + 1 / math.log2(3) + 0.5
    assert scores["ndcg@10"] == pytest.approx((1 / math.log2(3) + 1 / math.log2(5)) / ideal)
    top_ten = [str(i) for i in range(10)]
    scores = run._score(top_ten, {*top_ten, "eleventh"})
    assert scores["ndcg@10"] == 1 and scores["recall@10"] == 10 / 11
    assert set(run._score([], {"p"}).values()) == {0}
    for ids, gold in [(["p", "p"], {"p"}), ([], set()), (top_ten + ["x"], {"x"})]:
        with pytest.raises(ValueError):
            run._score(ids, gold)


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    for k, v in dict(N_DOCS=5, N_QUERIES=3, N_PAIRS=4, SAMPLE_DOCS=3, SAMPLE_QUERIES=1).items():
        monkeypatch.setattr(data, k, v)
    rows = {
        data.CORPUS: [
            dict(_id=str(i), title=f"Private title {i}", text=topic)
            for i, topic in enumerate(
                ("orange pencil", "blue notebook", "yellow eraser", "red basket", "green chair")
            )
        ],
        data.QUERIES: [
            dict(_id="a", text="orange pencil"),
            dict(_id="b", text="eraser"),
            dict(_id="c", text="chair"),
        ],
    }
    files = {
        data.CORPUS: b"corpus",
        data.QUERIES: b"queries",
        data.QRELS: b"query-id\tcorpus-id\tscore\na\t0\t1\na\t1\t1\nb\t2\t1\nc\t4\t1\n",
    }
    for name, blob in files.items():
        (tmp_path / name).write_bytes(blob)
        monkeypatch.setitem(data.FILES, name, hashlib.sha256(blob).hexdigest())
    monkeypatch.setattr(data, "_parquet", lambda path, columns: rows[path.name])
    return tmp_path, rows


def test_fixed_panel_preserves_labels_and_ignores_row_order(tiny):
    directory, rows = tiny
    panel = data.load(directory)
    full = data.load(directory, "full", "sample")
    all_questions = data.load(directory, "full", "all")
    assert len(panel.questions) == 1 and len(panel.documents) == 3
    assert panel.relevant == full.relevant and panel.questions == full.questions
    assert full.documents == all_questions.documents
    assert set().union(*panel.relevant.values()) <= panel.documents.keys()
    assert len(all_questions.questions) == 3
    assert panel.manifest()["documents"] == 3
    for seq in rows.values():
        seq.reverse()
    assert data.load(directory).manifest() == panel.manifest()
    with pytest.raises(ValueError, match="full collection"):
        data.load(directory, "sample", "all")
    with pytest.raises(ValueError, match="Incomplete"):
        data._choose(
            set(all_questions.documents), all_questions.questions, {}, corpus="full", queries="all"
        )
    with pytest.raises(ValueError, match="Unexpected"):
        data._choose(
            set(all_questions.documents), {"1", "2", "3"}, {}, corpus="full", queries="all"
        )


def test_reject_changed_input_before_parsing(tiny, monkeypatch):
    directory, _ = tiny
    (directory / data.QRELS).write_bytes(b"qrels")
    monkeypatch.setattr(data, "_parquet", lambda *args: pytest.fail("unverified input"))
    with pytest.raises(ValueError, match="checksum"):
        run.evaluate(data=directory)
    assert not (directory / "indexes").exists()


def test_resume_real_catalog_and_aggregate_report(tiny, monkeypatch, capsys):
    directory, _ = tiny
    monkeypatch.setenv("OMNIMIND_ENCODER", "wemm")
    monkeypatch.setenv("OMNIMIND_HOME", str(directory / "existing"))
    opts = {"data": directory, "corpus": "full"}
    prepared = run.evaluate(**opts, index_only=True, max_new=2)
    assert prepared["index"]["new_documents"] == 2 and not prepared["index"]["complete"]
    assert "methods" not in prepared
    output = directory / "report.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "public_support",
            "--data",
            str(directory),
            "--corpus",
            "full",
            "--queries",
            "all",
            "--output",
            str(output),
        ],
    )
    run.main()
    result = json.loads(output.read_bytes())
    assert result["index"]["resumed_documents"] == 2 and result["index"]["new_documents"] == 3
    assert result["index"]["complete"] and result["panel"]["queries"] == 3
    assert result["access"] == {"denied_citation_reads": 2, "empty_out_of_scope_searches": 6}
    assert set(result["methods"]) == set(run.MODES)
    assert sum(result["paired_ndcg_at_10_wins"].values()) == 3
    for report in result["methods"].values():
        assert report["latency"]["calls"] == 3
        assert 0 <= report["ndcg@10"] <= 1
    for secret in ("Private title", "orange pencil", "yellow eraser", str(directory)):
        assert secret not in str(result)
    assert not (directory / "existing").exists()
    assert os.environ["OMNIMIND_ENCODER"] == "wemm"
    assert not capsys.readouterr().out
    again = run.evaluate(**opts, index_only=True)
    assert again["index"]["resumed_documents"] == 5 and again["index"]["new_documents"] == 0


def test_paired_resampling_preserves_query_pairs():
    assert run._paired([0.5, 0.5, 0.5]) == {
        "mean_delta": 0.5,
        "interval_95": [0.5, 0.5],
        "resamples": 10000,
    }
    sample = run._paired([1.0, -1.0, 0.0])
    assert sample == run._paired([1.0, -1.0, 0.0]) and sample["mean_delta"] == 0.0
    assert sample["interval_95"][0] < 0 < sample["interval_95"][1]
    with pytest.raises(ValueError, match="cache"):
        run.evaluate(cache_mb=65537)


def test_bad_checkpoint_must_not_be_repaired(tiny):
    directory, _ = tiny
    opts = {"data": directory, "index_only": True, "max_new": 1}
    run.evaluate(**opts)
    target = directory / "indexes" / "sample-local"
    with sqlite3.connect(target / "catalog" / "catalog.sqlite3") as db:
        db.execute("UPDATE documents SET source='changed'")
    db.close()
    with pytest.raises(ValueError, match="unexpected posts"):
        run.evaluate(**opts)
    (target / "profile.json").write_text("{}", encoding="utf8")
    with pytest.raises(ValueError, match="configuration changed"):
        run.evaluate(**opts)
    (target / "profile.json").unlink()
    with pytest.raises(ValueError, match="unrecognized"):
        run.evaluate(**opts)


def test_no_remote_encoder_or_ambient_models(tmp_path):
    with patch.dict(
        os.environ, {"OMNIMIND_ANSWER_URL": "unused", "OMNIMIND_LAMP_CONFIG": "unused"}
    ):
        cfg = run._configuration("gemma", tmp_path, "cpu", "float32")
        assert cfg["HF_HUB_OFFLINE"] == "1" and cfg["TRANSFORMERS_OFFLINE"] == "1"
        assert "OMNIMIND_ANSWER_URL" not in cfg and "OMNIMIND_LAMP_CONFIG" not in cfg
    for mode, path in (("local", tmp_path), ("gemma", None), ("wemm", None)):
        with pytest.raises(ValueError):
            run._configuration(mode, path, "cpu", "float32")
    with pytest.raises(ValueError, match="max-new"):
        run.evaluate(data=tmp_path, max_new=1)


def test_reject_wrong_grant_or_reopened_citation():
    class WrongOwner:
        def search(self, *_, **kwargs):
            return [
                dict(
                    document_id="doc",
                    id="id",
                    version=1,
                    is_current=True,
                    collection="tex",
                    source="source",
                    text="text",
                )
            ]

        def evidence(self, *_):
            return dict(
                document_id="doc",
                id="id",
                version=1,
                is_current=True,
                source="source",
                text="changed",
            )

    with pytest.raises(RuntimeError, match="unauthorized"):
        run._rank(WrongOwner(), {}, "title", "lexical")
    with pytest.raises(RuntimeError, match="first citation"):
        run._rank(WrongOwner(), {"doc": "source"}, "title", "lexical")
