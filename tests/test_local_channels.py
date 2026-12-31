"""Compare the text dot product with full projection on the same stored vectors."""

import numpy as np
import pytest

from omnimind._embeddings.local import _TEXT, LocalEncoder
from omnimind.types import Segment


@pytest.mark.parametrize("dtype", [np.float32, np.float64])
@pytest.mark.parametrize("count,queries", [(0, 3), (1, 1), (13, 0), (83, 1), (128, 7)])
@pytest.mark.parametrize("layout", ["rows", "columns", "offset"])
def test_text_only_is_exact_for_media_and_mixed_rows(dtype, count, queries, layout):
    generator = np.random.default_rng(1337)

    def matrix(n):
        extra = int(layout == "offset")
        a = generator.standard_normal((n, LocalEncoder.dimension + extra), dtype=dtype)[:, extra:]
        return np.asfortranarray(a) if layout == "columns" else a

    rows, probes = matrix(count), matrix(queries)
    probes[:, _TEXT:] = 0
    if count > 1:
        rows[0, :_TEXT] = 0
        rows[1, :_TEXT] *= 1e-7
        rows[2, _TEXT:] = 0
    if queries > 1:
        probes[0] = 0
        probes[1] *= 1e-8
    rows.flags.writeable = probes.flags.writeable = False
    expected = LocalEncoder._all_channels(rows, probes)
    scores = LocalEncoder.similarities(rows, probes)
    np.testing.assert_array_equal(scores, expected, strict=True)


@pytest.mark.parametrize("index", [_TEXT, 1152, 1472, 1535])
def test_tiny_extra_coefficients_still_affect_the_dot_product(index):
    probes = np.zeros((2, LocalEncoder.dimension), np.float32)
    probes[0, 0] = 1
    probes[1, index] = 1e-7
    row = np.zeros((1, LocalEncoder.dimension), np.float32)
    row[0, index] = 1
    scores = LocalEncoder.similarities(row, probes)
    assert scores[0, 1] > 0
    np.testing.assert_array_equal(scores, LocalEncoder._all_channels(row, probes), strict=True)


def test_typed_visual_and_audio_cues_keep_the_full_measure(monkeypatch):
    values = [Segment(text) for text in ("luggage receipt", "蓝色", "440 Hz")]
    matrix = LocalEncoder.encode(values)
    assert not matrix[0, _TEXT:].any()
    assert matrix[1, _TEXT:].any() and matrix[2, _TEXT:].any()
    original = LocalEncoder._all_channels
    calls = []

    def track(rows, queries):
        calls.append(len(queries))
        return original(rows, queries)

    monkeypatch.setattr(LocalEncoder, "_all_channels", staticmethod(track))
    for probes in [matrix[:1], matrix[1:2], matrix[2:], matrix]:
        scores = LocalEncoder.similarities(matrix, probes)
        np.testing.assert_array_equal(scores, original(matrix, probes), strict=True)
    assert calls == [1, 1, 3]
