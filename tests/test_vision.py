"""Offline tests for the public image and caption benchmark."""

import hashlib
import json
import math

import numpy as np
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
    fast = vision._batched(examples, vision.DIRECTIONS)
    for direction in vision.DIRECTIONS:
        scores = vision._evaluate(examples, tmp_path, direction)
        assert {k: v for k, v in fast[direction].items() if not k.endswith("_seconds")} == {
            k: v for k, v in scores.items() if not k.endswith("_seconds")
        }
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


def test_dependency_reporting_does_not_require_a_gpu():
    assert "torch" not in vision._dependencies("local")
    neural = vision._dependencies("gemma")
    assert all(neural.get(name) for name in ("torch", "torchvision", "transformers", "python"))


def test_output_cannot_replace_cached_artifact(tmp_path, monkeypatch):
    source = tmp_path / "sample.parquet"
    source.write_bytes(b"source")
    monkeypatch.setattr(vision, "_data_file", lambda root, download: source)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    with pytest.raises(SystemExit):
        vision.main(["--output", str(source)])
    assert source.read_bytes() == b"source"


def test_batched_vectors_share_images_and_separate_caption_prompts(tmp_path, monkeypatch):
    batches = []

    class Probe:
        name = "probe"
        similarities = None

        def encode(self, segments):
            batches.append(segments)
            return np.ones((len(segments), 1), dtype=np.float32)

    monkeypatch.setattr(vision, "Encoder", Probe)
    path = tmp_path / "one.png"
    Image.new("RGB", (30, 24), "red").save(path)
    vision._batched([vision.Example(0, path, ("description",) * 5)], vision.DIRECTIONS)
    images, queries, docs = batches
    assert len(images) == 1 and images[0].image.startswith(b"\xff\xd8")
    assert not images[0].text
    assert len(queries) == len(docs) == 5
    assert all(q.meta["is_query"] is True for q in queries)
    assert all(s.meta["is_query"] is False for s in docs)


def test_batched_rank_combines_blocks_and_preserves_cutoff_and_ties():
    gallery = np.zeros((1029, 2), dtype=np.float32)
    gallery[1] = [0.4, 0]
    gallery[2] = [0.000001, 0]
    gallery[1024] = [1, 0]
    gallery[1025] = [0.4, 0]
    queries = np.array([[1, 0], [0, 1]], dtype=np.float32)
    assert list(vision._rank_vectors(gallery, queries, None)) == [[1024, 1, 1025], []]


def test_dense_replay_with_duplicate_payloads_and_roles():
    from types import SimpleNamespace

    from omnimind.types import Segment

    cache = vision._ReplayEncoder(SimpleNamespace(name="probe", similarities=None))
    doc = Segment(text="same")
    query = Segment(text="same", meta={"is_query": True})
    cache.remember([doc, query, doc], np.array([[1], [2], [3]]))
    assert cache.encode([doc, doc, query]).ravel().tolist() == [1, 3, 2]
    with pytest.raises(ValueError, match="unmatched"):
        cache.encode([doc])


def test_catalog_replay_checks_both_directions_and_fails_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    path = tmp_path / "red.png"
    Image.new("RGB", (50, 40), "red").save(path)
    examples = [vision.Example(0, path, ("red",) * 5)]
    ok = vision._batched(examples, vision.DIRECTIONS, tmp_path)
    assert all(item["catalog_replay_verified"] for item in ok.values())
    monkeypatch.setattr(vision, "_rank_vectors", lambda _m, queries, _s: iter([[]] * len(queries)))
    another = tmp_path / "other"
    another.mkdir()
    with pytest.raises(RuntimeError, match="disagrees"):
        vision._batched(examples, vision.DIRECTIONS, another)


def test_catalog_rounds_before_final_stable_sort():
    low = np.float32(0.25)
    high = np.nextafter(low, np.float32(1))
    assert high > low and round(float(low), 7) == round(float(high), 7)
    matrix = np.array([[low], [high]], dtype=np.float32)
    assert list(vision._rank_vectors(matrix, np.ones((1, 1), dtype=np.float32), None)) == [[0, 1]]
