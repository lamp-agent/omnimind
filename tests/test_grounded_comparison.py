"""Synthetic source pages and answers only. No real panels, models or services."""

import json
import os
import sqlite3
import sys
from contextlib import closing

import pytest

from benchmarks import grounded_comparison as paired
from benchmarks import grounded_qa as qa
from omnimind.answer import _abstain


def test_paired_counts_exact_tails_and_stratification():
    assert paired.exact_p(0, 0) == 1
    assert paired.exact_p(1, 8) == paired.exact_p(8, 1) == 20 / 512
    groups = [1, 0] * 5
    scores = dict(fact=[1] * 10, default=[0] * 10, span=groups, quote=[1] * 10)
    rows = paired.comparisons(groups, scores)
    assert rows["default"]["fact_wins"] == 10
    assert rows["default"]["holm_adjusted_p"] == 3 * 2 / 1024
    assert rows["span"]["answerable"]["both_pass"] == 5
    assert rows["span"]["null"]["fact_wins"] == 5
    # Constant within both classes. Unstratified draws would give an interval of nonzero width.
    assert rows["span"]["bootstrap_delta_ci95"] == [0.5, 0.5]
    assert rows["span"]["holm_adjusted_p"] == 2 * 2 / 32
    assert rows["quote"]["holm_adjusted_p"] == 1
    assert rows["quote"]["bootstrap_delta_ci95"] == [0, 0]
    loss = paired._paired([1, 0, 1, 0], [0, 0, 0, 1], [0, 1, 1, 1])
    assert loss["primary_delta_fact_minus_control"] == -0.5
    assert loss["control_wins"] == 2 and loss["both_fail"] == 1
    with pytest.raises(ValueError):
        paired.comparisons(groups, {**scores, "quote": [0]})
    with pytest.raises(ValueError):
        paired.comparisons(groups, {**scores, "quote": [2] * 10})


@pytest.fixture
def configured(monkeypatch, tmp_path):
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "http://127.0.0.1:1/v1/chat/completions")
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "synthetic-alias")
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "never-in-the-report")
    monkeypatch.setenv("OMNIMIND_SPAN_PATH", str(tmp_path / "dummy-model"))
    monkeypatch.setattr(paired, "find_spec", lambda name: object())
    monkeypatch.setattr(paired.span_model, "verify_span_model", lambda: "tinyroberta-squad2-int8")
    monkeypatch.setattr(qa, "select", lambda *a, **k: pytest.fail("Unexpected data selection"))


def test_configuration_before_data_access(configured, tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="local-quote"):
        paired.compare(tmp_path, local_quote=False)
    with monkeypatch.context() as m:
        m.setenv("OMNIMIND_ANSWER_URL", "https://example.invalid/v1/chat/completions")
        with pytest.raises(ValueError, match="loopback"):
            paired.compare(tmp_path, local_quote=True)
    with monkeypatch.context() as m:
        m.delenv("OMNIMIND_ANSWER_MODEL")
        with pytest.raises(ValueError, match="alias"):
            paired.compare(tmp_path, local_quote=True)
    with monkeypatch.context() as m:
        m.setattr(paired, "find_spec", lambda name: None)
        with pytest.raises(RuntimeError, match="PyArrow"):
            paired.compare(tmp_path, local_quote=True)
    monkeypatch.setattr(paired.span_model, "verify_span_model", lambda: "other")
    with pytest.raises(ValueError, match="TinyRoBERTa"):
        paired.compare(tmp_path, local_quote=True)


@pytest.fixture
def library(configured, tmp_path, monkeypatch):
    docs, items = {}, []
    folder = tmp_path / "corpus"
    folder.mkdir()
    for i in range(4):
        text = f"Invented passage {i}."
        key = qa._sha(text)
        docs[key] = text
        (folder / f"{key}.txt").write_bytes(text.encode())
        gold = [{"start": 0, "end": len(text), "text": text}] if i % 2 == 0 else []
        items.append({"question": f"synthetic-query-{i}", "document": key, "answers": gold})
    monkeypatch.setattr(qa, "PIN_C", qa._manifest(docs, {"test": items}))
    monkeypatch.setitem(qa.PANEL, "test", 2)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    root = tmp_path / "index-local"
    kb, index, _ = qa.build_index(tmp_path, root, panel="C")
    kb.close()
    return root, items, {digest: uid for uid, (digest, _) in index.items()}


@pytest.mark.parametrize("failure", ["wal", "object", "partial", "different"])
def test_reject_dirty_or_changed_catalog_before_selection(library, tmp_path, failure):
    root, _, _ = library
    if failure == "wal":
        (root / "catalog.sqlite3-wal").write_bytes(b"synthetic")
    elif failure == "object":
        next((root / "objects").glob("*.txt")).write_bytes(b"changed object")
    elif failure == "partial":
        with closing(sqlite3.connect(root / "catalog.sqlite3")) as db:
            db.execute("DELETE FROM vectors WHERE seq=(SELECT MIN(seq) FROM vectors)")
            db.commit()
    else:
        (root / ".nq-benchmark").write_text("other")
    with pytest.raises(ValueError):
        paired.compare(tmp_path, local_quote=True)


def test_interrupted_comparison_releases_copy_and_writes_no_report(library, tmp_path, monkeypatch):
    root, items, _ = library
    digest = paired._snapshot(root)
    output = tmp_path / "unpublished.json"

    def interrupted(kb, *args, **kwargs):
        if os.environ["OMNIMIND_ANSWER_READER"] == "default":
            raise RuntimeError("synthetic interruption")
        kb.first_hits = []
        return _abstain("test")

    monkeypatch.setattr(qa, "select", lambda *a, **k: ({}, {"test": items}))
    monkeypatch.setattr(qa.ObservedKB, "answer", interrupted)
    monkeypatch.setattr(
        sys,
        "argv",
        ["comparison", "--local-quote", "--work", str(tmp_path), "--output", str(output)],
    )
    with pytest.raises(RuntimeError, match="synthetic interruption"):
        paired.main()
    assert not output.exists() and not list(tmp_path.glob(".comparison-*"))
    assert "OMNIMIND_ANSWER_READER" not in os.environ
    assert paired._snapshot(root) == digest


def test_all_readers_real_evaluator_isolated_copies_and_no_trace(
    library, tmp_path, monkeypatch, capsys
):
    root, items, doc_ids = library
    original = paired._snapshot(root)
    seen = {}

    def select(source, *, panel, source_a, source_b):
        assert panel == "C" and source == tmp_path / "fake-c"
        assert source_a == tmp_path / "fake-a" and source_b == tmp_path / "fake-b"
        return {}, {"test": items}

    def answer(kb, who, question, *, collection, limit):
        assert who == qa.WHO and collection == qa.COLLECTION and limit == 6
        reader = os.environ["OMNIMIND_ANSWER_READER"]
        assert "OMNIMIND_RERANK_MODEL" not in os.environ
        assert "OMNIMIND_LAMP_CONFIG" not in os.environ
        assert ("OMNIMIND_ANSWER_API_KEY" in os.environ) == (reader in {"fact", "quote"})
        assert kb.root != root
        if reader not in seen:
            seen[reader] = kb.root
            assert not (kb.root / "touched").exists()
            (kb.root / "touched").touch()
        i = int(question.rsplit("-", 1)[1])
        hit = kb.segments(who, doc_ids[items[i]["document"]])[0]
        kb.first_hits = [hit]
        if i not in {"fact": [0, 2], "default": [], "span": [0, 1], "quote": [0, 2, 3]}[reader]:
            return _abstain(question)
        text = hit["text"]
        return {
            "answer": text + " [1]",
            "grounded": True,
            "citations": [hit],
            "supports": [{"citation": 1, "start": 0, "end": len(text), "quote": text}],
        }

    monkeypatch.setattr(qa, "select", select)
    monkeypatch.setattr(qa.ObservedKB, "answer", answer)
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "unrelated")
    monkeypatch.setenv("OMNIMIND_LAMP_CONFIG", "unrelated")
    output = tmp_path / "summary.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "comparison",
            "--local-quote",
            "--work",
            str(tmp_path),
            "--data",
            str(tmp_path / "fake-c"),
            "--source-a",
            str(tmp_path / "fake-a"),
            "--source-b",
            str(tmp_path / "fake-b"),
            "--output",
            str(output),
        ],
    )
    paired.main()
    assert list(seen) == list(paired.READERS) and len(set(seen.values())) == 4
    assert all(not p.exists() for p in seen.values())
    assert paired._snapshot(root) == original and not (root / "touched").exists()
    assert os.environ["OMNIMIND_RERANK_MODEL"] == "unrelated"
    assert list(tmp_path.glob("*.json")) == [output]
    raw = output.read_text(encoding="utf8")
    captured = capsys.readouterr()
    for value in ("synthetic-query", "Invented passage", "never-in-the-report", "127.0.0.1"):
        assert value not in raw + captured.out + captured.err
    results = json.loads(raw)
    assert results["readers"]["fact"]["primary"] == 1
    assert results["readers"]["span"]["primary"] == 0.5
    assert results["fact_vs_control"]["quote"]["fact_wins"] == 1
    assert results["fact_vs_control"]["default"]["primary_delta_fact_minus_control"] == 0.5
    with pytest.raises(SystemExit):
        paired.main()
