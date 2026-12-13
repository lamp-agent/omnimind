"""Label-free unit tests for page representation, exact ranking and score isolation."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks import vidore_gemma as gemma
from benchmarks import vidore_score
from omnimind.retrieval import _score_block


def _rows():
    pages = [{"corpus_id": i, "markdown": "  " if i == 0 else f"page {i}"} for i in range(12)]
    queries = [{"query_id": 81, "query": " question "}, {"query_id": 7, "query": "hello"}]
    # A shuffled stream must still align images, Markdown and page identifiers.
    images = [(i, str(i).encode()) for i in reversed(range(12))]
    return pages, queries, images


def _encode(batch):
    (segment,) = batch
    if segment.meta.get("is_query"):
        assert segment.text in ("hello", "question") and not segment.image
        vector = [1, 0] if segment.text == "hello" else [0, 1]
    elif segment.image:
        page = int(segment.image)
        if segment.text:
            assert segment.text == f"page {page}" and segment.modality == "pdf"
            vector = [0.5, 0.5]
        else:
            vector = [page + 1, 1]
    else:
        page = int(segment.text.split()[-1])
        vector = [1, page + 1]
    array = np.array([vector], dtype=np.float32)
    return array / np.linalg.norm(array)


def _scores():
    return gemma._encode(SimpleNamespace(encode=_encode), *_rows())


def test_page_views_and_missing_markdown():
    scores = _scores()
    assert scores["query_id"].tolist() == [7, 81]
    assert scores["corpus_id"].tolist() == list(range(12))
    assert scores["has_text"].tolist() == [False] + [True] * 11
    assert np.all(scores["markdown"][:, 0] == 0)
    assert np.all(scores["joint"][:, 0] == scores["image"][:, 0])
    assert np.all(scores["equal"] == (scores["image"] + scores["markdown"]) / 2)
    assert np.any(scores["equal"] != scores["joint"])
    runs, metadata = gemma._rank(scores)
    assert runs["image"]["7"][0] == 11
    assert runs["markdown"]["7"][0] == 1
    assert runs["markdown"]["81"][0] == 11
    assert runs["joint"]["7"] == list(range(10))
    assert metadata["joint"]["boundary_ties"] == 2


def test_signed_cosines_match_engine_and_keep_negatives_for_fusion():
    rng = np.random.default_rng(2)
    ids, qids = np.arange(32), np.arange(3)
    pages = rng.normal(size=(32, 768)).astype("f4")
    queries = rng.normal(size=(3, 768)).astype("f4")
    pages /= np.linalg.norm(pages, axis=1, keepdims=True)
    queries /= np.linalg.norm(queries, axis=1, keepdims=True)
    scores = gemma._similarities(ids, qids, np.ones(32, bool), queries, pages, -pages, pages)
    assert np.any(scores["image"] < 0)
    assert np.all(scores["equal"] == 0)
    for i, row in enumerate(scores["image"]):
        expected = dict(_score_block((ids, pages), queries[i : i + 1], len(ids)))
        assert expected == {j: float(value) for j, value in enumerate(row) if value > 1e-5}


def test_missing_or_duplicate_images_fail():
    pages, queries, images = _rows()
    kb = SimpleNamespace(encode=_encode)
    with pytest.raises(ValueError, match="Incomplete"):
        gemma._encode(kb, pages, queries, images[:-1])
    with pytest.raises(ValueError, match="repeated"):
        gemma._encode(kb, pages, queries, images + images[:1])


def test_labels_only_after_all_rankings_are_checked(tmp_path, monkeypatch):
    data_dir = tmp_path / "hr"
    run_dir = tmp_path / "cache"
    calls = []

    def evaluate(run, root, languages, *, require_complete):
        assert root == data_dir and languages == ("english",) and require_complete
        assert sorted(run) == ["7", "81"]
        assert all(len(set(row)) == 10 for row in run.values())
        calls.append(run)
        return {
            "dataset": "mock",
            "revision": "mock",
            "split": "test",
            "coverage": {},
            "overall": {},
        }

    monkeypatch.setattr(vidore_score, "evaluate", evaluate)
    gemma.seal(data_dir, run_dir, _scores(), {"encoder": "fixture"})
    assert not calls
    result = gemma.score(data_dir, run_dir)
    assert len(calls) == len(result["metrics"]) == 4
    assert result["blank_markdown"] == 1
    run_path = run_dir / "rankings" / "joint.json"
    original = run_path.read_bytes()
    run_path.write_bytes(b"{}")
    with pytest.raises(ValueError, match="checksum"):
        gemma.score(data_dir, run_dir)
    run_path.write_bytes(original)
    path = run_dir / "manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    manifest["rankings"]["joint"]["sha256"] = "0" * 64
    path.write_text(json.dumps(manifest), encoding="utf-8")
    with pytest.raises(ValueError, match="checksum"):
        gemma.score(data_dir, run_dir)
    (run_dir / "scores.npz").write_bytes(b"truncated")
    with pytest.raises(ValueError, match="stored scores"):
        gemma.score(data_dir, run_dir)
    assert len(calls) == 4
