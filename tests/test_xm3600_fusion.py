"""Synthetic XM3600 fixtures only. No dataset, external weights or GPU."""

from __future__ import annotations

import json
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from benchmarks import xm3600_fusion as fusion
from benchmarks import xm3600_zh as zh


class _Encoder:
    name = "fixture-e5/identity"

    def __init__(self, width):
        self.width = width
        self.calls = []

    def encode(self, segments):
        self.calls.append(segments)
        vectors = np.zeros((len(segments), self.width), dtype=np.float32)
        for i, segment in enumerate(segments):
            row = segment.image[0] if segment.image else int(segment.text.split()[-1])
            vectors[i, row] = 1
        return vectors


@pytest.fixture
def example(tmp_path, monkeypatch):
    root, directory = tmp_path / "reference", tmp_path / "other"
    root.mkdir()
    images = {f"secret-image-{i}": bytes([i]) for i in range(33)}
    questions = {f"secret-query-{i}": f"秘密 {i % len(images)}" for i in range(129)}
    targets = {q: f"secret-image-{i % len(images)}" for i, q in enumerate(questions)}
    data = zh.Inputs(images, questions, targets)
    model = {"encoder": zh.ENCODER, "batch_size": 4, "omnimind": "old", **zh._sources()}
    _, ranking = zh._run(root, data, model, _Encoder(768))
    zh._write(root / "seal.json", {"protocol": zh.PROTOCOL, "model": model, "ranking": ranking})
    encoder = _Encoder(3584)
    module = SimpleNamespace(NAME=encoder.name, E5Encoder=lambda: encoder)
    monkeypatch.setitem(sys.modules, "omnimind.e5", module)
    monkeypatch.setattr(fusion, "version", lambda pkg: "test")
    monkeypatch.setattr(fusion, "METHOD", {**fusion.METHOD, "draws": 61})
    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    return root, directory, data, encoder


def test_interruption_resume_and_offline_cli(example, monkeypatch, tmp_path):
    root, directory, data, encoder = example
    monkeypatch.setattr(zh, "_rows", lambda _: ())
    monkeypatch.setattr(zh, "_load", lambda _: data)
    cli = ["xm3600_fusion", "--root", str(root), "--challenger", str(directory)]
    monkeypatch.setattr(sys, "argv", [*cli, "encode"])
    original = encoder.encode

    def interrupted(segments):
        result = original(segments)
        (directory / "pause").touch()
        return result

    monkeypatch.setattr(encoder, "encode", interrupted)
    with pytest.raises(SystemExit) as stop:
        fusion.main()
    assert stop.value.code == 75 and len(encoder.calls) == 1
    assert (directory / "image-00000.npz").is_file()
    assert not (directory / "seal.json").exists()
    with pytest.raises(ValueError, match="before scoring"):
        fusion.score(root, directory, data)
    (directory / "pause").unlink()
    monkeypatch.setattr(encoder, "encode", original)
    fusion.main()
    assert [len(batch) for batch in encoder.calls] == [32, 1, 128, 1]
    images = [s for batch in encoder.calls[:2] for s in batch]
    queries = [s for batch in encoder.calls[2:] for s in batch]
    assert [s.image for s in images] == list(data.images.values())
    assert all(s.modality == "image" and not s.meta and not s.text for s in images)
    assert [s.text for s in queries] == list(data.questions.values())
    assert all(s.meta == {"is_query": True} and s.image is None for s in queries)
    frozen = (directory / "seal.json").read_bytes()
    assert "systems" not in json.loads(frozen)
    monkeypatch.setattr(fusion, "_encoder", lambda: pytest.fail("unexpected model load"))
    fusion.main()
    assert (directory / "seal.json").read_bytes() == frozen

    checks = []
    monkeypatch.setattr(zh, "_verify_trec", lambda gold, run, qids, rows: checks.append(len(rows)))
    monkeypatch.setattr(fusion, "version", lambda pkg: {"pytrec-eval-terrier": "test"}[pkg])
    output = tmp_path / "aggregate.json"
    monkeypatch.setattr(sys, "argv", [*cli, "score", "--output", str(output)])
    fusion.main()
    result = json.loads(output.read_bytes())
    assert checks == [129, 129, 129]
    assert set(result["systems"]) == {"gemma", "challenger", "fusion"}
    assert all(s["ndcg_at_10"] == 1 for s in result["systems"].values())
    assert result["rankings"] == json.loads(frozen)["rankings"]
    for value in (json.loads(frozen), result):
        text = json.dumps(value, ensure_ascii=False)
        assert "secret" not in text and "秘密" not in text and tmp_path.name not in text


def test_trec_rechecks_three_rankings_with_misses(example):
    pytest.importorskip("pytrec_eval")
    root, directory, data, _ = example
    data.targets["secret-query-0"] = "secret-image-1"
    data.targets["secret-query-1"] = "secret-image-9"
    fusion.encode(root, directory, data)
    report = fusion.score(root, directory, data)
    for stats in report["systems"].values():
        assert stats["recall_at_1"] == pytest.approx(127 / 129)
        assert stats["recall_at_10"] == pytest.approx(128 / 129)
        assert stats["ndcg_at_10"] == pytest.approx((127 + 1 / np.log2(3)) / 129)


@pytest.mark.parametrize("key", ["protocol", "encoder", "benchmark_sha256", "ranking"])
def test_rejects_altered_reference_before_loading_model(example, key):
    root, directory, data, encoder = example
    path = root / "seal.json"
    seal = json.loads(path.read_bytes())
    if key in seal:
        seal[key] = {}
    else:
        seal["model"][key] = "unexpected"
    zh._write(path, seal)
    with pytest.raises(ValueError, match="Gemma"):
        fusion.encode(root, directory, data)
    assert not encoder.calls and not directory.exists()


@pytest.mark.parametrize("field", ["rankings", "vectors_sha256", "source_sha256", "method"])
def test_rejects_changed_seal_before_scoring(example, field, monkeypatch):
    root, directory, data, _ = example
    fusion.encode(root, directory, data)
    path = directory / "seal.json"
    seal = json.loads(path.read_bytes())
    seal[field] = {}
    zh._write(path, seal)
    monkeypatch.setattr(fusion.photo_fusion, "evaluate", lambda *a, **kw: pytest.fail("scored"))
    with pytest.raises(ValueError, match="Sealed"):
        fusion.score(root, directory, data)


def test_checkpoint_digest_and_missing_sealed_block(example):
    root, directory, data, encoder = example
    fusion.encode(root, directory, data)
    path = directory / "image-00000.npz"
    with np.load(path, allow_pickle=False) as archive:
        vectors, digest = archive["vectors"], archive["digest"]
    np.savez(path, vectors=-vectors, digest=digest)
    with pytest.raises(ValueError, match="digest"):
        fusion.score(root, directory, data)
    path.unlink()
    with pytest.raises(ValueError, match="Incomplete"):
        fusion.encode(root, directory, data)
    assert len(encoder.calls) == 4


def test_rejects_wrong_encoder_and_changed_name(example, monkeypatch):
    root, directory, data, encoder = example
    monkeypatch.setattr(encoder, "name", "wrong")
    with pytest.raises(ValueError, match="identity"):
        fusion.encode(root, directory, data)
    assert not encoder.calls
    monkeypatch.setattr(encoder, "name", fusion._name())
    fusion.encode(root, directory, data)
    monkeypatch.setattr(sys.modules["omnimind.e5"], "NAME", "new-model")
    with pytest.raises(ValueError, match="identity"):
        fusion.score(root, directory, data)


def test_rejects_invalid_e5_vectors():
    good = np.eye(2, 3584, dtype=np.float32)
    for bad in [good.astype(np.float64), good[:, :-1], good * np.nan, good * 2, good[:1]]:
        with pytest.raises(ValueError, match="normalized"):
            fusion._check(bad, 2)


def test_streaming_reads_several_blocks_with_same_seal(example, monkeypatch):
    root, directory, data, encoder = example
    encoder.streaming = True
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    fusion.encode(root, directory, data)
    assert [len(batch) for batch in encoder.calls] == [33, 129]
    assert len(list(directory.glob("*.npz"))) == 4
    seal = json.loads((directory / "seal.json").read_bytes())
    assert seal["model"]["stream"] == "1"
    assert seal["model"]["resident_layers"] == "0"
    assert seal["model"]["encoder_sha256"] == fusion._sources()["encoder_sha256"]
    assert seal["model"]["safetensors"] == "test"
    original = fusion._sources()
    monkeypatch.setattr(fusion, "_sources", lambda: {**original, "stream_sha256": "different"})
    with pytest.raises(ValueError, match="identity"):
        fusion.encode(root, directory, data)


def test_paused_run_rejects_mixed_execution(example, monkeypatch):
    root, directory, data, encoder = example
    encoder.streaming = True
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    directory.mkdir()
    values = list(data.questions.values())
    model = fusion._model()
    fusion._blocks(directory, model, "query", values, lambda: encoder)
    assert [len(batch) for batch in encoder.calls] == [129]
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", "4")
    with pytest.raises(ValueError, match="identity"):
        fusion._blocks(directory, fusion._model(), "query", values, lambda: encoder)
    monkeypatch.delenv("OMNIMIND_E5_RESIDENT_LAYERS")
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "0")
    with pytest.raises(ValueError, match="identity"):
        fusion._blocks(directory, fusion._model(), "query", values, lambda: encoder)
    with pytest.raises(ValueError, match="short text"):
        fusion._blocks(directory, model, "query", ["长" * 171], lambda: encoder)
    (directory / "query-00000.npz").unlink()
    encoder.calls.clear()
    fusion._blocks(directory, model, "query", values, lambda: encoder)
    assert [len(batch) for batch in encoder.calls] == [128]
