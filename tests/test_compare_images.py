"""The perception check requires the right relation and complete attribution."""

import sys

import pytest

from benchmarks import compare_images as ci


def test_coverage_and_exactness():
    ids = ["a", "b"]
    citations = [{"id": i, "meta": {"reviewed": [{"kind": "image"}]}} for i in ids]
    reply = {"grounded": True, "citations": citations, "answer": "第一张。 [2][1]"}
    assert ci.decide(reply, ids, "zh") == "first"
    assert ci.decide(reply, ids, "en") == "other"
    assert ci.decide({**reply, "answer": "equal. [1][2]"}, ids, "en") == "equal"
    assert ci.decide({"grounded": False}, ids, "en") == "refused"
    for invalid in (
        {"answer": "FIRST [1]"},
        {"citations": citations[:1]},
        {"answer": "SECOND [1][2][3]"},
    ):
        with pytest.raises(ValueError):
            ci.decide(reply | invalid, ids, "en")


def test_protocol_balance(monkeypatch, tmp_path):
    import os

    for key in os.environ.copy():
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    kb = ci.KnowledgeBase(tmp_path / "store")
    selected = []

    def inspect(user, question, *, evidence_ids):
        assert user == ci.WHO
        assert len(set(evidence_ids)) == 2
        for i in evidence_ids:
            assert kb.evidence(user, i)["modality"] == "image"
        if question in ci.UNOBSERVABLE.values():
            return {"grounded": False}
        selected.append(evidence_ids)
        language = next(lang for lang, q in ci.QUESTIONS.items() if q == question)
        return {
            "grounded": True,
            "answer": ci.WORDS[language][0] + " [1][2]",
            "citations": [
                {"id": i, "meta": {"reviewed": [{"kind": "image"}]}} for i in evidence_ids
            ],
        }

    monkeypatch.setattr(kb, "perceive", inspect)
    report = ci.run(kb, tmp_path)
    assert report["calls"] == 28
    assert all(selected[i] == selected[i + 1][::-1] for i in range(0, 24, 2))
    for stats in report["results"].values():
        assert stats["comparisons"] == stats["both_cited"] == 12
        assert stats["exact_and_both_cited"] == 4
        assert stats["pairs_correct_in_both_orders"] == 0
        assert stats["refused_unobservable"] == stats["unobservable"] == 2


def test_requires_local_reviewer(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["compare", "--local-review"])
    monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "https://test.invalid/v1/chat/completions")
    with pytest.raises(SystemExit):
        ci.main()
