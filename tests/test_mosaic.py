"""Synthetic MOSAIC fixtures. No data download, model calls or upstream examples."""

import copy
import hashlib
import json
import os

import pytest
from PIL import Image

from benchmarks import mosaic
from benchmarks.mosaic import evaluate, history, media_file, questions, score, summarize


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


def test_unseen_requires_exact_persona_inventory(data, monkeypatch):
    with pytest.raises(ValueError, match="895 frozen"):
        evaluate(data, unseen=True)
    origin = data / "dataset/stage2_human_filtered"
    _write(origin / "stage2_with_media_0083bb89.json", [_question("extra", True)])
    _write(origin / "stage2_with_media_02a3a6f5.json", [_question("also-extra", False)])
    keys = "stage2_with_media_aabbccdd.json\tq1\tanswerable\nstage2_with_media_aabbccdd.json\tq2\tunanswerable"
    monkeypatch.setattr(mosaic, "UNSEEN_INVENTORY", hashlib.sha256(keys.encode()).hexdigest())
    report = evaluate(data, unseen=True)
    assert report["questions"] == 2 and report["split"] == "unseen-895"
    # Reassigning an unchanged set of question IDs to a different persona must fail.
    (origin / "stage2_with_media_aabbccdd.json").rename(origin / "stage2_with_media_12345678.json")
    with pytest.raises(ValueError, match="895 frozen"):
        evaluate(data, unseen=True)


def test_mosaic_controls_normalized_in_messages_only():
    q = _question("q", True)
    message = q["haystack_sessions"][0]["messages"][0]
    message["content"] = "a\x02b\x0bc\nd\te"
    assert next(history(q, None))[1].endswith("a b c\nd\te")
    assert "\x02" in message["content"]


def test_precision_is_conditional_f1_penalizes_abstention_and_overcitation():
    q = _question("q", True)
    good = {"session_id": "same-id"}
    bad = {"session_id": "another"}
    prediction = {
        "retrieved": [],
        "answer": "4529",
        "abstained": False,
        "citations": [good, good, bad],
    }
    answered = score(q, prediction)
    assert answered["citation_session_precision"] == 0.5
    assert answered["citation_session_f1"] == pytest.approx(2 / 3)
    refused = score(q, {**prediction, "abstained": True, "citations": []})
    assert summarize([refused])["citation_session_precision"] is None
    combined = summarize([answered, refused])
    assert combined["precision_support"] == 1
    assert combined["citation_session_precision"] == 0.5
    assert combined["citation_session_f1"] == pytest.approx(1 / 3)
    assert combined["cited_chunks"] == 1.5 and combined["cited_sessions"] == 1


def test_paired_bootstrap_keeps_people_intact_and_weights_questions():
    q = ("answerable", {"metric": 0, "no_support": None})
    reference = {"first": {"a": q, "b": copy.deepcopy(q)}, "second": {"c": copy.deepcopy(q)}}
    candidate = copy.deepcopy(reference)
    candidate["first"]["a"][1]["metric"] = 1
    candidate["first"]["b"][1]["metric"] = 1
    change = mosaic.paired_intervals(reference, candidate)
    assert change == mosaic.paired_intervals(reference, candidate)
    # Both questions from the same person change together.
    assert change["candidate_minus_reference"]["metric"] == {
        "delta": pytest.approx(2 / 3),
        "low95": 0.0,
        "high95": 1.0,
    }
    assert change["candidate_minus_reference"]["no_support"] is None
    candidate["first"].pop("a")
    with pytest.raises(ValueError, match="Unpaired"):
        mosaic.paired_intervals(reference, candidate)


def test_compare_traces_reports_no_private_fields(data, monkeypatch):
    monkeypatch.setattr(mosaic, "_unseen", lambda paths: paths)
    old, new = data / "old.jsonl", data / "new.jsonl"
    evaluate(data, trace=old)
    evaluate(data, representation="caption", trace=new)
    report = mosaic.compare_traces(data, old, new)
    assert "4529" not in json.dumps(report)
    assert report["candidate_minus_reference"]["alias_with_gold_citation"]["delta"] == 1
    new.write_text(new.read_text(encoding="utf8") * 2, encoding="utf8")
    with pytest.raises(ValueError, match="Duplicate prediction"):
        mosaic.compare_traces(data, old, new)


@pytest.mark.parametrize("key", ["ANSWER_URL", "VLM_URL", "ENCODER"])
def test_offline_only(data, monkeypatch, key):
    monkeypatch.setenv("OMNIMIND_" + key, "wemm" if key == "ENCODER" else "https://invalid.example")
    with pytest.raises(ValueError, match="offline"):
        evaluate(data)
