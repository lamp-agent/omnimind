"""Structural fixture checks and synthetic examples only. Never run a real reader."""

import hashlib
import json
import os
import sys
from copy import deepcopy
from types import SimpleNamespace

import pytest

from benchmarks import business_qa as qa
from omnimind import span_model

LOCAL = "http://127.0.0.1:8181/v1/chat/completions"
BODY = "🟢 ECHO ECHO"
INDEX = {"doc-a": ("memo-a", BODY)}
HIT = {
    "id": "hit-a",
    "document_id": "doc-a",
    "collection": qa.COLLECTION,
    "source": "memo-a",
    "version": 1,
    "is_current": True,
    "text": BODY[2:],
    "meta": {"char_start": 2, "char_end": len(BODY)},
}
POS = {
    "language": "en",
    "question": "Synthetic positive",
    "answer": {"source": "memo-a", "text": "ECHO", "start": 7, "end": 11},
}
NEG = {"language": "en", "question": "Synthetic negative", "answer": None}
GOOD = {
    "grounded": True,
    "answer": "ECHO [1]",
    "citations": [HIT],
    "supports": [{"citation": 1, "quote": "ECHO", "start": 5, "end": 9}],
}


def test_frozen_fixture_structure():
    docs, items = qa._load()
    assert len(docs) == 22
    assert all(body.strip() == body and 0 < len(body) < 1000 for body in docs.values())
    answers = [q["answer"] for q in items if q["answer"] is not None]
    assert len(items) == 32 and len(answers) == 16
    assert sum(docs[a["source"]].count(a["text"]) > 1 for a in answers) == 3


def test_fixture_corruption_fails_before_parsing(tmp_path, monkeypatch):
    path = tmp_path / "untrusted.json"
    path.write_bytes(b"{}")
    monkeypatch.setattr(qa, "FIXTURE", path)
    with pytest.raises(ValueError, match="checksum"):
        qa._load()


def _resolve(uid):
    return {HIT["id"]: HIT}[uid]


def test_exact_occurrence_after_unicode_prefix():
    assert qa._score(POS, GOOD, INDEX, _resolve)["success"]
    first = deepcopy(GOOD)
    first["supports"][0].update(start=0, end=4)
    score = qa._score(POS, first, INDEX, _resolve)
    assert score["answer_em"] and score["verified_support"] and not score["success"]
    other = deepcopy(POS)
    other["answer"]["source"] = "memo-b"
    assert not qa._score(other, GOOD, INDEX, _resolve)["success"]


@pytest.mark.parametrize(
    "change",
    [
        {"answer": "echo [1]"},
        {"answer": "ECHO"},
        {"answer": "ECHO [2]"},
        {"answer": "ECHO [1] [1]"},
        {"citations": None},
        {"citations": [HIT, HIT]},
        {"citations": [{**HIT, "id": "unknown"}]},
        {"citations": [{**HIT, "source": "forged"}]},
        {"citations": [{**HIT, "version": 2}]},
        {"citations": [{**HIT, "collection": "elsewhere"}]},
        {"citations": [{**HIT, "meta": {"char_start": 1, "char_end": len(BODY)}}]},
        {"supports": []},
        {"supports": GOOD["supports"] * 2},
        {"supports": [{**GOOD["supports"][0], "quote": "echo"}]},
        {"supports": [{**GOOD["supports"][0], "citation": True}]},
        {"supports": [{**GOOD["supports"][0], "end": 8}]},
    ],
)
def test_wrong_answer_or_broken_citations_fail(change):
    assert not qa._score(POS, {**GOOD, **change}, INDEX, _resolve)["success"]


@pytest.mark.parametrize("change", [{"text": "swapped"}, {"is_current": False}])
def test_resolve_against_current_store(change):
    assert not qa._score(POS, GOOD, INDEX, lambda uid: {**HIT, **change})["success"]


def test_abstention_and_denominators():
    decline = qa._abstain(NEG["question"])
    correct = qa._score(NEG, decline, INDEX, _resolve)
    assert correct["success"] and not correct["answered"]
    for change in ({"answer": "guess"}, {"citations": [HIT]}, {"supports": GOOD["supports"]}):
        invalid = qa._score(NEG, {**decline, **change}, INDEX, _resolve)
        assert invalid["answered"] and not invalid["success"]
    report = qa._aggregate([qa._score(POS, decline, INDEX, _resolve), correct])
    assert report["primary"] == 0.5 and report["grounded_precision"] is None
    report = qa._aggregate([qa._score(q, GOOD, INDEX, _resolve) for q in (POS, NEG)])
    assert report["grounded_precision"] == report["primary"] == 0.5
    assert report["null"]["false_answer"] == 1


@pytest.mark.parametrize(
    "reader,opt_in,url,model",
    [
        ("quote", False, LOCAL, "demo"),
        ("fact", False, LOCAL, "demo"),
        ("fact", True, "", "demo"),
        ("fact", True, LOCAL.replace("127.0.0.1", "localhost"), "demo"),
        ("fact", True, LOCAL.replace("127.0.0.1", "[::1]"), "demo"),
        ("fact", True, LOCAL.replace("127.0.0.1", "example.org"), "demo"),
        ("fact", True, LOCAL.replace("8181", "65536"), "demo"),
        ("quote", True, LOCAL.replace("8181", "0"), "demo"),
        ("quote", True, LOCAL + "?query=1", "demo"),
        ("quote", True, LOCAL, "bad alias"),
        ("fact", True, LOCAL, "sk-test"),
        ("fact", True, LOCAL, "synthetic-key"),
        ("default", False, LOCAL, "demo"),
        ("span", True, LOCAL, "demo"),
        ("context", False, "", "demo"),
    ],
)
def test_reject_unapproved_transport_before_loading(monkeypatch, reader, opt_in, url, model):
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", url)
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", model)
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "synthetic-key")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "previous")
    monkeypatch.setattr(qa, "_load", lambda: pytest.fail("Loaded data before validating endpoint"))
    with pytest.raises(ValueError):
        qa.evaluate(reader, allow_local_quote=opt_in)
    assert os.environ["OMNIMIND_ANSWER_READER"] == "previous"


@pytest.mark.parametrize("reader", qa.READERS)
def test_aggregate_only_and_isolated_index(monkeypatch, capsys, reader):
    items = [POS, NEG, {**POS, "language": "zh"}, {**NEG, "language": "zh"}]
    calls, roots = [], []
    hit = {**HIT, "text": BODY, "meta": {"char_start": 0, "char_end": len(BODY)}}

    class Stub:
        encoder = SimpleNamespace(name="synthetic")

        def __init__(self, root):
            roots.append(root.parent)
            assert os.environ["OMNIMIND_ENCODER"] == "local"
            assert os.environ["OMNIMIND_ANSWER_READER"] == reader
            assert not os.environ["OMNIMIND_RERANK_MODEL"]

        def ingest(self, who, path, collection, *, source, title):
            assert path.read_bytes() == BODY.encode()
            assert who == qa.WHO and collection == qa.COLLECTION and source == hit["source"]
            return {
                "id": hit["document_id"],
                "source": source,
                "version": 1,
                "segments": 1,
                "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
            }

        def segments(self, who, uid, *, limit):
            assert uid == hit["document_id"] and limit == 2
            return [hit]

        def answer(self, who, query, *, collection, limit):
            assert who == qa.WHO and collection == qa.COLLECTION and limit == 6
            calls.append(query)
            if query == NEG["question"]:
                return qa._abstain(query)
            support = {**GOOD["supports"][0], "start": 7, "end": 11}
            return {**GOOD, "citations": [hit], "supports": [support]}

        def evidence(self, who, uid):
            assert who == qa.WHO and uid == hit["id"]
            return hit

        def close(self):
            assert roots[0].exists()

    local = reader in {"quote", "fact"}
    monkeypatch.setattr(qa, "_load", lambda: ({"memo-a": BODY}, items))
    monkeypatch.setattr(qa, "KnowledgeBase", Stub)
    monkeypatch.setattr(span_model, "verify_span_model", lambda: "test-span")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", LOCAL if local else "")
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "test-model")
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "synthetic-key")
    monkeypatch.setenv("OMNIMIND_SPAN_MIN_MARGIN", "8.0")
    monkeypatch.setenv("OMNIMIND_ENCODER", "previous")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "previous")
    report = qa.evaluate(reader, allow_local_quote=local)
    assert report["primary"] == 1.0 and report["answered_count"] == 2
    assert report["correct_span_count"] == report["correct_abstention_count"] == 2
    assert all(report["by_language"][lang]["questions"] == 2 for lang in ("en", "zh"))
    assert ("span_model" in report) == (reader in {"span", "quote"})
    assert ("answer_model" in report) == local
    assert calls == [q["question"] for q in items]
    assert not roots[0].exists()
    assert os.environ["OMNIMIND_ENCODER"] == os.environ["OMNIMIND_RERANK_MODEL"] == "previous"
    assert capsys.readouterr() == ("", "")
    raw = json.dumps(report, ensure_ascii=False, allow_nan=False)
    for value in ("Synthetic", "ECHO", "memo-a", "hit-a", "synthetic-key", LOCAL):
        assert value not in raw


def test_output_cannot_overwrite_fixture(monkeypatch, tmp_path):
    path = tmp_path / "fixture.json"
    path.write_bytes(b"unchanged")
    monkeypatch.setattr(qa, "FIXTURE", path)
    monkeypatch.setattr(qa, "evaluate", lambda *a, **kw: pytest.fail("Unsafe output"))
    monkeypatch.setattr(sys, "argv", ["business_qa", "--output", str(path)])
    with pytest.raises(SystemExit, match="2"):
        qa.main()
    assert path.read_bytes() == b"unchanged"
