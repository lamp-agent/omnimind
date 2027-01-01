import json
import os

import pytest

from benchmarks import rerank_latency as trial


def test_real_catalog_with_paired_inference_counter(tmp_path, monkeypatch):
    class Model:
        generation = "demo"

        def score(self, query, docs):
            assert os.environ["OMNIMIND_RERANK_THREADS"] == "1"
            return [0.25 for _ in docs]

    model = Model()
    monkeypatch.setenv("OMNIMIND_RERANK_THREADS", "3")
    monkeypatch.setattr(trial, "_rerank_profile", lambda directory: {"threads": 1})
    monkeypatch.setattr(trial.rerank, "_load_model", lambda path, tokens: model)
    result = trial.run(tmp_path)
    assert str(tmp_path) not in json.dumps(result)
    assert os.environ["OMNIMIND_RERANK_THREADS"] == "3"
    assert result["identical_responses"]
    for phase, before, after in [("repeat", 32, 0), ("same", 4, 1), ("revision", 1, 1)]:
        pair = result["phases"][phase]
        assert pair["off"]["calls"] == pair["on"]["calls"] == before
        assert pair["off"]["model_calls"] == before and pair["on"]["model_calls"] == after


def test_refuses_changed_outputs(tmp_path, monkeypatch):
    class Drift:
        generation = "demo"
        n = 0

        def score(self, query, docs):
            self.n += 1
            return [float(self.n)] * len(docs)

    model = Drift()
    monkeypatch.setattr(trial, "_rerank_profile", lambda directory: {})
    monkeypatch.setattr(trial.rerank, "_load_model", lambda path, tokens: model)
    with pytest.raises(RuntimeError, match="Search results differ"):
        trial.run(tmp_path)
