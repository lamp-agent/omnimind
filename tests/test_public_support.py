"""Tiny fictional data only. No model files, network access or Arrow needed in CI."""

from __future__ import annotations

import hashlib
import json
import math
import os
import sqlite3
import sys
from unittest.mock import patch

import numpy as np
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


def test_original_slots_charge_for_repeats_without_extra_gain():
    stats = run._score(["other", "other", "yes", "yes", "second"], {"yes", "second"}, slots=True)
    assert stats["hit@1"] == 0 and stats["hit@10"] == 1
    assert stats["recall@10"] == 1 and stats["mrr@10"] == 1 / 3
    assert stats["ndcg@10"] == (1 / 2 + 1 / math.log2(6)) / (1 + 1 / math.log2(3))
    assert run._score(["yes"] * 10, {"yes", "second"}, slots=True)["recall@10"] == 0.5


def test_views_compare_the_same_queries_via_read_only_http_and_guard_positions(tiny, monkeypatch):
    from benchmarks import public_views as views

    root, _ = tiny
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(root / "never-read"))
    opts = dict(data=root, corpus="full", queries="all")
    control = run.evaluate(**opts)
    measured = run.evaluate(**opts, compare_views=True)
    assert os.getenv("OMNIMIND_ACCESS_FILE") == str(root / "never-read")
    assert measured["rankings_sha256"]["document_10"] == control["rankings_sha256"]["hybrid"]
    assert set(measured["methods"]) == set(measured["views"]) == set(views.VIEWS)
    for view in views.VIEWS:
        assert measured["methods"][view]["latency"]["calls"] == 3
        assert measured["methods"][view]["hit@5"] == 1
        detail = measured["views"][view]
        assert detail["citations_checked"] == 3
        assert detail["queries_with_repeats_at_10"] == 0
        assert detail["mean_response_bytes"] > 0
    assert len(measured["comparisons"]) == 5
    assert all(pair["changed_top_10_posts"] == 0 for pair in measured["comparisons"])
    for key in ("reader", "orange pencil", "blue notebook", "never-read", "Bearer"):
        assert key not in json.dumps(measured)
    with patch.object(views, "_validate", side_effect=RuntimeError("wrong page")):
        with pytest.raises(RuntimeError, match="wrong page"):
            run.evaluate(**opts, compare_views=True)
    assert os.getenv("OMNIMIND_ACCESS_FILE") == str(root / "never-read")


def test_view_order_and_window_defaults():
    from benchmarks import public_views as views

    assert views._request("evidence_10", "x")[0] == {"query": "x", "collection": "tex"}
    assert views._request("evidence_20", "x")[0] == {
        "query": "x",
        "collection": "tex",
        "mode": "hybrid",
        "limit": 20,
    }
    for position in zip(*views._ORDER, strict=True):
        assert sorted(position) == list(range(4))
    assert (
        len({(a, b) for order in views._ORDER for a, b in zip(order, order[1:], strict=False)})
        == 12
    )


def test_repeated_post_is_valid_only_in_distinct_evidence_slots():
    from benchmarks import public_views as views

    base = dict(
        id="e1",
        document_id="d",
        source="post",
        version=1,
        collection="tex",
        is_current=True,
        scores={},
    )
    hits = [base, dict(base, id="e2")]
    allowed = {"d": "post"}
    model = views._request("evidence_20", "x")[1]
    assert views._validate(hits, allowed, model) == ["post", "post"]
    with pytest.raises(RuntimeError, match="Repeated post"):
        views._validate(hits, allowed, views._request("document_20", "x")[1])
    with pytest.raises(RuntimeError, match="repeated evidence"):
        views._validate([base, base], allowed, model)
    for fields in (
        {"version": 2},
        {"is_current": False},
        {"document_id": "hidden"},
        {"collection": "outside"},
        {"source": "unexpected"},
    ):
        with pytest.raises(RuntimeError, match="Unexpected catalog"):
            views._validate([dict(base, **fields)], allowed, model)


def test_view_comparison_excludes_other_protocols(tmp_path):
    for key in (
        "check_data",
        "index_only",
        "compare_repeats",
        "compare_channels",
        "compare_fts",
        "compare_rerank",
        "rerank_budget",
    ):
        with pytest.raises(ValueError):
            run.evaluate(data=tmp_path, compare_views=True, **{key: True})
    assert not list(tmp_path.iterdir())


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
    assert set(result["rankings_sha256"]) == set(run.MODES)
    assert all(len(value) == 64 for value in result["rankings_sha256"].values())
    assert sum(result["paired_ndcg_at_10_wins"].values()) == 3
    assert result["paired_hit_changes"]["baseline"] == "lexical"
    assert result["paired_hit_changes"]["comparison"] == "hybrid"
    assert result["hybrid_minus_lexical_ms"]["resamples"] == 10000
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


def test_paired_hit_changes_count_questions_and_resample_individual_durations():
    hit = run._score(["p"], {"p"})
    second = run._score(["n", "p"], {"p"})
    miss = run._score([], {"p"})
    scores = {
        "hybrid": [miss, hit, hit, second, miss, hit],
        "reranked": [hit, miss, second, hit, miss, hit],
    }
    times = {
        "hybrid": [ms * 10**6 for ms in (12, 4, 9, 13, 14, 5)],
        "reranked": [ms * 10**6 for ms in (5, 7, 20, 23, 14, 4)],
    }
    report = run._quality_report(scores, times, "hybrid", "reranked")
    assert report["paired_hit_changes"] == {
        "baseline": "hybrid",
        "comparison": "reranked",
        "hit@1": {"gained": 2, "lost": 2, "both_hit": 1, "both_missed": 1},
        "hit@10": {"gained": 1, "lost": 1, "both_hit": 3, "both_missed": 1},
    }
    assert report["reranked_minus_hybrid_ms"] == run._paired([-7, 3, 11, 10, 0, -1])
    assert report["paired_ndcg_at_10_wins"] == {"hybrid": 2, "reranked": 2, "tie": 2}
    times["reranked"].pop()
    with pytest.raises(RuntimeError, match="Missing score or duration"):
        run._quality_report(scores, times, "hybrid", "reranked")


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


@pytest.mark.parametrize("budget", [None, "full", "compact"])
def test_paired_reranker_uses_the_same_catalog_and_balances_order(tiny, monkeypatch, budget):
    from omnimind import rerank

    directory, rows = tiny
    # Leave two or more lexical candidates even for the single-word queries.
    rows[data.CORPUS][3]["text"] = "red basket with an orange pencil, eraser and chair"
    order = []
    original = run._rank

    def record(*args, **kw):
        order.append(kw["reranked"])
        ids, _ = original(*args, **kw)
        if len(order) <= 2:
            return ids, 999_000_000  # Both warmups must stay out of the latency summaries.
        return ids, 7_000_000 if kw["reranked"] else 2_000_000

    class Stub:
        def score(self, query, documents):
            assert 2 <= len(documents) <= 5
            assert os.environ["OMNIMIND_RERANK_THREADS"] == "1"
            assert os.environ["OMNIMIND_RERANK_BUDGET"] == (budget or "full")
            return [-15.0] + [10.0] * (len(documents) - 1)

    monkeypatch.setattr(run, "_rerank_profile", lambda p: {"threads": 1})
    monkeypatch.setattr(run, "_rank", record)
    monkeypatch.setattr(rerank, "_load_model", lambda p, tokens: Stub())
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "must-not-be-used")
    monkeypatch.setenv("OMNIMIND_RERANK_BUDGET", "not-the-budget")
    opts = dict(
        data=directory,
        corpus="full",
        queries="all",
        compare_rerank=directory / "rerank",
        rerank_budget=budget,
    )
    report = run.evaluate(**opts)
    assert report["protocol"] == "omnimind-beir-tex-rerank-v1"
    assert os.environ["OMNIMIND_RERANK_BUDGET"] == "not-the-budget"
    assert report["reranker"] == {
        "device": "cpu",
        "threads": 1,
        "budget": budget or "full",
        "max_candidates": 12 if budget == "compact" else 24,
        "max_pair_tokens": 192 if budget == "compact" else 384,
    }
    assert report["warmup_per_method"] == 1
    assert order == [False, True, False, True, True, False, False, True]
    assert report["reranked_minus_hybrid_ms"] == run._paired([5, 5, 5])
    assert report["methods"]["reranked"]["latency"] == {"calls": 3, "p50_ms": 7, "p95_ms": 7}
    assert report["pairs_with_cross_encoder_scores"] == 3
    assert report["empty_out_of_scope_reranked_searches"] == 2
    assert sum(report["paired_ndcg_at_10_wins"].values()) == 3
    assert report["changed_top_ten"] == 3
    with monkeypatch.context() as regular:
        regular.setattr(run, "_rank", original)
        standard = run.evaluate(data=directory, corpus="full", queries="all")
    digests = report["rankings_sha256"]
    assert set(digests) == {"hybrid", "reranked"}
    assert digests["hybrid"] == standard["rankings_sha256"]["hybrid"]
    assert digests["hybrid"] != digests["reranked"]
    assert report["reranked_minus_hybrid_ndcg_at_10"]["mean_delta"] < 0
    assert os.environ["OMNIMIND_RERANK_MODEL"] == "must-not-be-used"
    assert str(directory) not in json.dumps(report)
    monkeypatch.setattr(rerank, "rerank", lambda q, h, **_: h)
    with pytest.raises(RuntimeError, match="cross-encoder scores"):
        run.evaluate(**opts)


def test_bad_reranking_profile_refused_before_opening_any_index(tmp_path):
    with pytest.raises(ValueError, match="--rerank-budget"):
        run.evaluate(data=tmp_path, rerank_budget="full")
    with pytest.raises(ValueError, match="--rerank-budget"):
        run.evaluate(data=tmp_path, compare_rerank=tmp_path, rerank_budget="invalid")
    model = tmp_path / "rerank"
    model.mkdir()
    (model / "tokenizer.json").write_text("{}")
    with pytest.raises(ValueError, match="Reranker checksum"):
        run.evaluate(data=tmp_path, compare_rerank=model)
    with pytest.raises(ValueError, match="requires scored queries"):
        run.evaluate(data=tmp_path, index_only=True, compare_rerank=model)
    assert not (tmp_path / "indexes").exists()


def test_fts_comparison_times_both_arms_and_rejects_score_drift(tiny, monkeypatch):
    from omnimind import retrieval

    directory, _ = tiny
    original = retrieval._lexical
    calls = []

    def track(*args, window=True):
        calls.append(window)
        return original(*args, window=window)

    monkeypatch.setattr(retrieval, "_lexical", track)
    opts = dict(data=directory, corpus="full", queries="all", compare_fts=True)
    report = run.evaluate(**opts)
    assert report["protocol"] == "omnimind-beir-tex-fts-v1"
    assert report["warmup_per_mode_and_plan"] == 1
    # Two modes per question, AB followed by BA. Four warm-up calls precede these.
    assert calls[-16:] == [False, True] * 4 + [True, False] * 2 + [False, True] * 2
    for mode in ("lexical", "hybrid"):
        result = report["paired_search"][mode]
        assert result["equal_rankings"] == 3 and result["equal_hits"] >= 3
        for measure in ("cpu", "wall"):
            for arm in ("join_first", "score_first"):
                assert result[measure][arm]["calls"] == 3
            assert result[measure]["score_first_minus_join_first_ms"]["resamples"] == 10000
    assert "Private title" not in json.dumps(report) and str(directory) not in json.dumps(report)

    def drift(*args, **kwargs):
        result = track(*args, **kwargs)
        if calls[-1] and result:
            result[next(iter(result))] *= 2
        return result

    monkeypatch.setattr(retrieval, "_lexical", drift)
    with pytest.raises(RuntimeError, match="different ordered evidence"):
        run.evaluate(**opts)


def test_fts_comparison_rejects_conflicting_modes(tmp_path):
    for options in ({"compare_rerank": tmp_path}, {"index_only": True}, {"check_data": True}):
        with pytest.raises(ValueError, match="FTS comparison"):
            run.evaluate(data=tmp_path, compare_fts=True, **options)
    assert not (tmp_path / "indexes").exists()


def test_channel_comparison_alternates_both_arms_and_rejects_drift(tiny, monkeypatch):
    from omnimind._embeddings.local import LocalEncoder

    directory, _ = tiny
    opts = dict(data=directory, corpus="full", queries="all", compare_channels=True)
    report = run.evaluate(**opts)
    assert report["protocol"] == "omnimind-beir-tex-channels-v1"
    for mode in ("dense", "hybrid"):
        result = report["paired_search"][mode]
        # The orange pencil query requests a visual channel. Warm-ups do not count.
        assert result["text_only_queries"] == 2
        assert result["equal_rankings"] == 3 and result["equal_hits"] >= 3
        for measure in ("cpu", "wall"):
            for arm in ("full", "selected"):
                assert result[measure][arm]["calls"] == 3
            assert result[measure]["selected_minus_full_ms"]["resamples"] == 10000
    assert "Private title" not in json.dumps(report) and str(directory) not in json.dumps(report)

    original = LocalEncoder.similarities

    def drift(rows, probes):
        return original(rows, probes) / 2

    monkeypatch.setattr(LocalEncoder, "similarities", staticmethod(drift))
    with pytest.raises(RuntimeError, match="different ordered evidence"):
        run.evaluate(**opts)


def test_channel_comparison_rejects_conflicting_modes(tmp_path):
    for options in (
        {"compare_rerank": tmp_path},
        {"index_only": True},
        {"check_data": True},
        {"compare_fts": True},
    ):
        with pytest.raises(ValueError, match="Channel comparison"):
            run.evaluate(data=tmp_path, compare_channels=True, **options)
    assert not (tmp_path / "indexes").exists()


def test_repeat_pairs_prime_each_question_and_check_real_hits(tiny, monkeypatch):
    from omnimind.candidate_cache import CandidateCache

    data, _ = tiny
    options = dict(data=data, corpus="full", queries="all", compare_repeats=True)
    monkeypatch.setenv("OMNIMIND_CANDIDATE_CACHE_ENTRIES", "19")
    report = run.evaluate(**options)
    assert report["protocol"] == "omnimind-beir-tex-repeats-v1"
    assert report["query_cache_mib"] == 0
    assert report["candidate_cache_entries"] == report["priming_calls_per_pair"] == 1
    for mode in ("lexical", "hybrid", "dense"):
        section = report["paired_search"][mode]
        assert section["equal_rankings"] == 3
        assert section["query_encoder_calls_per_timed_search"] == int(mode != "lexical")
        for measure in ("wall", "cpu"):
            assert section[measure]["rescan"]["calls"] == section[measure]["reuse"]["calls"] == 3
            assert len(section[measure]["reuse_minus_rescan_ms"]["interval_95"]) == 2
    assert str(data) not in json.dumps(report) and "Private title" not in json.dumps(report)
    monkeypatch.setattr(CandidateCache, "read", lambda self, key, collect: collect())
    with pytest.raises(RuntimeError, match="missed its primed"):
        run.evaluate(**options)


def test_repeat_comparison_rejects_conflicting_modes(tmp_path):
    for options in (
        {"compare_rerank": tmp_path},
        {"index_only": True},
        {"check_data": True},
        {"compare_fts": True},
        {"compare_channels": True},
    ):
        with pytest.raises(ValueError, match="Repeat comparison"):
            run.evaluate(data=tmp_path, compare_repeats=True, **options)
    assert not (tmp_path / "indexes").exists()


@pytest.mark.parametrize(
    ("device", "dtype", "budget"), [("cpu", "float32", "full"), ("cuda", "bfloat16", "compact")]
)
def test_gemma_pairs_reuse_the_verified_index_and_isolate_caches(
    tiny, monkeypatch, device, dtype, budget
):
    from omnimind import gemma, rerank
    from omnimind.query_cache import QueryCache

    directory, _ = tiny
    model = directory / "gemma"
    model.mkdir()
    for name in gemma._SNAPSHOT:
        (model / name).write_bytes(b"fixture")
    # Exercise the native configuration and caches. Neither model performs inference.
    encoded = []

    def vectors(self, segments):
        assert self._device == device and self._precision == dtype
        encoded.append(len(segments))
        return np.ones((len(segments), gemma.DIMENSION), dtype=np.float32)

    class Scorer:
        def score(self, query, documents):
            assert os.environ["OMNIMIND_RERANK_BUDGET"] == budget
            assert os.environ["OMNIMIND_RERANK_THREADS"] == "1"
            return list(range(len(documents)))

    monkeypatch.setattr(gemma.GemmaEncoder, "encode", vectors)
    monkeypatch.setattr(run, "_rerank_profile", lambda p: {"threads": 1})
    monkeypatch.setattr(rerank, "_load_model", lambda p, tokens: Scorer())
    for name in ("QUERY_CACHE_MB", "CANDIDATE_CACHE_ENTRIES", "RERANK_CACHE_ENTRIES"):
        monkeypatch.setenv(f"OMNIMIND_{name}", "13")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "ignored")
    monkeypatch.setenv("OMNIMIND_QUERY_BATCH_MS", "6")
    options = dict(
        data=directory,
        corpus="full",
        queries="all",
        encoder="gemma",
        gemma_path=model,
        device=device,
        dtype=dtype,
    )
    index = run.evaluate(**options, index_only=True)
    assert index["index"]["new_documents"] == 5
    original = run._rank
    calls = []

    def track(kb, allowed, question, mode, **kwargs):
        before = len(encoded)
        result = original(kb, allowed, question, mode, **kwargs)
        calls.append((mode, len(encoded) - before))
        return result

    monkeypatch.setattr(run, "_rank", track)
    ranked = run.evaluate(**options, compare_rerank=directory / "reranker", rerank_budget=budget)
    assert ranked["reranker"]["budget"] == budget and ranked["reranker"]["device"] == "cpu"
    assert ranked["query_cache_mib"] == ranked["candidate_cache_entries"] == 0
    assert ranked["pairs_with_cross_encoder_scores"] == 3
    assert calls == [("hybrid", 1)] * 8

    calls.clear()
    repeated = run.evaluate(**options, compare_repeats=True)
    assert repeated["query_cache_mib"] == 4 and repeated["candidate_cache_entries"] == 1
    assert len(calls) == 4 * 3 * 3  # Warm-up plus three queries, three modes and three searches.
    for i in range(0, len(calls), 3):
        mode = calls[i][0]
        assert calls[i : i + 3] == [(mode, int(mode != "lexical")), (mode, 0), (mode, 0)]
        section = repeated["paired_search"][mode]
        assert (
            section["equal_rankings"] == 3 and section["query_encoder_calls_per_timed_search"] == 0
        )
    for report in (ranked, repeated):
        assert report["encoder"] == index["encoder"] and report["device"] == device
        assert report["panel"] == index["panel"] and report["index"]["resumed_documents"] == 5
        assert report["rerank_cache_entries"] == 0
        assert str(directory) not in json.dumps(report)

    monkeypatch.setattr(QueryCache, "_store", lambda *args: None)
    with pytest.raises(RuntimeError, match="query encodes during a timed repeat"):
        run.evaluate(**options, compare_repeats=True)
