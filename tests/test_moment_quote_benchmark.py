"""Frozen literal quote probes and time coverage checks."""

from __future__ import annotations

import os
from contextlib import closing

import pytest

from benchmarks import moment_quotes as b
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes


def test_embedded_subtitles_across_a_cut(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    path = tmp_path / "timed.mkv"
    b._video(path, b.SUBTITLES[0])
    with closing(KnowledgeBase(tmp_path / "lib")) as kb:
        doc = kb.ingest(b.OWNER, path, "training")

        def find(**kwargs):
            return locate_quotes(kb, b.OWNER, MomentQuoteRequest(phrase="返回帮助页面", **kwargs))[
                "hits"
            ]

        both = find()
        assert len(both) == 2 and all(h["channel"] == "subtitle" and h["clipped"] for h in both)
        assert b._exact_interval(both, doc["id"], (1.4, 2.4))
        assert not b._exact_interval(both[:1], doc["id"], (1.4, 2.4))
        assert not b._exact_interval([both[0], dict(both[1], start=2.2)], doc["id"], (1.4, 2.4))
        for hit in both:
            assert find(evidence_ids=[hit["evidence_id"]]) == [hit]
        assert not find(channel="speech")


def test_quote_benchmark(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "unavailable")
    report = b.run()
    assert os.environ["OMNIMIND_ENCODER"] == "unavailable"
    assert report["synthetic"] and report["recordings"] == 4
    assert report["manifest_sha256"] == b.CHECKSUMS["subtitle"]
    results = report["results"]
    assert results["lexical"]["correct_source_at_5"] == 12
    exact = results["quote"]
    assert exact["exact_source_and_interval"] == exact["positives"] == 12
    assert exact["negative_empty"] == exact["negatives"] == 12
    assert exact["positive_sets_with_other_source"] == exact["truncated"] == 0
    assert "E17" not in str(report)
    monkeypatch.setattr(b, "SUBTITLES", b.SUBTITLES[::-1])
    with pytest.raises(ValueError, match="manifest"):
        b.run()


def test_alter_last_word_and_exclude_known_phrase():
    probes = b._speech_cases(
        [
            "We checked the red car yesterday.",
            "I saw blue lights.",
            "We checked the red lights.",
            "An orange bike.",
        ]
    )
    assert probes[:2] == [b.Case("checked the red car", 0), b.Case("checked the red bike", None)]
    with pytest.raises(ValueError, match="both"):
        b.run(model="model")
