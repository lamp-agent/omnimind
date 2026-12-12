"""Synthetic MOSAIC fixtures. No data download, model calls or upstream examples."""

import copy
import json
import os

import pytest
from PIL import Image

from benchmarks.mosaic import evaluate, history, media_file, questions, score


def _question(qid, answerable):
    return {
        "question_id": qid,
        "answerability": "answerable" if answerable else "unanswerable",
        "question": "What is the lighthouse access code?",
        "answer": "4529" if answerable else "unknown",
        "answer_aliases": [],
        "answer_session_ids": ["same-id"] if answerable else [],
        "haystack_sessions": [
            {
                "session_id": "same-id",
                "timestamp": "2026/01/01 (Thu) 10:00",
                "messages": [
                    {
                        "role": "user",
                        "content": "I have attached a photograph."
                        if answerable
                        else "I prefer tea.",
                        "has_answer": answerable,
                        "fact_key": "lighthouse access code",
                    }
                ],
            }
        ],
    }


def _write(path, items):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"items": items}), encoding="utf-8")


@pytest.fixture
def data(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    root = tmp_path / "dataset"
    one, two = _question("q1", True), _question("q2", False)
    one["haystack_sessions"][0]["messages"][0]["multimodal_content"] = {
        "modality": "image",
        "type": "image",
        "media_path": "/upstream/clean_output/media/image/required/q1.png",
        "intended_answer": "lighthouse access code 4529",
        "generation_prompt": {"text": "lighthouse access code"},
    }
    _write(root / "stage2_human_filtered/stage2_with_media_aabbccdd.json", [one, two])
    captioned = copy.deepcopy(one)
    media = captioned["haystack_sessions"][0]["messages"][0]["multimodal_content"]
    media["textualized"] = "The lighthouse access code is 4529."
    _write(
        root / "textualized_caption/stage_2_text_based_aabbccdd.json",
        [two, _question("extra", False), captioned],
    )
    return tmp_path


def test_caption_join_private_trace_and_independent_histories(data):
    trace = data / "private.jsonl"
    report = evaluate(data, representation="caption", trace=trace)
    assert report["questions"] == 2 and not report["canonical_id_set"]
    assert report["answerable"]["alias_with_gold_citation"] == 1
    assert report["unanswerable"] == {"count": 1, "correct_abstention": 1}
    assert "4529" not in json.dumps(report)
    first, second = map(json.loads, trace.read_text(encoding="utf-8").splitlines())
    assert first["question_id"] == "q1" and first["citations"][0]["session_id"] == "same-id"
    assert first["citations"][0]["pos"] == 0
    assert second["abstained"] and not second["citations"]
    assert evaluate(data)["answerable"]["alias_with_gold_citation"] == 0


def test_native_requires_real_files_and_neutral_metadata(data):
    with pytest.raises(FileNotFoundError):
        evaluate(data, representation="native")
    image = data / "dataset/media/image/required/q1.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (64, 64), "white").save(image)
    report = evaluate(data, representation="native")
    assert report["answerable"]["alias_with_gold_citation"] == 0
    assert report["questions"] == 2


@pytest.mark.parametrize(
    "rel", ["../outside.png", "C:/outside.png", r"image\..\outside.png", "/private.png"]
)
def test_native_rejects_unsafe_relative_paths(data, rel):
    with pytest.raises(ValueError):
        media_file(
            data / "dataset",
            {"media_path": "/release/clean_output/media/" + rel, "modality": "image"},
        )


def test_no_overlay_leakage_or_silent_misalignment(data):
    item, overlay = next(questions(data / "dataset", "caption"))
    assert "4529" not in next(history(item, None))[1]
    overlay["haystack_sessions"][0]["messages"][0]["content"] = "different message"
    with pytest.raises(ValueError, match="Mismatched"):
        list(history(item, overlay))
    _write(data / "dataset/stage2_human_filtered/stage2_with_media_ab.json", [item, item])
    with pytest.raises(ValueError, match="duplicate"):
        list(questions(data / "dataset", "text"))


def test_separate_retrieval_and_answer_metrics():
    item = _question("q", True)
    item["answer"] = "1"
    item["answer_session_ids"].append("two")
    item["haystack_sessions"].append({"session_id": "two"})
    hit = {"session_id": "same-id"}
    prediction = {
        "answer": "X [1]",
        "abstained": False,
        "retrieved": [hit, hit],
        "citations": [hit, {"session_id": "two"}],
    }
    metrics = score(item, prediction)
    assert metrics["session_recall_at_k"] == 0.5 and not metrics["all_sessions_at_k"]
    assert metrics["citation_session_recall"] == 1 and not metrics["alias_with_gold_citation"]
    prediction["answer"] = "1 [1]"
    assert score(item, prediction)["alias_with_gold_citation"]
    prediction["citations"] = [hit]
    assert not score(item, prediction)["alias_with_gold_citation"]


@pytest.mark.parametrize("key", ["ANSWER_URL", "VLM_URL", "ENCODER"])
def test_offline_only(data, monkeypatch, key):
    monkeypatch.setenv("OMNIMIND_" + key, "wemm" if key == "ENCODER" else "https://invalid.example")
    with pytest.raises(ValueError, match="offline"):
        evaluate(data)
