"""Synthetic fixtures only. Neither neural inference nor the real gallery is needed."""

import hashlib
import json
import sys

import numpy as np
import pytest

from benchmarks import gallery_transfer as transfer


def _fixture(n):
    rows = []
    for i in range(n):
        raw = b"\xff\xd8synthetic" + bytes([i]) + b"\xff\xd9"
        rows.append(
            {
                "image": {"bytes": raw},
                **{f"caption_{j}": f" private-{i} " for j in range(5)},
            }
        )
    return rows


@pytest.fixture
def small(monkeypatch):
    rows = _fixture(12)
    sha = transfer.zh._digest
    key = transfer.vision._key
    protocol = {
        **transfer.PROTOCOL,
        "images": 12,
        "queries": 60,
        "distinct_trimmed_queries": 12,
        "images_sha256": sha(
            [
                [key("photo", i), hashlib.sha256(row["image"]["bytes"]).hexdigest()]
                for i, row in enumerate(rows)
            ]
        ),
        "queries_and_qrels_sha256": sha(
            [[key("text", i), f"private-{i // 5}", key("photo", i // 5)] for i in range(60)]
        ),
    }
    monkeypatch.setattr(transfer, "PROTOCOL", protocol)
    return rows


def test_frozen_hypothesis():
    assert transfer.METHODS == ("cosine", "both_half", "query_quarter", "query_half")
    assert transfer.RULE["primary"] == "both_half"
    assert transfer.RULE["metric"] == "ndcg_at_10"
    assert transfer.RULE["seed"] == 20261213
    assert transfer.RULE["bootstrap_draws"] == 5000
    assert transfer.PROTOCOL["images"] == 1000
    assert transfer.PROTOCOL["queries"] == 5000
    assert transfer.PROTOCOL["distinct_trimmed_queries"] == 4993


def test_original_bytes_and_caption_slots(small):
    photos, texts = transfer._load(small)
    assert photos == [row["image"]["bytes"] for row in small]
    assert texts == [f"private-{i // 5}" for i in range(60)]
    assert transfer._load(small, keep_images=False) == ([], texts)
    with pytest.raises(ValueError, match="fingerprint"):
        transfer._load(list(reversed(small)))


@pytest.mark.parametrize("damage", ["duplicate", "missing", "different", "empty", "short"])
def test_invalid_inputs(small, damage):
    if damage == "duplicate":
        small[3]["image"] = small[4]["image"]
    if damage == "missing":
        small[0]["image"] = None
    if damage == "different":
        small[5]["caption_0"] = "different text"
    if damage == "empty":
        small[1]["caption_2"] = "  "
    if damage == "short":
        small.pop()
    with pytest.raises(ValueError):
        transfer._load(small)


@pytest.mark.parametrize("phase", ["audit", "encode", "rank", "score"])
def test_reject_shard_before_parsing_or_inference(tmp_path, monkeypatch, phase):
    path = tmp_path / "shard"
    path.write_bytes(b"tampered")
    monkeypatch.setattr(sys, "argv", ["transfer", phase, "--data", str(path)])
    with pytest.raises(ValueError, match="artifact"):
        transfer.main()
    assert path.read_bytes() == b"tampered"


def test_bootstrap_pairs_all_five_queries_per_photo():
    ids = list("abcdefghijkl")
    targets = {i: ids[i // 5] for i in range(60)}
    baseline = [[i, *[j for j in range(12) if j != i][:9]] for i in range(12) for _ in range(5)]
    primary = [list(range(1, 11))] * 5 + baseline[5:]
    result = transfer._paired(ids, targets, primary, baseline)
    assert result["clusters"] == 12
    for name in ("ndcg_at_10", "recall_at_1", "recall_at_5", "recall_at_10"):
        delta = result[name]
        assert delta["mean"] == pytest.approx(-1 / 12)
        assert delta["regressed_photos"] == 1
        assert delta["tied_photos"] == 11
        assert delta["ci95"][1] == 0
    reference = transfer.gallery._interval(ids, targets, primary, baseline)
    assert result["ndcg_at_10"]["ci95"] == pytest.approx(reference["ci95"])
    with pytest.raises(ValueError, match="five"):
        transfer._paired(ids, dict(list(targets.items())[:-1]), primary, baseline)
    with pytest.raises(ValueError, match="distinct"):
        transfer._paired(ids, targets, [[0] * 10] * 60, baseline)


class Fake:
    name = transfer.zh.ENCODER

    def __init__(self):
        self.batches = []

    def encode(self, segments):
        self.batches.append(segments)
        values = np.zeros((len(segments), 768), dtype=np.float32)
        for i, seg in enumerate(segments):
            j = seg.image[-3] if seg.image else int(seg.text.split("-")[1])
            values[i, j] = 1
        return values


def test_pause_resume_input_isolation_and_corruption(tmp_path, small):
    fake = Fake()
    identity = transfer._identity()
    photos, _ = transfer._load(small)
    sentinel = tmp_path / "image-00000.npz"
    sentinel.write_bytes(b"unrelated")
    (tmp_path / "pause").touch()
    with pytest.raises(SystemExit) as stop:
        transfer._blocks(tmp_path, identity, "image", photos, fake)
    assert stop.value.code == 75 and not fake.batches
    (tmp_path / "pause").unlink()
    values = transfer._blocks(tmp_path, identity, "image", photos, fake)
    assert [s.image for s in fake.batches[0]] == photos
    assert all(s.text == "" and not s.meta for s in fake.batches[0])
    assert sentinel.read_bytes() == b"unrelated"
    assert np.array_equal(values, transfer._blocks(tmp_path, identity, "image"))
    with pytest.raises(ValueError, match="digest"):
        transfer._blocks(tmp_path, {**identity, "batch_size": 8}, "image")
    checkpoint = tmp_path / "flickr8k-image-00000.npz"
    with np.load(checkpoint, allow_pickle=False) as saved:
        digest = saved["digest"].item()
    np.savez(checkpoint, vectors=values[::-1], digest=digest)
    with pytest.raises(ValueError, match="digest"):
        transfer._blocks(tmp_path, identity, "image")
    checkpoint.unlink()
    with pytest.raises(ValueError, match="Missing"):
        transfer._blocks(tmp_path, identity, "image")


def test_sealed_workflow_without_neural_model(tmp_path, small, monkeypatch):
    fake = Fake()
    shard = tmp_path / "input.parquet"
    shard.write_bytes(b"verified fixture")
    weight = tmp_path / "model.safetensors"
    weight.write_bytes(b"fake weights")
    monkeypatch.setattr(transfer.vision, "N_BYTES", shard.stat().st_size)
    monkeypatch.setattr(transfer.vision, "SHA256", transfer.zh._sha(shard))
    monkeypatch.setattr(transfer, "_rows", lambda path: iter(small))
    monkeypatch.setattr(transfer, "_runtime", lambda: {"device": "synthetic"})
    monkeypatch.setattr(transfer.gemma, "GemmaEncoder", lambda: fake)
    monkeypatch.setenv("OMNIMIND_GEMMA_PATH", str(tmp_path))
    for name in ("OMNIMIND_GEMMA_BATCH_SIZE", "OMNIMIND_GEMMA_DTYPE", "HF_HUB_OFFLINE"):
        monkeypatch.setenv(name, "test")
    monkeypatch.setattr(transfer.zh, "_verify_trec", lambda *args: None)
    monkeypatch.setattr(transfer, "version", lambda _: "test")

    def phase(name):
        monkeypatch.setattr(
            sys, "argv", ["transfer", name, "--root", str(tmp_path), "--data", str(shard)]
        )
        transfer.main()

    with pytest.raises(ValueError, match="snapshot"):
        phase("encode")
    monkeypatch.setattr(transfer, "WEIGHTS", transfer.zh._sha(weight))
    phase("encode")
    phase("encode")
    assert len(fake.batches) == 2
    assert all(s.meta == {"is_query": True} and not s.image for s in fake.batches[1])
    assert not (tmp_path / "flickr8k-rank.json").exists()
    phase("rank")
    seal = tmp_path / "flickr8k-rank.json"
    assert "metrics" not in json.loads(seal.read_bytes())
    phase("score")
    result = (tmp_path / "flickr8k-report.json").read_text()
    assert "private-" not in result and "synthetic" in result
    report = json.loads(result)
    assert set(report["metrics"]) == set(transfer.METHODS)
    assert report["metrics"]["cosine"]["recall_at_1"] == 1
    assert report["primary_minus_cosine"]["ndcg_at_10"]["ci95"] == [0, 0]
    seal.write_text("{}")
    with pytest.raises(ValueError, match="Ranking"):
        phase("score")
    with pytest.raises(ValueError, match="different seal"):
        phase("rank")
    monkeypatch.setattr(transfer, "WEIGHTS", "changed")
    with pytest.raises(ValueError, match="Protocol"):
        phase("rank")
