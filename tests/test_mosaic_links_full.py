"""Offline checks for full-split native link scoring."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from pathlib import Path

import pytest
from PIL import Image

from benchmarks import mosaic_links_full as full
from benchmarks import mosaic_media


def _item():
    return {
        "question_id": "test-question",
        "question": "What appears on the lighthouse sign?",
        "answerability": "answerable",
        "answer_session_ids": ["a"],
        "evidence_plan": [{"fact_key": "gold", "required_for_answer": True}],
        "haystack_sessions": [
            {
                "session_id": "a",
                "timestamp": "2026/06/01 10:00",
                "messages": [
                    {
                        "role": "user",
                        "content": "A photo of the lighthouse sign.",
                        "has_answer": True,
                        "multimodal_content": {
                            "fact_key": "gold",
                            "modality": "image",
                            "media_path": "/source/clean_output/media/image/a.png",
                        },
                    },
                    {
                        "role": "user",
                        "content": "A second photo.",
                        "multimodal_content": {
                            "fact_key": "other",
                            "modality": "image",
                            "media_path": "/source/clean_output/media/image/b.png",
                        },
                    },
                ],
            }
        ],
    }


def test_missing_tier_preserves_original_text_and_scoring():
    item = _item()
    before = deepcopy(item)
    prepared, complete = full.prepare_labels(item)
    assert not complete and item == before
    raw = item["haystack_sessions"][0]
    new = prepared["haystack_sessions"][0]
    assert full.pilot.transcript(raw) == full.pilot.transcript(new)
    assert [m["multimodal_content"]["media_path"] for m in raw["messages"]] == [
        m["multimodal_content"]["media_path"] for m in new["messages"]
    ]
    assert full.pilot._labels(prepared) == ({"a"}, {("a", 0): "image"})
    # Explicit annotations must retain exactly the pilot behavior.
    explicit, complete = full.prepare_labels(prepared)
    assert complete and explicit == prepared


@pytest.mark.parametrize("positive", [True, False])
def test_conflicts_cannot_be_silently_filled(positive):
    item = _item()
    item["haystack_sessions"][0]["messages"][0]["has_answer"] = positive
    item["evidence_plan"][0]["required_for_answer"] = not positive
    with pytest.raises(ValueError, match="Inconsistent"):
        full.prepare_labels(item)


def test_explicit_conflict_is_preserved_for_pilot_check():
    item = _item()
    item["haystack_sessions"][0]["messages"][0]["multimodal_content"]["_tier"] = "filler"
    prepared, _ = full.prepare_labels(item)
    with pytest.raises(ValueError, match="Conflicting"):
        full.pilot._labels(prepared)


def test_persona_indexes_each_question_once(tmp_path, monkeypatch):
    for key in os.environ.copy():
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    media = tmp_path / "media/image"
    media.mkdir(parents=True)
    for name in ("a.png", "b.png"):
        Image.new("RGB", (48, 48), "green").save(media / name)
    src = tmp_path / "stage2_human_filtered/sample.json"
    src.parent.mkdir()
    src.write_text(json.dumps({"items": [_item()]}), encoding="utf-8")
    [(complete, record)] = full._persona(src)
    answerable, stats, rows = record
    assert answerable and not complete
    assert stats["attachments"] == stats["reopened_windows"] == 2
    assert stats["sessions"] == 1
    for mode in full.pilot.MODES:
        assert rows[mode]["bound"]["required_found"] == 1
    assert all(word not in json.dumps(record) for word in ("lighthouse", "test-question", "a.png"))


def test_refuse_unbounded_parallelism_and_nonlocal_encoder(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="workers"):
        full.evaluate(tmp_path, workers=5)
    monkeypatch.setenv("OMNIMIND_ENCODER", "wemm")
    with pytest.raises(ValueError, match="local"):
        full.evaluate(tmp_path)
    with pytest.raises(ValueError, match="inventory"):
        full.report([])


def test_published_native_split_preserves_denominators():
    file = Path(__file__).resolve().parents[1] / "benchmarks/results/mosaic-links-full.json"
    raw = file.read_text(encoding="utf8")
    assert not any(
        key in raw
        for key in ("media_path", "session_id", "question_id", "persona_uuid", "fact_key", "work/")
    )
    data = json.loads(raw)
    assert data["content_sha256"] == mosaic_media.SCOPES["all"].content
    assert data["split_inventory_sha256"] == full.mosaic.UNSEEN_INVENTORY
    groups = [data[k] for k in ("all_895", "explicit_tiers_only", "missing_tier_subset")]
    for g, (yes, no, files, required) in zip(
        groups, [(760, 135, 10451, 1539), (748, 133, 10262, 1513), (12, 2, 189, 26)], strict=True
    ):
        assert g["answerable"]["questions"] == yes and g["unanswerable"]["questions"] == no
        counts = g["counts"]
        assert counts["attachments"] == files and counts["windows"] == counts["reopened_windows"]
        assert sum(counts["required_" + k] for k in full.pilot.KINDS) == required
        for mode in full.pilot.MODES:
            current = g["answerable"][mode]
            bound = current["bound"]
            assert (
                bound["required_found"]
                <= bound["attachments_in_gold_sessions"]
                <= bound["attachments"]
            )
            assert bound["attachment_recall"] == pytest.approx(bound["required_found"] / required)
            assert (
                bound["required_found"] - current["unbound"]["required_found"]
                == current["changes"]["added_required"] - current["changes"]["lost_required"]
            )
    for mode in full.pilot.MODES:
        for stage in ("search", "unbound", "bound"):
            total, strict, missing = [g["answerable"][mode][stage] for g in groups]
            for key in ("required_found", "any_required", "all_required", "all_gold_sessions"):
                assert total[key] == strict[key] + missing[key]
