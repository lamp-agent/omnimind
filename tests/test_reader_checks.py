"""Check the frozen business suite without loading a neural model."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from benchmarks.reader_checks import evaluate, load_fixture, score


def test_frozen_shared_corpus_and_balanced_subsets(tmp_path):
    fixture = load_fixture()
    docs, cases = fixture["documents"], fixture["cases"]
    assert len(docs) == 56 and len(cases) == 64
    assert len({case["id"] for case in cases}) == len({case["question"] for case in cases}) == 64
    for lang in ("en", "zh"):
        subset = [c for c in cases if c["language"] == lang]
        assert Counter(c["group"] for c in subset) == {"single": 14, "multi": 4, "missing": 14}
        assert Counter(c["kind"] for c in subset if c["group"] == "missing") == {
            k: 2 for k in ("subject", "year", "place", "negation", "table", "premise", "absent")
        }
        for case in subset:
            sources = {f["source"] for f in case["facts"]}
            assert (
                len(sources)
                == len(case["facts"])
                == {
                    "missing": 0,
                    "single": 1,
                    "multi": 2,
                }[case["group"]]
            )
            for fact in case["facts"]:
                assert fact["values"] and all(v in docs[fact["source"]] for v in fact["values"])

    changed = tmp_path / "fixture.json"
    cases[0]["question"] += "?"
    changed.write_text(json.dumps(fixture), encoding="utf-8")
    with pytest.raises(ValueError, match="frozen"):
        load_fixture(changed)


def _reply(*quotes):
    return {
        "grounded": bool(quotes),
        "answer": "\n".join(f"{q} [{i}]" for i, q in enumerate(quotes, 1)),
        "citations": [{"id": str(i), "text": q} for i, q in enumerate(quotes, 1)],
        "supports": [
            {"citation": i, "start": 0, "end": len(q), "quote": q} for i, q in enumerate(quotes, 1)
        ],
    }


def test_single_span_cannot_complete_two_sources():
    case = {
        "facts": [
            {"source": "x", "values": ["Amber"]},
            {"source": "y", "values": ["Lime"]},
        ]
    }
    evidence = {"1": ("x", "Amber Lime"), "2": ("y", "Lime")}
    result = score(case, _reply("Amber Lime"), evidence, {"x", "y"})
    assert result["partial_only"] == 1
    assert result["all_facts_supported"] == 0
    assert result["sources_at_8"] == 1
    result = score(case, _reply("Amber Lime", "Lime"), evidence, {"x"})
    assert result["all_facts_supported"] == 1 and not result["partial_only"]
    assert not result["sources_at_8"]


def test_correct_value_from_wrong_source_and_partial_numbers_are_not_accepted():
    case = {"facts": [{"source": "a", "values": ["37"]}]}
    assert not score(case, _reply("37"), {"1": ("b", "37")}, set())["all_facts_supported"]
    assert not score(case, _reply("137箱"), {"1": ("a", "137箱")}, set())["all_facts_supported"]
    row = score(case, _reply("37箱"), {"1": ("a", "37箱")}, set())
    assert row["all_facts_supported"] and not row["exact_short_answer"]
    row = score(case, _reply("37"), {"1": ("a", "37")}, set())
    assert row["exact_short_answer"]


def test_extra_source_is_recorded_separately():
    case = {"facts": [{"source": "a", "values": ["37"]}]}
    row = score(case, _reply("37", "38"), {"1": ("a", "37"), "2": ("b", "38")}, set())
    assert row["all_facts_supported"] and not row["only_expected_sources_and_all_facts"]
    assert not row["exact_short_answer"]


def test_refusal_requires_empty_citations_and_supports():
    assert score({"facts": []}, _reply(), {}, set()) == {"n": 1, "correct_refusals": 1}
    bad = _reply("unsupported")
    bad["grounded"] = False
    with pytest.raises(ValueError, match="disagree"):
        score({"facts": []}, bad, {}, set())


@pytest.mark.parametrize("field,value", [("start", 1), ("end", 3), ("citation", 0), ("quote", "7")])
def test_bad_offset_or_marker_is_an_evaluation_error(field, value):
    bad = _reply("37")
    bad["supports"][0][field] = value
    with pytest.raises(ValueError):
        score({"facts": []}, bad, {"1": ("a", "37")}, set())


def test_default_mode_uses_no_external_configuration(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "https://invalid.example/no-provider")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "span")
    monkeypatch.setenv("OMNIMIND_ENCODER", "unused-provider")
    report = evaluate()
    assert report["reader"] == "default" and "model" not in report
    assert "outcomes" not in report
    assert report["counts"]["combined"]["multi"]["n"] == 8
    assert report["counts"]["combined"]["missing"]["n"] == 28
    assert report["counts"]["combined"]["single"]["n"] == 28


def test_frozen_site_panel_has_balanced_languages_and_separate_source_facts(monkeypatch):
    from benchmarks import reader_checks as checks

    sample = checks._load_locked(checks.SITES, checks.SITES_DIGEST)
    docs, cases = sample["documents"], sample["cases"]
    assert len(docs) == 16
    assert len({c["id"] for c in cases}) == len({c["question"] for c in cases}) == 32
    totals = Counter((c["language"], c["group"]) for c in cases)
    assert totals == {(lang, kind): 8 for lang in ("zh", "en") for kind in ("single", "missing")}
    facts = [f for c in cases for f in c["facts"]]
    assert len(facts) == 16 and {f["source"] for f in facts} == set(docs)
    for case in cases:
        assert len(case["facts"]) == int(case["group"] == "single")
        for fact in case["facts"]:
            assert fact["values"] and all(v in docs[fact["source"]] for v in fact["values"])

    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "https://invalid.example/no-provider")
    report = evaluate(panel="sites", outcomes=True)
    decisions = report["outcomes"]
    assert set(decisions) == {c["id"] for c in cases}
    assert all(isinstance(v, bool) for v in decisions.values())
    counts = report["counts"]["combined"]
    assert sum(decisions.values()) == (
        counts["single"]["only_expected_sources_and_all_facts"]
        + counts["missing"]["correct_refusals"]
    )
    assert report["suite"] == "reader-sites-v1"
    assert report["fixture_sha256"] == checks.SITES_DIGEST
    assert report["counts"]["combined"]["single"]["n"] == 16
    assert report["counts"]["combined"]["missing"]["n"] == 16
    with pytest.raises(ValueError, match="panel"):
        evaluate(panel="unknown")
    with pytest.raises(ValueError, match="frozen"):
        load_fixture(checks.SITES)


@pytest.mark.parametrize("name", ["sites-holdout", "sites-release"])
def test_location_holdout_uses_a_different_balanced_corpus(name):
    from benchmarks import reader_checks as checks

    _, path, digest = checks._PANELS[name]
    panel = checks._load_locked(path, digest)
    dev = checks._load_locked(checks.SITES, checks.SITES_DIGEST)
    docs = panel["documents"]
    assert len(docs) == 32
    assert set(docs.values()).isdisjoint(dev["documents"].values())
    questions = {case["question"] for case in panel["cases"]}
    assert len(questions) == len(panel["cases"]) == 64
    assert questions.isdisjoint(c["question"] for c in dev["cases"])
    if name == "sites-release":
        earlier = checks._load_locked(checks.HOLDOUT, checks.HOLDOUT_DIGEST)
        assert set(docs.values()).isdisjoint(earlier["documents"].values())
        assert questions.isdisjoint(c["question"] for c in earlier["cases"])
    totals = Counter((c["language"], c["group"]) for c in panel["cases"])
    assert totals == {(lang, kind): 16 for lang in ("zh", "en") for kind in ("single", "missing")}
    for case in panel["cases"]:
        assert len(case["facts"]) == int(case["group"] == "single")
        for fact in case["facts"]:
            assert fact["values"] and all(v in docs[fact["source"]] for v in fact["values"])


def test_model_selection_is_explicit(tmp_path):
    with pytest.raises(ValueError, match="model"):
        evaluate("span")
    with pytest.raises(ValueError, match="model"):
        evaluate("default", tmp_path)
