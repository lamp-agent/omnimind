"""Exact equal-weight photo retrieval and paired, photo-clustered comparisons.

The caller aligns both galleries and both query batches in the same row order.
Rankings are independent of target assignments. Each query has one relevant
photo, and a photo can have any number of descriptions.
"""

from __future__ import annotations

import hashlib
import json

import numpy as np

_SYSTEMS = ("gemma", "challenger", "fusion")
_PRIMARY = ("fusion_minus_gemma", "fusion_minus_challenger")
_CONTRASTS = {
    "fusion_minus_gemma": ("fusion", "gemma"),
    "fusion_minus_challenger": ("fusion", "challenger"),
    "challenger_minus_gemma": ("challenger", "gemma"),
}


def _vectors(matrix, width):
    if (
        not isinstance(matrix, np.ndarray)
        or matrix.ndim != 2
        or not matrix.shape[0]
        or not matrix.shape[1]
        or (width is not None and matrix.shape[1] != width)
        or matrix.dtype != np.float32
    ):
        raise ValueError("Expected a nonempty float32 matrix of the specified width")
    for start in range(0, len(matrix), 128):
        block = matrix[start : start + 128]
        if not np.isfinite(block).all() or not np.allclose(
            np.linalg.norm(block, axis=1), 1, rtol=1e-5
        ):
            raise ValueError("Each vector must be finite and normalized")


def _secondary(document_ids, count):
    if document_ids is None:
        return np.arange(count)
    if isinstance(document_ids, (str, bytes)):
        raise ValueError("Expected one document ID per photo")
    ids = list(document_ids)
    if (
        len(ids) != count
        or any(not isinstance(doc, str) or not doc for doc in ids)
        or len(set(ids)) != count
    ):
        raise ValueError("Expected unique nonempty string IDs for every photo")
    return np.argsort(np.argsort(ids))


def rank_matrices(
    gemma_images, gemma_queries, challenger_images, challenger_queries, *, document_ids=None
):
    """Return (top tens, seals), each keyed by gemma, challenger and fusion.

    Resolve score ties by descending TREC document ID, or descending numeric
    gallery row when IDs are omitted. Hash compact JSON arrays of zero-based
    row numbers in query order, as in the standalone XM3600 scorer.
    """
    _vectors(gemma_images, 768)
    _vectors(gemma_queries, 768)
    _vectors(challenger_images, None)
    _vectors(challenger_queries, challenger_images.shape[1])
    m, n = len(gemma_images), len(gemma_queries)
    if m < 10 or len(challenger_images) != m or len(challenger_queries) != n:
        raise ValueError("Expected aligned galleries of at least ten photos and aligned queries")
    secondary = _secondary(document_ids, m)
    rankings = {name: [] for name in _SYSTEMS}
    ties = dict.fromkeys(_SYSTEMS, 0)
    for start in range(0, n, 64):
        block = slice(start, start + 64)
        gemma = np.einsum("ij,kj->ik", gemma_images, gemma_queries[block], optimize=False)
        challenger = np.einsum(
            "ij,kj->ik", challenger_images, challenger_queries[block], optimize=False
        )
        # A dot product of two concatenated unit-vector pairs scaled by 1/sqrt(2).
        # Fuse signed scores over the whole gallery before truncating any ranking.
        fusion = (gemma + challenger) * np.float32(0.5)
        for name, scores in zip(_SYSTEMS, (gemma, challenger, fusion), strict=True):
            for row in scores.T:
                order = np.lexsort((secondary, row))[::-1]
                if m > 10 and row[order[9]] == row[order[10]]:
                    ties[name] += 1
                rankings[name].append(order[:10].tolist())

    seals = {}
    for name, rows in rankings.items():
        data = json.dumps(rows, separators=(",", ":")).encode("utf-8")
        seals[name] = {
            "top10_sha256": hashlib.sha256(data).hexdigest(),
            "boundary_ties": ties[name],
        }
    return rankings, seals


def _integer(value):
    return isinstance(value, (int, np.integer)) and not isinstance(value, (bool, np.bool_))


def _metrics(rows, targets):
    hits = np.asarray(rows) == targets[:, None]
    ranks = np.where(hits.any(axis=1), 1 + hits.argmax(axis=1), 11)
    gains = np.where(ranks <= 10, 1 / np.log2(1 + ranks), 0.0)
    metrics = {"ndcg_at_10": float(gains.mean())}
    for cutoff in (1, 5, 10):
        metrics[f"recall_at_{cutoff}"] = float((ranks <= cutoff).mean())
    return metrics, gains


def _paired(gains, targets, draws, seed):
    """Bootstrap the query mean, retaining all captions for each sampled photo."""
    differences = np.column_stack(
        [gains[left] - gains[right] for left, right in _CONTRASTS.values()]
    )
    photos, owner, sizes = np.unique(targets, return_inverse=True, return_counts=True)
    totals = np.zeros((len(photos), len(_CONTRASTS)), dtype=np.float64)
    np.add.at(totals, owner, differences)
    rng = np.random.default_rng(seed)
    samples = np.empty((draws, len(_CONTRASTS)), dtype=np.float64)
    for start in range(0, draws, 50):
        batch = samples[start : start + 50]
        picks = rng.integers(len(photos), size=(len(batch), len(photos)))
        # A resample of K clusters has a variable number of query rows.
        batch[:] = totals[picks].sum(axis=1) / sizes[picks].sum(axis=1)[:, None]

    # Two primary two-sided comparisons, Bonferroni familywise alpha 0.05.
    bounds = np.quantile(samples, [0.0125, 0.025, 0.975, 0.9875], axis=0, method="linear")
    comparisons = {}
    for j, key in enumerate(_CONTRASTS):
        change = totals[:, j] / sizes
        comparisons[key] = {
            "mean": float(differences[:, j].mean()),
            "ci95": bounds[1:3, j].tolist(),
            "improved_photos": int((change > 1e-12).sum()),
            "regressed_photos": int((change < -1e-12).sum()),
            "tied_photos": int((np.abs(change) <= 1e-12).sum()),
        }
        if key in _PRIMARY:
            comparisons[key]["ci97_5"] = bounds[[0, 3], j].tolist()
    bootstrap = {
        "metric": "ndcg_at_10",
        "method": "paired photo-cluster percentile bootstrap, query-weighted mean difference",
        "clusters": len(photos),
        "seed": seed,
        "draws": draws,
        "quantile_method": "linear",
        "primary_comparisons": list(_PRIMARY),
        "correction": "Bonferroni",
        "familywise_alpha": 0.05,
    }
    return comparisons, bootstrap


def evaluate(
    gemma_images,
    gemma_queries,
    challenger_images,
    challenger_queries,
    targets,
    *,
    draws=5000,
    seed=20261213,
    document_ids=None,
):
    """Score aligned unit-vector matrices and zero-based target photo rows.

    Both fusion comparisons are primary (97.5% intervals). Challenger versus
    Gemma is exploratory. Every comparison also includes its unadjusted 95%
    interval. Only photos with at least one query enter the bootstrap.
    """
    if not _integer(draws) or draws <= 0 or not _integer(seed) or seed < 0:
        raise ValueError("Expected a positive integer draw count and a nonnegative integer seed")
    # Preserve booleans and fractional values in mixed Python sequences for validation.
    labels = np.asarray(targets, dtype=object)
    if labels.shape != (len(gemma_queries),) or any(
        not _integer(label) or not 0 <= label < len(gemma_images) for label in labels
    ):
        raise ValueError("Expected one zero-based integer photo row per query")
    labels = labels.astype(np.intp)
    rankings, seals = rank_matrices(
        gemma_images,
        gemma_queries,
        challenger_images,
        challenger_queries,
        document_ids=document_ids,
    )
    systems, gains = {}, {}
    for system, rows in rankings.items():
        metrics, gains[system] = _metrics(rows, labels)
        systems[system] = {**seals[system], **metrics}
    comparisons, bootstrap = _paired(gains, labels, int(draws), int(seed))
    return {
        "images": len(gemma_images),
        "queries": len(labels),
        "tie_break": "descending document ID" if document_ids is not None else "descending row",
        "systems": systems,
        "comparisons": comparisons,
        "bootstrap": bootstrap,
    }
