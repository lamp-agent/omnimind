"""Exercise production dual retrieval on generated pictures and synthetic vectors."""

from __future__ import annotations

import json
import os
import sys
from contextlib import closing
from io import BytesIO

import numpy as np
import pytest
from PIL import Image

from benchmarks import xm3600_catalog as catalog
from benchmarks import xm3600_dual_catalog as replay
from benchmarks import xm3600_fusion as fusion
from benchmarks import xm3600_zh as zh
from omnimind import core, e5, gemma
from omnimind._embeddings.dual import DualEncoder, dual_name
from omnimind.types import Segment


def _photo(i):
    buffer = BytesIO()
    Image.new("RGB", (39 + i, 35), (17 * i, 13, 71)).save(buffer, "JPEG")
    return buffer.getvalue()


def _matrices(width, scores):
    images = np.eye(len(scores), width, dtype=np.float32)
    weights = np.asarray(scores, dtype=np.float32)
    weights /= np.linalg.norm(weights)
    return images, np.stack([weights, weights[::-1], weights]) @ images


@pytest.fixture
def sample():
    gi, gq = _matrices(gemma.DIMENSION, [10, 98, 85, 3, 10, 12, 20, 33, 28, 27, 23, 50])
    ci, cq = _matrices(e5.DIMENSION, [92, 4, 85, 1, 20, 30, 40, 50, 60, 70, 75, 20])
    data = zh.Inputs(
        {f"private-photo-{i}": _photo(i) for i in range(len(gi))},
        {"q1": "秘密甲", "q2": "秘密乙", "q3": "秘密甲"},
        {"q1": "private-photo-2", "q2": "private-photo-9", "q3": "private-photo-0"},
    )
    return data, (gi, gq, ci, cq)


@pytest.fixture
def sealed(tmp_path, monkeypatch, sample):
    data, (gi, gq, ci, cq) = sample
    root, challenger, out = tmp_path / "original", tmp_path / "sealed", tmp_path / "catalog"
    root.mkdir()

    class Synthetic:
        def __init__(self, images, queries):
            self.images, self.queries = images, queries

        def encode(self, items):
            return self.images if items[0].image else self.queries

    model = {"encoder": zh.ENCODER, "batch_size": 4, **zh._sources()}
    _, ranking = zh._run(root, data, model, Synthetic(gi, gq))
    zh._write(root / "seal.json", {"protocol": zh.PROTOCOL, "model": model, "ranking": ranking})
    monkeypatch.setattr(fusion, "_encoder", lambda: Synthetic(ci, cq))
    monkeypatch.setattr(fusion, "version", lambda _: "synthetic")
    _, ranks, _ = fusion._rank(root, challenger, data, encoding=True)
    assert [ranks[k][0][0] for k in ("gemma", "challenger", "fusion")] == [1, 0, 2]
    monkeypatch.setattr(fusion, "_encoder", lambda: pytest.fail("unexpected model load"))
    monkeypatch.setattr(zh, "_rows", lambda _: ())
    monkeypatch.setattr(zh, "_load", lambda _: data)
    return root, challenger, out


def _adapter(data, gi, gq, ci, cq, questions):
    blobs = list(data.images.values())
    rows = replay.single._inputs(blobs)
    return replay._Replay(
        catalog._Recorded(rows, ci, questions, cq, originals=blobs),
        catalog._Recorded(rows, gi, questions, gq, originals=blobs),
    )


def test_independent_backend_input_and_joint_vector_checks(sample, monkeypatch):
    data, matrices = sample
    adapter = _adapter(data, *matrices, list(data.questions.values()))
    assert adapter.name == dual_name(zh.ENCODER)
    assert isinstance(adapter._backend, DualEncoder)
    first = Segment(modality="image", image=next(iter(data.images.values())))
    joint = adapter.encode([first])
    assert joint.shape == (1, 4352)
    assert joint[0, 0] == pytest.approx(2**-0.5)
    assert joint[0, e5.DIMENSION] == pytest.approx(2**-0.5)
    assert adapter.sources["e5"].i == adapter.sources["gemma"].i == 1
    adapter.sources["gemma"].originals = list(reversed(data.images.values()))
    with pytest.raises(ValueError, match="pixels differ"):
        adapter.encode([Segment(modality="image", image=list(data.images.values())[1])])
    original = DualEncoder.encode
    monkeypatch.setattr(DualEncoder, "encode", lambda backend, items: -original(backend, items))
    adapter = _adapter(data, *matrices, list(data.questions.values()))
    with pytest.raises(ValueError, match="Combined vector"):
        adapter.encode([first])


def test_cli_uses_raw_fusion_and_checks_both_encoders(sealed, monkeypatch, tmp_path):
    root, challenger, out = sealed
    cli = ["--root", str(root), "--challenger", str(challenger), "--out", str(out)]
    checks = []
    monkeypatch.setattr(zh, "_verify_trec", lambda gold, run, qids, rows: checks.append(len(rows)))
    monkeypatch.setattr(replay, "version", lambda _: "synthetic")
    monkeypatch.setenv("OMNIMIND_RERANK_MODEL", "forbidden")
    monkeypatch.setattr(sys, "argv", ["catalog", "rank", *cli])
    replay.main()
    assert not checks and os.environ["OMNIMIND_RERANK_MODEL"] == "forbidden"
    assert set(p.name for p in out.iterdir()) == {"manifest.json", "private.json"}
    manifest = json.loads((out / "manifest.json").read_bytes())
    seal = json.loads((challenger / "seal.json").read_bytes())
    assert "metrics" not in manifest
    assert manifest["raw_rank"] == seal["rankings"]["fusion"]
    assert manifest["rgb_sha256"] == seal["rankings"]["fusion"]["top10_sha256"]
    assert manifest["coverage"] == {
        "e5": {"images": 12, "queries": 3},
        "gemma": {"images": 12, "queries": 3},
        "dual": {"images": 12, "queries": 3},
        "full_gallery_queries": 3,
        "scored_pairs": 36,
    }
    assert manifest["vectors_sha256"]["e5"] == seal["vectors_sha256"]
    assert set(manifest["vectors_sha256"]["gemma"]) == {"images", "queries"}
    output = tmp_path / "aggregate.json"
    monkeypatch.setattr(sys, "argv", ["catalog", "score", *cli, "--output", str(output)])
    replay.main()
    report = json.loads(output.read_bytes())
    assert checks == [3, 3]
    assert report["metrics"]["raw"] == report["metrics"]["rgb"]
    assert report["metrics"]["raw"]["recall_at_1"] == round(2 / 3, 5)
    assert report["rgb_minus_raw"]["tied"] == 3
    assert report["rgb_vs_raw_different_top_ten"] == 0
    text = json.dumps(report, ensure_ascii=False)
    assert "private-photo" not in text and "秘密" not in text and tmp_path.name not in text


def test_official_trec_crosscheck(sealed):
    pytest.importorskip("pytrec_eval")
    replay.run(*sealed, False)
    report = replay.run(*sealed, True)
    assert report["metrics"]["rgb"]["recall_at_1"] == round(2 / 3, 5)


def test_dense_keeps_all_negative_dual_scores(sample, tmp_path, monkeypatch):
    data, (gi, gq, ci, cq) = sample
    question = next(iter(data.questions.values()))
    adapter = _adapter(data, gi, -gq[:1], ci, -cq[:1], [question])
    for key in list(os.environ):
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    with closing(core.KnowledgeBase(tmp_path / "index", encoder=adapter)) as kb:
        names = {}
        path = tmp_path / "photo.jpg"
        for i, blob in enumerate(data.images.values()):
            path.write_bytes(blob)
            doc = kb.ingest(catalog.EDITOR, path, "photos", source=f"item-{i}", title="—")
            names[doc["id"]] = i
        hits = kb.search(
            catalog.READER,
            question,
            collection="photos",
            modalities=["image"],
            mode="dense",
            limit=10,
        )
    expected = -(gi @ gq[0] + ci @ cq[0]) / 2
    assert (expected < 0).all()
    assert [names[h["document_id"]] for h in hits] == list(np.argsort(-expected)[:10])
    assert adapter.coverage() == replay._expected(12, 1)


def test_rejects_missing_similarity_coverage(sealed, monkeypatch):
    def skipped(self, rows, queries):
        return self._backend.similarities(rows, queries)

    monkeypatch.setattr(replay._Replay, "similarities", skipped)
    with pytest.raises(ValueError, match="coverage"):
        replay.run(*sealed, False)
    assert not (sealed[-1] / "manifest.json").exists()


def test_score_rechecks_coverage_before_targets(sealed, monkeypatch):
    replay.run(*sealed, False)
    path = sealed[-1] / "manifest.json"
    manifest = json.loads(path.read_bytes())
    manifest["coverage"]["gemma"]["queries"] -= 1
    zh._write(path, manifest)
    monkeypatch.setattr(zh, "_evaluate", lambda *a, **kw: pytest.fail("unexpected scoring"))
    with pytest.raises(ValueError, match="coverage"):
        replay.run(*sealed, True)


def test_rejects_whitespace_before_catalog(sample, tmp_path):
    data, matrices = sample
    questions = list(data.questions.values())
    questions[-1] += " "
    with pytest.raises(ValueError, match="whitespace"):
        replay._catalog(tmp_path, list(data.images.values()), [{}] * 12, matrices, questions)
