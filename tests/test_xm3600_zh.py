"""Small generated fixtures only. No network, model, or test shard required."""

import io
import json
import math

import numpy as np
import pytest
from PIL import Image

from benchmarks import xm3600_zh as zh


def _photo(color, fmt="PNG"):
    out = io.BytesIO()
    Image.new("RGB", (5, 3), color).save(out, fmt)
    return out.getvalue()


def _row(key, blob):
    return {"image_id": key, "image": {"bytes": blob}, "captions": ["例子", " 例子 "]}


def test_shard_verified_before_arrow(tmp_path, monkeypatch):
    path = tmp_path / "sample"
    path.write_bytes(b"bad")
    monkeypatch.setattr(zh, "SIZE", 3)
    with pytest.raises(ValueError, match="checksum"):
        list(zh._rows(path))


def test_caption_duplicates_and_assignments(monkeypatch):
    import hashlib

    blob = _photo("blue")
    rows = [_row("a", blob)]
    monkeypatch.setattr(
        zh,
        "PROTOCOL",
        {
            "images": 1,
            "queries": 2,
            "unique_trimmed_queries": 1,
            "images_sha256": zh._digest([["corpus-a", hashlib.sha256(blob).hexdigest()]]),
            "queries_and_qrels_sha256": zh._digest(
                [["query-a-0", "例子", "corpus-a"], ["query-a-1", " 例子 ", "corpus-a"]]
            ),
        },
    )
    data = zh._load(rows, check_pixels=True)
    assert list(data.questions.values()) == ["例子", " 例子 "]
    assert data.targets == {"query-a-0": "corpus-a", "query-a-1": "corpus-a"}
    rows[0]["captions"].reverse()
    with pytest.raises(ValueError, match="fingerprint"):
        zh._load(rows)


@pytest.mark.parametrize(
    "key,color,fmt,pattern",
    [
        ("a", "blue", "PNG", "Repeated image ID"),
        ("b", "red", "PNG", "Repeated image ID"),
        ("b", "red", "BMP", "RGB"),
    ],
)
def test_duplicate_images(key, color, fmt, pattern):
    with pytest.raises(ValueError, match=pattern):
        zh._load([_row("a", _photo("red")), _row(key, _photo(color, fmt))], check_pixels=True)


def _matrix(n):
    return np.eye(n, 768, dtype=np.float32)


def test_full_signed_cosines_trec_ties_and_denominator():
    ids = [f"item-{i:02}" for i in range(11)]
    queries = _matrix(3)
    queries[1] *= -1
    ranks, info = zh._rank(ids, _matrix(11), queries)
    assert ranks[0] == [0, *range(10, 1, -1)]
    assert ranks[1] == [*range(10, 1, -1), 0]
    assert info["boundary_ties"] == 2
    gold = {"q0": ids[0], "q1": ids[1], "q2": ids[10]}
    assert zh._evaluate(ids, ranks, gold) == {
        "ndcg_at_10": round((1 + 1 / math.log2(3)) / 3, 5),
        "recall_at_1": 0.33333,
        "recall_at_5": 0.66667,
        "recall_at_10": 0.66667,
    }
    with pytest.raises(ValueError, match="Incomplete"):
        zh._evaluate(ids, ranks[:1], gold)
    with pytest.raises(ValueError, match="distinct"):
        zh._evaluate(ids, [[0] * 10] * 3, gold)


@pytest.mark.parametrize("bad", [float("nan"), float("inf"), 0, 0.9])
def test_invalid_vectors(bad):
    matrix = _matrix(10)
    matrix[4, 4] = bad
    with pytest.raises(ValueError, match="normalized"):
        zh._rank(list(map(str, range(10))), matrix, _matrix(1))


def test_dimensions_and_gallery_coverage():
    ids = list("abcdefghij")
    for bad in (_matrix(10)[:, :-1], _matrix(10).astype(np.float64), _matrix(9)):
        with pytest.raises(ValueError, match="normalized"):
            zh._rank(ids, bad, _matrix(1))
    with pytest.raises(ValueError, match="gallery"):
        zh._evaluate(ids, [list(range(10))], {"query": "absent"})


def test_trec_crosscheck():
    pytest.importorskip("pytrec_eval")
    ids = list("abcdefghijk")
    gold = {f"q{n}": key for n, key in enumerate(ids)}
    ranks = [list(range(10)) for _ in ids]
    assert zh._evaluate(ids, ranks, gold, verify=True)["recall_at_10"] == round(10 / 11, 5)


class FakeEncoder:
    def __init__(self):
        self.calls = []

    def encode(self, inputs):
        self.calls.append(inputs)
        return _matrix(len(inputs))


def test_private_checkpoints_resume_and_no_leaks(tmp_path, monkeypatch):
    data = zh.Inputs(
        images={f"private-image-{i}": bytes([i]) for i in range(33)},
        questions={"private-query": "private text"},
        targets={"private-query": "private-image-0"},
    )
    fake = FakeEncoder()
    model = {"encoder": zh.ENCODER, "batch_size": 4, **zh._sources()}
    (tmp_path / "pause").touch()
    with pytest.raises(SystemExit) as paused:
        zh._run(tmp_path, data, model, fake)
    assert paused.value.code == 75
    (tmp_path / "pause").unlink()
    _, checks = zh._run(tmp_path, data, model, fake)
    assert [len(batch) for batch in fake.calls] == [32, 1, 1]
    assert all(
        not seg.text and seg.image and not seg.meta for batch in fake.calls[:2] for seg in batch
    )
    query = fake.calls[-1][0]
    assert query.meta == {"is_query": True} and not query.image and query.text == "private text"
    (tmp_path / "query-00000.npz").unlink()
    with pytest.raises(ValueError, match="Incomplete"):
        zh._run(tmp_path, data, model)
    assert zh._run(tmp_path, data, model, fake)[1] == checks and len(fake.calls) == 4
    with pytest.raises(ValueError, match="digest"):
        zh._run(tmp_path, data, {**model, "batch_size": 8}, fake)
    monkeypatch.setattr(zh, "_verify_trec", lambda *args: None)
    monkeypatch.setattr(zh, "version", lambda name: "test")
    seal = {"protocol": zh.PROTOCOL, "model": model, "ranking": checks}
    zh._write(tmp_path / "seal.json", seal)
    report = zh.score(tmp_path, data)
    assert "private" not in json.dumps(report)
    checks["top10_sha256"] = "invalid"
    zh._write(tmp_path / "seal.json", seal)
    with pytest.raises(ValueError, match="Ranking"):
        zh.score(tmp_path, data)
