"""Synthetic tests for the private MOSAIC evidence audit."""

import json
import os
from pathlib import Path

import pytest

from benchmarks import mosaic
from benchmarks import mosaic_coverage as coverage


@pytest.fixture(autouse=True)
def _local(monkeypatch):
    for key in os.environ.copy():
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)


def _question(answerable=True):
    message = {"role": "user", "content": "The lighthouse access code is 4529.", "has_answer": True}
    return {
        "question_id": "private-question",
        "question": "What is the lighthouse access code?",
        "question_date": "2026/02/01",
        "answer_session_ids": ["private-session"] if answerable else [],
        "answerability": "answerable" if answerable else "unanswerable",
        "answer": "unknown",
        "answer_aliases": ["４５２９"],
        "haystack_sessions": [
            {
                "session_id": "private-session",
                "timestamp": "2026/02/02 12:00",
                "messages": [message],
            }
        ],
    }


def test_memory_index_matches_disk_index_with_windows_newlines(tmp_path):
    disk = mosaic.KnowledgeBase(tmp_path / "kb")
    with coverage.MemoryIndex() as kb:
        for i, word in enumerate(["lighthouse", "badminton", "jazz"]):
            text = (f"{word}: " + "wall " * 150 + "\n") * 3
            source = tmp_path / "conversation.txt"
            source.write_bytes(text.replace("\n", "\r\n").encode())
            disk.ingest(mosaic.WHO, source, "memory", title="Conversation", source=f"item-{i}")
            kb.add(i, text)
        hits = kb.search(mosaic.WHO, "lighthouse wall", limit=5)
        expected = disk.search(mosaic.WHO, "lighthouse wall", limit=5)
        assert len(hits) == 5
        for row, ref in zip(hits, expected, strict=True):
            assert row["text"] == ref["text"]
            assert row["pos"] == ref["pos"]
            assert row["source"] == ref["source"]
            assert row["score"] == pytest.approx(ref["score"])
        # A new write after search must invalidate cached embeddings.
        kb.add(3, "The unique tungsten cylinder is blue.")
        assert kb.search(mosaic.WHO, "tungsten cylinder")[0]["document_id"] == "3"


def test_alias_counts_dates_and_redaction():
    row = coverage.inspect_question(_question(), None)
    assert row["later_session"] and row["later_gold"]
    assert row["gold"] and row["top5_chunks"] and row["alias_with_gold_citation"]
    assert row["rank5"] is None
    assert coverage._first_loss(row) == "alias_with_gold_citation"
    absent = _question(False)
    absent["question"] = "Describe a mountain near the station."
    refusal = coverage.inspect_question(absent, None)
    assert refusal["abstained"] and refusal["flag_mismatch"]
    report = coverage.summarize([row, refusal])
    assert report["correct_abstentions"]["count"] == 1
    assert report["false_abstentions"]["count"] == 0
    assert report["top_score_auc_among_abstentions"] is None
    serialized = json.dumps(report)
    assert all(term not in serialized for term in ["private-", "4529", "lighthouse", "2026/02"])


def test_alias_requires_word_boundaries_and_ignores_hidden_labels():
    q = _question()
    msg = q["haystack_sessions"][0]["messages"][0]
    msg["content"] = "The lighthouse access code is 145290."
    msg["multimodal_content"] = {"media_path": "private.png", "intended_answer": "4529"}
    row = coverage.inspect_question(q, None)
    assert not row["corpus"] and coverage._first_loss(row) == "absent_in_history"


def test_loss_partition_and_score_ties():
    hit = coverage.inspect_question(_question(), None)
    refused = {
        **hit,
        "abstained": True,
        "response": False,
        "cited_chunks": False,
        "alias_with_gold_citation": False,
    }
    unavailable = {**refused, "answerable": False}
    result = coverage.summarize([hit, refused, unavailable])
    assert result["top_score_auc_among_abstentions"] == 0.5
    assert result["answerable"]["first_loss"] == {
        "alias_with_gold_citation": 1,
        "abstained_with_alias_in_pool": 1,
    }
    assert result["false_abstentions"]["alias_counts"]["top12_chunks"] == 1


@pytest.mark.parametrize("setting", ["ANSWER_URL", "ENCODER", "RERANK_MODEL", "ANSWER_READER"])
def test_rejects_nonbaseline_settings(monkeypatch, setting):
    monkeypatch.setenv("OMNIMIND_" + setting, "other")
    with pytest.raises(ValueError):
        coverage.inspect_question(_question(), None)


def test_local_input_requires_frozen_split(tmp_path: Path):
    with pytest.raises(ValueError, match="895 frozen"):
        coverage.evaluate(tmp_path)


def test_grouped_retrieval_preserves_parent_coverage_and_reader():
    q = _question()
    for i in range(6):
        q["haystack_sessions"].append(
            {
                "session_id": f"loc-{i}",
                "timestamp": "2026/01/01 00:00",
                "messages": [
                    {"content": (f"Discuss lighthouse access area {i}. " * 85), "role": "user"}
                ],
            }
        )
    original = coverage.inspect_question(q, None)
    grouped = coverage.inspect_question(q, None, documents=True)
    assert grouped["grouped_full"]
    assert all(grouped[k] == value for k, value in original.items())
    assert coverage.summarize([grouped])["document_grouping"]["grouped_full"] == 1
    assert "document_grouping" not in coverage.summarize([original])


def test_three_inputs_keep_the_filtered_inventory(tmp_path, monkeypatch):
    monkeypatch.setattr(mosaic, "_unseen", lambda paths: paths)
    raw = _question()
    msg = raw["haystack_sessions"][0]["messages"][0]
    msg["content"] = "I sent an attachment."
    msg["multimodal_content"] = {"media_path": "hidden.png"}
    file = tmp_path / "dataset/stage2_human_filtered/stage2_with_media_aabbccdd.json"
    file.parent.mkdir(parents=True)
    file.write_text(json.dumps({"items": [raw]}), encoding="utf8")
    for mode in ("caption", "omni"):
        file = tmp_path / f"dataset/textualized_{mode}/stage_2_text_based_aabbccdd.json"
        file.parent.mkdir()
        msg["multimodal_content"]["textualized"] = "The lighthouse access code is 4529."
        file.write_text(json.dumps({"items": [{"question_id": "ignore"}, raw]}), encoding="utf8")
    report = coverage.evaluate(tmp_path)
    assert report["personas"] == 1
    assert [
        report["runs"][mode]["answerable"]["alias_counts"]["corpus"] for mode in coverage.MODES
    ] == [0, 1, 1]
    assert all(d["questions"] == 1 for d in report["runs"].values())
    assert "hidden.png" not in json.dumps(report)


def test_published_counts_reconcile_without_private_records():
    path = Path(__file__).resolve().parents[1] / "benchmarks/results/mosaic-coverage.json"
    raw = path.read_text(encoding="utf8")
    assert not any(k in raw for k in ("session_id", "question_id", "media_path", "persona_uuid"))
    saved = json.loads(raw)
    assert saved["split_inventory_sha256"] == mosaic.UNSEEN_INVENTORY
    assert set(saved["runs"]) == set(coverage.MODES)
    for result in saved["runs"].values():
        yes = result["answerable"]
        assert result["questions"] == yes["count"] + result["unanswerable"]["count"] == 895
        loss = yes["first_loss"]
        counts = yes["alias_counts"]
        assert sum(loss.values()) == yes["count"] == 760
        assert counts["corpus"] == 760 - loss["absent_in_history"]
        assert counts["corpus"] - loss["absent_in_reader_pool"] == counts["top12_chunks"]
        assert (
            counts["response"] - loss["incomplete_gold_citations"]
            == counts["alias_with_gold_citation"]
        )
        assert counts["top12_chunks"] - counts["cited_chunks"] == (
            loss["abstained_with_alias_in_pool"] + loss["absent_in_selected_chunks"]
        )
        assert result["document_grouping"]["grouped_full"] == 760
