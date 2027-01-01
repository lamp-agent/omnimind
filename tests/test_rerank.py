"""Ranking constraints plus a small, opt-in CPU test against real multilingual weights."""

import copy
import os

import numpy as np
import pytest

import omnimind.rerank as rr


def _hit(i, text, score):
    return {
        "id": str(i),
        "text": text,
        "title": "",
        "score": score,
        "scores": {"dense": score},
    }


def test_disabled_and_media_only(monkeypatch):
    hits = [_hit(i, str(i), 1 / i) for i in range(1, 4)]
    monkeypatch.delenv("OMNIMIND_RERANK_MODEL", raising=False)
    assert rr.rerank("test", hits) is hits
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "/missing-model")
    assert rr.rerank(" ", hits) is hits
    media = [_hit("a", "  ", 1.0), _hit("b", "a single caption", 0.9)]
    assert rr.rerank("test", media) is media


def test_missing_model_explicit_failure(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))
    hits = [_hit(i, str(i), 1 / i) for i in [1, 2]]
    with pytest.raises(RuntimeError, match="model.onnx"):
        rr.rerank("test", hits)


def test_multimodal_pinning_and_bounded_prefix(monkeypatch, tmp_path):
    monkeypatch.delenv("OMNIMIND_RERANK_BUDGET", raising=False)
    hits = [_hit(i, f"doc {i}", 1 - i / 100) for i in range(30)]
    hits[1].update(text="", modality="video")
    hits[5].update(text=None, modality="audio")
    snapshot = copy.deepcopy(hits)
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))

    class Model:
        def score(self, query, docs):
            assert len(docs) == 22 and docs[0] == "doc 0" and docs[-1] == "doc 23"
            return [100 if d == "doc 23" else -100 for d in docs]

    monkeypatch.setattr(rr, "_load_model", lambda path, tokens: Model())
    ranked = rr.rerank("test", hits)
    assert hits == snapshot
    assert ranked[0]["id"] == "23"
    assert ranked[0]["scores"]["cross_encoder"] == 100
    assert ranked[0]["scores"]["prior"] == snapshot[23]["score"]
    assert ranked[1] is hits[1] and ranked[5] is hits[5]
    assert ranked[24:] == hits[24:]
    assert sorted(r["id"] for r in ranked) == sorted(r["id"] for r in hits)
    scores = [r["score"] for r in ranked]
    assert scores == sorted(scores, reverse=True)


def test_invalid_score_shape():
    class Tokenizer:
        def encode(self, query, doc):
            return type("Fixture", (), {"ids": [1], "attention_mask": [1]})

    class BadOutput:
        def run(self, _, values):
            return [np.array([[1, 0]])]

    model = rr._CrossEncoder.__new__(rr._CrossEncoder)
    model.session = BadOutput()
    model.tokenizer = Tokenizer()
    model.pad = 0
    model.names = {"input_ids", "attention_mask"}
    with pytest.raises(RuntimeError, match="one finite"):
        model.score("a", ["b"])


@pytest.mark.skipif(
    not os.getenv("OMNIMIND_RERANK_MODEL"), reason="Requires local ONNX reranker weights"
)
@pytest.mark.parametrize(
    "query,negative,answer",
    [
        ("法国的首都是哪里？", "法国与德国相邻，德国的首都是柏林。", "法国的首都是巴黎。"),
        (
            "北京到上海的高铁大约需要多长时间？",
            "高铁让北京到上海之间的出行更加方便。",
            "从北京南站搭乘复兴号高铁到上海虹桥站，大约需要四小时半。",
        ),
        (
            "What is the boiling point of water at sea level?",
            "The boiling point of water depends on pressure.",
            "At sea level, water boils at 100 degrees Celsius.",
        ),
        (
            "How many minutes are there in an hour?",
            "Minutes and hours are both units of time.",
            "One hour consists of 60 minutes.",
        ),
    ],
)
def test_real_multilingual_pairs(query, negative, answer):
    ranked = rr.rerank(query, [_hit(0, negative, 0.55), _hit(1, answer, 0.5)])
    assert [hit["id"] for hit in ranked] == ["1", "0"]
    assert ranked[0]["scores"]["cross_encoder"] > ranked[1]["scores"]["cross_encoder"]


@pytest.mark.skipif(
    not os.getenv("OMNIMIND_RERANK_MODEL"), reason="Requires local ONNX reranker weights"
)
def test_knowledge_base_reranks_only_text_hybrid(tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    kb = KnowledgeBase(tmp_path / "index")
    who = Principal("test", frozenset({"demo"}), True)
    for i, text in enumerate(["法国与德国相邻，德国的首都是柏林。", "法国的首都是巴黎。"]):
        doc = tmp_path / f"{i}.txt"
        doc.write_text(text, encoding="utf-8")
        kb.ingest(who, doc, "demo")
    query = "法国的首都是哪里？"
    hits = kb.search(who, query)
    assert hits[0]["title"] == "1.txt"
    assert "cross_encoder" in hits[0]["scores"]
    for mode in ("lexical", "dense"):
        result = kb.search(who, query, mode=mode)
        assert result and all("cross_encoder" not in h["scores"] for h in result)
    similar = kb.search(who, query, evidence_id=hits[0]["id"])
    assert similar and all("cross_encoder" not in h["scores"] for h in similar)


def test_compact_prefix_includes_empty_slots_and_preserves_the_tail(monkeypatch, tmp_path):
    seen = []

    class Model:
        def score(self, query, docs):
            seen.extend(docs)
            return list(map(float, range(len(docs))))

    def load(directory, tokens):
        assert directory == tmp_path.resolve()
        assert tokens == 192
        return Model()

    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_RERANK_BUDGET", "compact")
    monkeypatch.setattr(rr, "_load_model", load)
    hits = [_hit(i, f"item {i}", 1 - i / 100) for i in range(27)]
    hits[4]["text"] = ""
    ranked = rr.rerank("test", hits)
    assert seen == [f"item {i}" for i in range(12) if i != 4]
    assert ranked[4] is hits[4]
    assert ranked[12:] == hits[12:]
    scores = [hit["score"] for hit in ranked]
    assert scores == sorted(scores, reverse=True)


def test_bad_budget_fails_before_loading_weights(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_RERANK_BUDGET", "fastest")
    with pytest.raises(RuntimeError, match="RERANK_BUDGET"):
        rr.rerank("test", [_hit(1, "first", 1.0), _hit(2, "second", 0.5)])


# The installed tokenizer should use the selected query + passage budget, including delimiters.
@pytest.mark.skipif(
    not os.getenv("OMNIMIND_RERANK_MODEL"), reason="Requires local ONNX reranker weights"
)
def test_real_budget_switch_reloads_the_tokenizer_and_scores(monkeypatch):
    from pathlib import Path

    directory = Path(os.environ["OMNIMIND_RERANK_MODEL"]).resolve()
    hits = [_hit(i, ("long evidence " * 250) + str(i), 1 - i / 10) for i in range(2)]
    generations = set()
    for budget, limit in (("full", 384), ("compact", 192)):
        monkeypatch.setenv("OMNIMIND_RERANK_BUDGET", budget)
        ranked = rr.rerank("evidence", hits)
        model = rr._load_model(directory, limit)
        generations.add(model.generation)
        assert len(model.tokenizer.encode("evidence", hits[0]["text"]).ids) == limit
        assert all("cross_encoder" in hit["scores"] for hit in ranked)
    assert len(generations) == 2
