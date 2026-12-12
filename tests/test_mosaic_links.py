"""Synthetic, offline checks for message anchoring and bounded native expansion."""

import json
import os
from pathlib import Path

import pytest
from PIL import Image

from benchmarks import mosaic_links as links
from benchmarks.mosaic import WHO, history
from omnimind.core import KnowledgeBase


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    for key in os.environ.copy():
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)


def _session(body):
    return {
        "session_id": "one",
        "timestamp": "2026/02/01 12:00",
        "messages": [
            {"role": "user", "content": body},
            {"role": "assistant", "content": "Before the image."},
            {
                "role": "user",
                "content": body,
                "has_answer": True,
                "multimodal_content": {
                    "modality": "image",
                    "media_path": "old/clean_output/media/image/sample.png",
                    "generation_prompt": "omit_this",
                    "fact_key": "private",
                    "_tier": "required",
                },
            },
        ],
    }


def test_repeated_message_crlf_and_unicode():
    content = "🌳 同一文本\nSecond line."
    session = _session(content)
    body, ranges = links.transcript(session)
    assert body == next(history({"haystack_sessions": [session]}, None))[1].replace("\n", "\r\n")
    assert "omit_this" not in body
    only = ranges[2]
    assert body[slice(*only)] == content.replace("\n", "\r\n")
    assert only[0] == body.rindex("🌳")
    assert only[0] != body.index("🌳")
    assert list(ranges) == [2]


def test_real_catalog_cross_chunk_ranges_roundtrip(tmp_path):
    body = "🌐 多语种图片\n" + ("Text on a lighthouse sign. " * 100)
    session = _session(body)
    path = tmp_path / "media/image/sample.png"
    path.parent.mkdir(parents=True)
    Image.new("RGB", (48, 48), "green").save(path)
    kb = KnowledgeBase(tmp_path / "index")
    docs, anchors, stats = links._index(kb, tmp_path, [session])
    assert stats["multiple_chunks"] == 1 and len(anchors) >= 3
    text, ranges = links.transcript(session)
    seen = set()
    overlap = False
    for (text_id, medium), (start, end) in anchors.items():
        hit = kb.evidence(WHO, text_id)
        base = hit["meta"]["char_start"]
        assert ranges[2][0] <= base + start < base + end <= ranges[2][1]
        assert text[base + start : base + end] == hit["text"][start:end]
        assert docs[hit["document_id"]] == ("one", None)
        assert docs[kb.evidence(WHO, medium)["document_id"]] == ("one", 2)
        fresh = set(range(base + start, base + end))
        overlap |= bool(seen & fresh)
        seen.update(fresh)
    assert overlap
    links._bind(kb, anchors)
    assert links._verify(kb, anchors) == 1


def test_reject_silent_truncation_or_shift():
    hit = {"id": "first", "text": "ab", "meta": {"char_start": 0, "char_end": 2}}
    with pytest.raises(ValueError, match="Incomplete"):
        links.intersections("abcdef", (0, 6), [hit])
    with pytest.raises(ValueError, match="offset"):
        links.intersections("xbcdef", (0, 2), [hit])
    with pytest.raises(ValueError, match="visible"):
        links.transcript(_session(" "))


def test_same_neighbor_budget_and_no_seed_duplicates():
    class KB:
        def related(self, who, ident, limit):
            assert who == WHO and limit == 3
            return [{"id": key} for key in (("b", "v", "w") if ident == "a" else ("v", "x", "y"))]

    actual = links.expand(KB(), [{"id": "a"}, {"id": "b"}], 3)
    assert [h["id"] for h in actual] == ["a", "b", "v", "x", "w"]


def test_tier_consistency_and_distinct_attachments():
    q = {
        "haystack_sessions": [_session("Photo")],
        "answerability": "answerable",
        "answer_session_ids": ["one"],
        "evidence_plan": [{"fact_key": "private", "required_for_answer": True}],
    }
    gold, required = links._labels(q)
    assert required == {("one", 2): "image"}
    refs = {"img": ("one", 2), "wrong": ("one", 4)}
    hits = [{"document_id": i, "modality": "image", "scores": {}} for i in ["img", "img", "wrong"]]
    result = links._measure(hits, refs, gold, required)
    assert result["media_windows"] == 3 and result["attachments"] == 2
    assert result["required_found"] == 1 and result["attachments_in_gold_sessions"] == 2
    q["evidence_plan"] = []
    with pytest.raises(ValueError, match="Conflicting"):
        links._labels(q)


def test_labels_only_used_after_binding_and_no_private_output(tmp_path):
    path = tmp_path / "media/image/sample.png"
    path.parent.mkdir(parents=True)
    Image.new("RGB", (48, 48), "white").save(path)
    item = {
        "question": "Which lighthouse is shown?",
        "haystack_sessions": [_session("A lighthouse picture")],
        "answerability": "answerable",
        "answer_session_ids": ["one"],
        "evidence_plan": [{"fact_key": "private", "required_for_answer": True}],
    }
    result = links.run_question(KnowledgeBase(tmp_path / "index"), tmp_path, item)
    report = links.summarize([result])
    assert report["answerable"]["evidence"]["bound"]["required_found"] == 1
    assert report["counts"]["reopened_windows"] == 1
    assert all(
        s not in json.dumps(report) for s in ["private", "lighthouse", "sample.png", "omit_this"]
    )


def test_published_native_inventory_and_budgets():
    source = Path(__file__).resolve().parents[1] / "benchmarks/results/mosaic-links.json"
    raw = source.read_text(encoding="utf8")
    assert not any(k in raw for k in ("question_id", "session_id", "media_path", "fact_key"))
    report = json.loads(raw)
    spec = links.mosaic_media.SCOPES["pilot"]
    assert report["content_sha256"] == spec.content
    counts = report["counts"]
    assert counts["windows"] == counts["reopened_windows"] >= counts["attachments"] == spec.media
    assert (
        report["questions"]
        == report["answerable"]["questions"] + report["unanswerable"]["questions"]
    )
    for mode in links.MODES:
        for label in ("answerable", "unanswerable"):
            rows = report[label]
            seed_count = rows[mode]["search"]["chunks"]
            for stage in ("bound", "unbound"):
                assert (
                    seed_count
                    <= rows[mode][stage]["chunks"]
                    <= seed_count + links.K * rows["questions"]
                )
        hits = report["answerable"][mode]["bound"]
        assert hits["required_found"] == sum(hits["required_" + k] for k in links.KINDS)
        assert hits["required_found"] <= hits["attachments_in_gold_sessions"] <= hits["attachments"]
