"""Exercise the panel and paired statistics without redistributing ESC-50."""

from __future__ import annotations

from dataclasses import replace

import pytest

from benchmarks import audio_queries as audio
from benchmarks.adapters import _key
from benchmarks.metrics import Query, Target


def _taxonomy():
    return [
        Query(
            _key(label),
            "text_to_audio",
            tuple(Target(str(32 * index + j)) for j in range(32)),
            text="the sound of " + label.replace("_", " "),
        )
        for index, (label, _, _) in enumerate(sorted(audio.SCENES))
    ]


def _report():
    return {
        "details": {"fingerprints": audio.FROZEN},
        "fingerprint": audio.FROZEN["full"],
        "index": {"segments": 1846},
        "system": {},
        "documents": 1600,
        "rank_unit": "document",
        "k": 10,
        "candidates": 50,
        "seed": 42,
        "trace": {
            "retrieval": {
                "hybrid": [
                    {
                        "id": q.key,
                        "group": q.group,
                        "top": [],
                        "scores": dict.fromkeys(audio.METRICS, 0.0),
                    }
                    for q in audio.probes(_taxonomy())
                ],
            }
        },
    }


def test_frozen_panels_cover_the_same_classes():
    taxonomy = _taxonomy()
    queries = audio.probes(taxonomy)
    assert queries[:50] == taxonomy
    assert len({q.key for q in queries}) == len({q.text for q in queries}) == 150
    assert {q.group for q in queries} == {"text_to_audio", "en", "zh"}
    assert all(q.media is None and q.facts is None for q in queries)
    assert {q.targets for q in queries[50:100]} == {q.targets for q in taxonomy}
    assert [q.targets for q in queries[50:100]] == [q.targets for q in queries[100:]]
    assert all(q.text.isascii() for q in queries[50:100])
    assert all(not q.text.isascii() for q in queries[100:])
    assert audio.fingerprints([], [], queries)["queries"] == audio.FROZEN["queries"]


def test_rejects_missing_class_and_mislabeled_files():
    taxonomy = _taxonomy()
    with pytest.raises(ValueError, match="50 ESC-50"):
        audio.probes(taxonomy[1:])
    taxonomy[0] = replace(taxonomy[0], targets=taxonomy[1].targets)
    with pytest.raises(ValueError, match="disjoint"):
        audio.probes(taxonomy)


def test_bootstrap_keeps_both_languages_of_each_class_together(monkeypatch):
    monkeypatch.setattr(audio, "SAMPLES", 100)
    a, b = _report(), _report()
    rows = a["trace"]["retrieval"]["hybrid"]
    # Each class has exactly one successful language. Resampling individual
    # prompts would incorrectly give a positive-width interval.
    for i in range(50):
        rows[50 + i]["scores"]["ndcg@k"] = float(i < 10)
        rows[100 + i]["scores"]["ndcg@k"] = float(i >= 10)
        rows[i]["scores"]["ndcg@k"] = 1.0  # old taxonomy excluded from primary
    rows.reverse()
    summary = audio.summary(a)
    assert "trace" not in summary
    assert summary["scores"]["natural"]["ndcg@k"] == 0.5
    assert summary["scores"]["en"]["ndcg@k"] == 0.2
    delta = audio.contrast(a, b)["candidate_minus_reference"]
    assert delta["natural"]["ndcg@k"] == {"delta": 0.5, "low": 0.5, "high": 0.5}
    assert delta["text_to_audio"]["ndcg@k"]["delta"] == 1.0


@pytest.mark.parametrize("key", ["fingerprint", "k", "candidates", "rank_unit", "seed"])
def test_comparison_rejects_mismatched_protocol(key):
    bad = _report()
    bad[key] = None
    with pytest.raises(ValueError, match="protocol"):
        audio.contrast(bad, _report())


def test_rejects_corrupt_trace():
    bad = _report()
    rows = bad["trace"]["retrieval"]["hybrid"]
    rows[0]["group"] = "en"
    with pytest.raises(ValueError, match="misplaced"):
        audio.summary(bad)
    rows[0] = rows[1]
    with pytest.raises(ValueError, match="complete"):
        audio.summary(bad)


def test_rank_changes_distinguish_reordering_from_replacement(monkeypatch):
    monkeypatch.setattr(audio, "SAMPLES", 10)
    a, b = _report(), _report()
    rows = a["trace"]["retrieval"]["hybrid"]
    baseline = b["trace"]["retrieval"]["hybrid"]
    rows[50]["top"] = [{"doc": "a"}, {"doc": "b"}]
    baseline[50]["top"] = list(reversed(rows[50]["top"]))
    rows[100]["top"] = [{"doc": "c"}]
    baseline.reverse()
    changes = audio.contrast(a, b)["ranking_changes"]
    assert changes["natural"] == {
        "queries": 100,
        "different_first_doc": 2,
        "different_top10_order_or_content": 2,
        "different_top10_set": 1,
    }
    assert changes["en"]["different_top10_set"] == 0
    assert changes["text_to_audio"]["different_first_doc"] == 0
