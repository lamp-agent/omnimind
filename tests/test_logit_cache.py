"""A cached logit is reusable only for the same ordered scorer input."""

import math
from dataclasses import replace

import pytest

from omnimind import rerank as rr
from omnimind.types import Principal

READER = Principal("tenant", frozenset({"manuals"}), subject="person")
HITS = [
    dict(id="a", document_id="one", version=1, title="Alpha", text="private body", score=0.8),
    dict(id="b", document_id="two", version=1, title="Beta", text="other text", score=0.7),
]


class Model:
    generation = "first"
    calls = 0

    def score(self, query, docs):
        self.calls += 1
        if query == "failure":
            raise ValueError
        if query == "invalid":
            return [math.nan, 0.0]
        if query == "short":
            return [0.0]
        return [0.0, 0.0]


@pytest.fixture
def case(monkeypatch, tmp_path):
    model = Model()
    monkeypatch.setenv("OMNIMIND_RERANK_CACHE_ENTRIES", "2")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))
    monkeypatch.setattr(rr, "_load_model", lambda path, tokens: model)
    cache = rr.LogitCache(20)
    scorer = cache.scorer(READER, None, None, False)

    def search(query="private question", hits=HITS, score=scorer):
        return rr.rerank(query, hits, scorer=score)

    return model, cache, search


@pytest.mark.parametrize("value", ["-1", "", "1.5", "4097", "0x20", "２０"])
def test_capacity_is_bounded(value, monkeypatch):
    monkeypatch.setenv("OMNIMIND_RERANK_CACHE_ENTRIES", value)
    with pytest.raises(ValueError, match="OMNIMIND_RERANK_CACHE_ENTRIES"):
        rr.LogitCache(300)


def test_lru_with_absolute_expiry(case, monkeypatch):
    model, cache, search = case
    now = 100.0
    monkeypatch.setattr(rr, "monotonic", lambda: now)
    search("a")
    search("b")
    now += 19.5
    search("a")
    search("c")
    search("a")
    assert len(cache._entries) == 2 and model.calls == 3
    search("b")
    assert model.calls == 4
    now += 0.5
    search("a")
    assert model.calls == 5
    assert cache.scorer(object(), None, None, False) is None
    assert rr.LogitCache(0).scorer(READER, None, None, False) is None


def test_each_scope_and_library_has_its_own_scores(case, monkeypatch):
    model, _, search = case
    monkeypatch.setenv("OMNIMIND_RERANK_CACHE_ENTRIES", "20")
    for i in range(2):
        cache = rr.LogitCache(20)
        for j, args in enumerate(
            [
                (READER, None, None, False),
                (replace(READER, tenant="other"), None, None, False),
                (replace(READER, subject="reader"), None, None, False),
                (replace(READER, collections=frozenset({"*"})), None, None, False),
                (replace(READER, write=True), None, None, False),
                (READER, "manuals", None, False),
                (READER, None, ["text"], False),
                (READER, None, None, True),
            ],
            1,
        ):
            for _ in range(2):
                search(score=cache.scorer(*args))
            assert model.calls == i * 8 + j


@pytest.mark.parametrize(
    ("field", "value"),
    [("id", "z"), ("document_id", "new"), ("version", 2), ("title", "new"), ("text", "new")],
)
def test_candidate_input_and_order(case, field, value):
    model, _, search = case
    search()
    search(hits=[HITS[0], dict(HITS[1], **{field: value})])
    assert model.calls == 2
    search(hits=HITS[::-1])
    assert model.calls == 3
    search("Private question", hits=HITS[::-1])
    assert model.calls == 4


def test_always_fuse_fresh_priors_and_reset_after_model_reload(case):
    model, cache, search = case
    before = search()
    before[0]["scores"]["cross_encoder"] = 999
    after = search(hits=[dict(HITS[0], score=0.79), HITS[1]])
    assert after[0]["score"] != before[0]["score"]
    assert after[0]["scores"]["prior"] == 0.79
    assert after[0]["scores"]["cross_encoder"] == 0
    assert model.calls == 1
    ((key, (_, scores)),) = cache._entries.items()
    assert isinstance(key, bytes) and len(key) == 32
    assert scores == (0.0, 0.0) and "private" not in repr(cache._entries)
    model.generation = "second"
    search()
    assert model.calls == 2


@pytest.mark.parametrize("query", ["failure", "invalid", "short"])
def test_error_never_becomes_a_hit(case, query):
    model, cache, search = case
    for _ in range(2):
        with pytest.raises(RuntimeError, match="Local text reranking failed"):
            search(query)
    assert not cache._entries and model.calls == 2


def test_budget_switch_invalidates_an_otherwise_identical_small_batch(tmp_path, monkeypatch):
    calls = []

    class BudgetModel(Model):
        def __init__(self, path, tokens):
            self.generation = f"budget-{tokens}"
            self.tokens = tokens

        def score(self, query, docs):
            calls.append(self.tokens)
            return super().score(query, docs)

    monkeypatch.setenv("OMNIMIND_RERANK_CACHE_ENTRIES", "8")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", str(tmp_path))
    monkeypatch.delenv("OMNIMIND_RERANK_BUDGET", raising=False)
    monkeypatch.setattr(rr, "_CrossEncoder", BudgetModel)
    cache = rr.LogitCache(60)
    scorer = cache.scorer(READER, None, None, False)
    hits = [dict(id=str(i), document_id="doc", version=1, text="sample", score=1.0) for i in (1, 2)]
    rr._load_model.cache_clear()
    try:
        for name in (None, "full", "compact", "compact"):
            if name:
                monkeypatch.setenv("OMNIMIND_RERANK_BUDGET", name)
            rr.rerank("request", hits, scorer=scorer)
        assert calls == [384, 192]
    finally:
        rr._load_model.cache_clear()
