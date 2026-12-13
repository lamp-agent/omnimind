"""Synthetic, offline checks for paired photo retrieval."""

import hashlib
import json
import math

import numpy as np
import pytest

from benchmarks.photo_fusion import evaluate, rank_matrices


def _scores(values, width):
    vectors = np.zeros((len(values), width), dtype=np.float32)
    vectors[:, 0] = values
    vectors[:, 1] = np.sqrt(1 - vectors[:, 0] ** 2)
    return vectors


def _matrices(a, b, n=1):
    return _scores(a, 768), _scores([1] * n, 768), _scores(b, 3), _scores([1] * n, 3)


def test_fuses_full_gallery_before_truncation_and_preserves_negative_scores():
    # A single shared image is ranked 11th separately, first by concatenation.
    a = [0.9] * 10 + [0.3] + [-1.0] * 10
    b = [-0.8] * 10 + [0.3] + [0.9] * 10
    matrices = _matrices(a, b)
    runs, _ = rank_matrices(*matrices)
    assert 10 not in runs["gemma"][0] and 10 not in runs["challenger"][0]
    assert runs["fusion"][0] == [10, *range(9, 0, -1)]
    gi, gq, ci, cq = matrices
    joined = np.hstack([gi, ci]) / np.sqrt(2)
    query = np.hstack([gq, cq]) / np.sqrt(2)
    scores = (joined @ query.T).ravel()
    assert runs["fusion"][0] == sorted(range(21), key=lambda i: (scores[i], i), reverse=True)[:10]
    result = evaluate(*matrices, [10])
    assert result["bootstrap"]["draws"] == 5000
    assert result["bootstrap"]["seed"] == 20261213
    assert result["bootstrap"]["clusters"] == 1
    assert result["comparisons"]["fusion_minus_gemma"]["ci97_5"] == [1.0, 1.0]
    assert result["comparisons"]["fusion_minus_challenger"]["ci97_5"] == [1.0, 1.0]
    assert result["comparisons"]["challenger_minus_gemma"]["ci95"] == [0.0, 0.0]


@pytest.mark.parametrize("m", [10, 12])
def test_document_id_ties_top_ten_hash_and_final_partial_batch(m):
    ids = [f"photo-{(i + 1) % m}" for i in range(m)]
    matrices = _matrices([0] * m, [0] * m, n=65)
    for matrix in matrices:
        matrix.flags.writeable = False
    runs, seals = rank_matrices(*matrices, document_ids=ids)
    order = sorted(range(m), key=ids.__getitem__, reverse=True)[:10]
    expected = [order] * 65
    digest = hashlib.sha256(json.dumps(expected, separators=(",", ":")).encode()).hexdigest()
    assert set(runs) == set(seals) == {"gemma", "challenger", "fusion"}
    changed = evaluate(*matrices, [0] * 65, draws=13, document_ids=ids)
    for name, rows in runs.items():
        assert rows == expected
        assert seals[name] == {"top10_sha256": digest, "boundary_ties": 65 if m > 10 else 0}
        assert changed["systems"][name]["top10_sha256"] == digest
    default, _ = rank_matrices(*matrices)
    assert default["fusion"][0] == list(reversed(range(m)))[:10]


def test_single_target_metrics_exactly_at_cutoffs_and_outside_top_ten():
    a = np.linspace(-1, 1, 11)
    result = evaluate(*_matrices(a, a, n=4), [10, 6, 1, 0], draws=3)
    assert result["images"] == 11 and result["queries"] == 4
    expected = (1 + 1 / math.log2(6) + 1 / math.log2(11)) / 4
    for metrics in result["systems"].values():
        assert metrics["ndcg_at_10"] == pytest.approx(expected, abs=1e-14)
        assert metrics["recall_at_1"] == 0.25
        assert metrics["recall_at_5"] == 0.50
        assert metrics["recall_at_10"] == 0.75
        assert metrics["boundary_ties"] == 0
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_bootstrap_matches_explicit_resampling_of_unequal_caption_clusters():
    targets = np.array([9, 1, 7, 4, 9, 7, 3, 9, 4, 2, 4, 1, 9, 7, 9, 11, 4], dtype=np.uint32)
    rng = np.random.default_rng(203)

    def unit(rows, dim):
        data = rng.normal(size=(rows, dim)).astype(np.float32)
        return data / np.linalg.norm(data, axis=1, keepdims=True)

    matrices = unit(13, 768), unit(len(targets), 768), unit(13, 7), unit(len(targets), 7)
    runs, _ = rank_matrices(*matrices)
    draws, seed = 117, 555
    result = evaluate(*matrices, targets, draws=draws, seed=seed)
    assert result == evaluate(*matrices, targets, draws=draws, seed=seed)
    assert result["bootstrap"]["clusters"] == 7
    assert result["bootstrap"]["primary_comparisons"] == [
        "fusion_minus_gemma",
        "fusion_minus_challenger",
    ]

    def gains(rows):
        return np.array(
            [
                1 / math.log2(2 + row.index(target)) if target in row else 0.0
                for row, target in zip(rows, targets, strict=True)
            ]
        )

    photos = np.unique(targets)
    rng = np.random.default_rng(seed)
    expanded = []
    for _ in range(draws):
        selected = rng.choice(photos, len(photos), replace=True)
        expanded.append(np.concatenate([np.flatnonzero(targets == p) for p in selected]))
    assert len({len(sample) for sample in expanded}) > 1
    for left, right in [("fusion", "gemma"), ("fusion", "challenger"), ("challenger", "gemma")]:
        actual = result["comparisons"][f"{left}_minus_{right}"]
        difference = gains(runs[left]) - gains(runs[right])
        samples = [difference[rows].mean() for rows in expanded]
        assert actual["mean"] == pytest.approx(difference.mean(), abs=1e-14)
        assert actual["ci95"] == pytest.approx(np.quantile(samples, [0.025, 0.975]))
        if left == "fusion":
            assert actual["ci97_5"] == pytest.approx(np.quantile(samples, [0.0125, 0.9875]))
        else:
            assert "ci97_5" not in actual
        assert sum(actual[f"{key}_photos"] for key in ("improved", "regressed", "tied")) == 7


@pytest.mark.parametrize("bad", [[-1, 1], [0, 10], [0, True], [0.0, 1], [0], [[0], [1]]])
def test_rejects_incomplete_or_invalid_targets(bad):
    with pytest.raises(ValueError, match="zero-based"):
        evaluate(*_matrices([0] * 10, [0] * 10, n=2), bad)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"seed": -1},
        {"draws": 0},
        {"draws": True},
        {"draws": 1.5},
        {"document_ids": ["x"] * 10},
        {"document_ids": ["only-one"]},
        {"document_ids": list(range(10))},
    ],
)
def test_rejects_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        evaluate(*_matrices([0] * 10, [0] * 10), [1], **kwargs)


def test_rejects_invalid_vectors_and_misalignment():
    gi, gq, ci, cq = _matrices([0] * 10, [0] * 10)
    for args in [
        (gi[1:], gq, ci[1:], cq),
        (gi, gq[:0], ci, cq[:0]),
        (gi, gq, ci[1:], cq),
        (gi, gq, ci, np.vstack([cq, cq])),
        (gi[:, :3], gq[:, :3], ci, cq),
        (gi, gq, ci, cq[:, :2]),
        (gi.astype(np.float64), gq, ci, cq),
        (gi, gq * 2, ci, cq),
        (gi, gq, ci * np.nan, cq),
        (gi, gq, ci, cq[0]),
    ]:
        with pytest.raises(ValueError):
            rank_matrices(*args)
