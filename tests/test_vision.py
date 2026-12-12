"""Offline tests for the public image and caption benchmark."""

import hashlib
import json
import math

import pytest
from PIL import Image

from benchmarks import vision


def test_fixed_smoke_subset():
    sample = vision._sample(100)
    assert hashlib.sha256(",".join(map(str, sample)).encode()).hexdigest() == (
        "c87c0311fe8deec77d7a2df38a6b6fcf96665cc2b3a8aa0bbd9e1e3a4a8456f5"
    )
    assert len(set(sample)) == 100
    assert sorted(vision._sample(1000)) == list(range(1000))
    with pytest.raises(ValueError):
        vision._sample(12)


def test_coverage_and_first_of_multiple_relevant_results():
    scores = vision._metrics(
        [
            (1, [1, 1, 1]),
            (3, [2, 3, 3]),
            (0, []),
            (5, [2] * 10 + [5]),
        ],
        gallery=5000,
        relevant=5,
    )
    assert scores["queries"] == 4
    assert scores["nonempty"] == 3
    assert scores["hits"] == {"1": 1, "5": 2, "10": 2}
    assert scores["R@1"] == 0.25
    assert scores["R@10"] == 0.5
    assert scores["MRR@10"] == 0.375
    random = scores["uniform_random_expectation"]
    assert random["R@1"] == 0.001
    assert random["R@10"] == pytest.approx(1 - math.comb(4990, 5) / math.comb(5000, 5), abs=1e-6)
    with pytest.raises(ValueError):
        vision._metrics([], 1000, 1)


def test_offline_by_default_and_verify_before_read(tmp_path, monkeypatch):
    monkeypatch.setattr(vision.httpx, "stream", lambda *a, **kw: pytest.fail("network access"))
    with pytest.raises(FileNotFoundError):
        vision._data_file(tmp_path, False)
    data = b"pinned"
    original = tmp_path / "flickr8k-test.parquet"
    original.write_bytes(data)
    monkeypatch.setattr(vision, "SHA256", hashlib.sha256(data).hexdigest())
    monkeypatch.setattr(vision, "N_BYTES", len(data))
    assert vision._data_file(tmp_path, True) == original
    original.write_bytes(b"broken")
    with pytest.raises(ValueError, match="SHA-256"):
        vision._data_file(tmp_path, True)
    assert original.read_bytes() == b"broken"


def test_download_and_corrupt_payload_never_published(tmp_path, monkeypatch):
    from contextlib import contextmanager

    import httpx

    expected = b"verified"

    @contextmanager
    def stream(*args, **kwargs):
        assert args == ("GET", vision.URL)
        yield httpx.Response(200, request=httpx.Request("GET", vision.URL), content=expected)

    monkeypatch.setattr(vision.httpx, "stream", stream)
    monkeypatch.setattr(vision, "N_BYTES", len(expected))
    with pytest.raises(ValueError, match="SHA-256"):
        vision._data_file(tmp_path, True)
    assert not list(tmp_path.iterdir())
    monkeypatch.setattr(vision, "SHA256", hashlib.sha256(expected).hexdigest())
    assert vision._data_file(tmp_path, True).read_bytes() == expected


def test_real_two_way_knowledge_base_and_no_label_leaks(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_VLM_URL", "invalid-enrichment-setting")
    examples = []
    for i, color in enumerate(("red", "blue")):
        path = tmp_path / f"private-{i}.jpg"
        Image.new("RGB", (64, 64), color).save(path)
        examples.append(vision.Example(i, path, (f"A {color} panel",) * 5))
    for direction in vision.DIRECTIONS:
        scores = vision._evaluate(examples, tmp_path, direction)
        assert scores["R@1"] == 1
        assert scores["gallery"] == (2 if direction == "text-to-image" else 10)
        assert scores["queries"] == (10 if direction == "text-to-image" else 2)
        assert "panel" not in json.dumps(scores) and "private" not in json.dumps(scores)


def test_reject_repeated_id_and_incomplete_gallery(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    one = vision.Example(0, tmp_path / "a.jpg", ("caption",) * 5)
    short = vision.Example(1, tmp_path / "b.jpg", ("caption",))
    for direction, last in zip(vision.DIRECTIONS, (one, short), strict=True):
        with pytest.raises(ValueError, match="unique row"):
            vision._evaluate([one, last], tmp_path, direction)
