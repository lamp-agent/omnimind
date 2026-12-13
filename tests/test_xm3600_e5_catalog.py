"""Small generated photos, synthetic unit vectors and real local catalog replay."""

from __future__ import annotations

import json
import os
import sys
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from benchmarks import xm3600_e5_catalog as replay
from benchmarks import xm3600_fusion as fusion
from benchmarks import xm3600_zh as zh
from omnimind import core, e5
from omnimind._media import common, documents


def _photo(i):
    buffer = BytesIO()
    Image.new("RGB", (42 + i, 33), (17 * i, 33, 70)).save(buffer, "JPEG")
    return buffer.getvalue()


def _matrices(width):
    images = np.eye(11, width, dtype=np.float32)
    weights = np.arange(1, 12, dtype=np.float32)
    weights /= np.linalg.norm(weights)
    queries = np.stack([weights, weights[::-1], weights]) @ images
    return images, queries


@pytest.fixture
def data():
    return zh.Inputs(
        {f"private-photo-{i}": _photo(i) for i in range(11)},
        {"q1": "秘密甲", "q2": "秘密乙", "q3": "秘密甲"},
        {"q1": "private-photo-10", "q2": "private-photo-0", "q3": "private-photo-9"},
    )


@pytest.fixture
def sealed(tmp_path, monkeypatch, data):
    root, challenger, out = tmp_path / "original", tmp_path / "sealed", tmp_path / "catalog"
    root.mkdir()

    class Synthetic:
        def __init__(self, width):
            self.matrices = _matrices(width)

        def encode(self, items):
            return self.matrices[0 if items[0].image else 1]

    model = {"encoder": zh.ENCODER, "batch_size": 4, **zh._sources()}
    _, ranking = zh._run(root, data, model, Synthetic(768))
    zh._write(root / "seal.json", {"protocol": zh.PROTOCOL, "model": model, "ranking": ranking})
    monkeypatch.setattr(fusion, "_encoder", lambda: Synthetic(e5.DIMENSION))
    monkeypatch.setattr(fusion, "version", lambda pkg: "synthetic")
    fusion._rank(root, challenger, data, encoding=True)
    monkeypatch.setattr(fusion, "_encoder", lambda: pytest.fail("unexpected model load"))
    monkeypatch.setattr(zh, "_rows", lambda _: ())
    monkeypatch.setattr(zh, "_load", lambda _: data)
    return root, challenger, out


def test_real_hybrid_catalog_cli_and_aggregate_only(sealed, monkeypatch, tmp_path):
    root, challenger, out = sealed
    direct = core.KnowledgeBase.search
    seen = []

    def search(kb, who, question, **kwargs):
        assert kb.encoder.name == e5.NAME and kb._rgb_images
        assert kb._retriever._budget == 128 * 1024**2
        assert kwargs["mode"] == "hybrid" and kwargs["modalities"] == ["image"]
        assert "OMNIMIND_RERANK_MODEL" not in os.environ
        seen.append(question)
        return direct(kb, who, question, **kwargs)

    monkeypatch.setattr(core.KnowledgeBase, "search", search)
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "forbidden")
    checks = []
    monkeypatch.setattr(zh, "_verify_trec", lambda gold, run, qids, rows: checks.append(len(rows)))
    monkeypatch.setattr(replay, "version", lambda _: "synthetic")
    cli = ["--root", str(root), "--challenger", str(challenger), "--out", str(out)]
    monkeypatch.setattr(sys, "argv", ["catalog", "rank", *cli])
    replay.main()
    assert seen == ["秘密甲", "秘密乙", "秘密甲"] and not checks
    assert os.environ["OMNIMIND_RERANK_MODEL"] == "forbidden"
    assert set(p.name for p in out.iterdir()) == {"manifest.json", "private.json"}
    manifest = json.loads((out / "manifest.json").read_bytes())
    assert "metrics" not in manifest
    with pytest.raises(ValueError, match="fresh"):
        replay.run(*sealed, False)
    report = tmp_path / "summary.json"
    monkeypatch.setattr(sys, "argv", ["catalog", "score", *cli, "--output", str(report)])
    replay.main()
    result = json.loads(report.read_bytes())
    assert checks == [3, 3] and len(seen) == 3
    assert result["metrics"]["rgb"] == result["metrics"]["raw"]
    assert result["metrics"]["rgb"]["recall_at_1"] == round(2 / 3, 5)
    assert result["rgb_minus_raw"] == {"mean": 0, "improved": 0, "regressed": 0, "tied": 3}
    assert result["rgb_vs_raw_different_top_ten"] == 0
    text = json.dumps(result, ensure_ascii=False)
    assert "private-photo" not in text and "秘密" not in text and tmp_path.name not in text


def test_official_trec_crosscheck(sealed):
    pytest.importorskip("pytrec_eval")
    replay.run(*sealed, False)
    result = replay.run(*sealed, True)
    assert result["metrics"]["raw"]["ndcg_at_10"] == round((2 + 1 / np.log2(3)) / 3, 5)
    assert result["metrics"]["rgb"]["recall_at_10"] == 1


@pytest.mark.parametrize("text", [" 甲", "乙\n", "\u3000丙"])
def test_whitespace_rejected_before_ranking(data, tmp_path, monkeypatch, text):
    data.questions["q2"] = text
    monkeypatch.setattr(zh, "_rows", lambda _: ())
    monkeypatch.setattr(zh, "_load", lambda _: data)
    monkeypatch.setattr(fusion, "_rank", lambda *a, **kw: pytest.fail("unexpected vector replay"))
    with pytest.raises(ValueError, match="whitespace"):
        replay.run(tmp_path, tmp_path / "sealed", tmp_path / "out", False)


@pytest.mark.parametrize("failure", ["preview", "pixels", "query"])
def test_last_preview_and_exact_model_inputs(data, tmp_path, monkeypatch, failure):
    blobs, questions = list(data.images.values()), list(data.questions.values())
    images, queries = _matrices(e5.DIMENSION)
    rows = replay._inputs(blobs)
    if failure == "preview":
        rows[-1]["jpeg_sha256"] = "incorrect"
        pattern = "Stored JPEG"
    elif failure == "pixels":
        bad = common.rgb_bytes(Image.new("RGB", (42, 33), (1, 2, 3)))
        monkeypatch.setattr(documents, "rgb_bytes", lambda _: bad)
        pattern = "pixels differ"
    else:
        original = core.KnowledgeBase.search

        def different(kb, who, text, **kwargs):
            return original(kb, who, text + "改", **kwargs)

        monkeypatch.setattr(core.KnowledgeBase, "search", different)
        pattern = "Unexpected query"
    with pytest.raises(ValueError, match=pattern):
        replay._catalog(tmp_path, blobs, rows, images, questions, queries)


@pytest.mark.parametrize("field", ["private", "manifest", "vectors"])
def test_incomplete_or_changed_run_rejected_before_labels(sealed, monkeypatch, field):
    replay.run(*sealed, False)
    _, challenger, out = sealed
    monkeypatch.setattr(zh, "_evaluate", lambda *a, **kw: pytest.fail("unexpected scoring"))
    if field == "vectors":
        (challenger / "query-00000.npz").unlink()
        pattern = "Incomplete E5"
    else:
        path = out / f"{field}.json"
        value = json.loads(path.read_bytes())
        if field == "private":
            value["rgb"][-1].reverse()
        else:
            value["inputs_sha256"] = "changed"
        zh._write(path, value)
        pattern = "changed"
    with pytest.raises(ValueError, match=pattern):
        replay.run(*sealed, True)


def test_per_query_gain_counts_and_rank_validation():
    first, second, miss = list(range(10)), [1, 0, *range(2, 10)], list(range(1, 11))
    result = replay._paired(
        list("abcdefghijk"),
        {"q1": "a", "q2": "a", "q3": "a"},
        [first, second, miss],
        [miss, first, miss],
    )
    assert result["mean"] == pytest.approx(1 / np.log2(3) / 3)
    assert [result[key] for key in ("improved", "regressed", "tied")] == [1, 1, 1]
    for invalid in (first[:-1], [False, *first[1:]], [11, *first[1:]], [1] * 10):
        with pytest.raises(ValueError, match="top tens"):
            replay._validate([invalid], 1, 11)
