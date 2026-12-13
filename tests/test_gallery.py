"""Check blind ranking transforms and paired photo-level inference."""

import numpy as np
import pytest

from benchmarks import gallery as g


def unit(rng, n):
    sample = rng.normal(size=(n, 768)).astype(np.float32)
    return sample / np.linalg.norm(sample, axis=1, keepdims=True)


@pytest.mark.parametrize("method", g.METHODS)
def test_gallery_does_not_depend_on_other_queries(method):
    rng = np.random.default_rng(26)
    docs, questions = unit(rng, 16), unit(rng, 5)
    before = docs.copy(), questions.copy()
    images, queries = g.representations(docs, questions, method)
    other, single = g.representations(docs, questions[:1], method)
    np.testing.assert_array_equal(docs, before[0])
    np.testing.assert_array_equal(questions, before[1])
    np.testing.assert_array_equal(queries[:1], single)
    np.testing.assert_array_equal(images, other)
    if method == g.PRIMARY:
        np.testing.assert_array_equal(images, docs)
        simple = docs @ questions[0] - (docs @ docs.T).mean(axis=1) / 2
        assert np.argsort(-simple).tolist() == np.argsort(-images @ queries[0]).tolist()
    if method == "cosine":
        np.testing.assert_array_equal(queries, questions)
    for x in (images, queries):
        np.testing.assert_allclose(np.linalg.norm(x, axis=1), 1, atol=1e-6)


def test_bad_vector():
    a = unit(np.random.default_rng(42), 3)
    with pytest.raises(ValueError):
        g.representations(a, a, "new")
    a[:, 0] = np.nan
    with pytest.raises(ValueError):
        g.representations(a, a, g.PRIMARY)


def test_photo_interval_keeps_all_caption_slots():
    ids = list(map(str, range(11)))
    groups = ids + ["0", "0"]
    targets = dict(enumerate(groups))
    a = [[int(k), *[i for i in range(11) if i != int(k)][:9]] for k in groups]
    b = [r if k != "0" else list(range(1, 11)) for k, r in zip(groups, a, strict=True)]
    result = g._interval(ids, targets, a, b)
    assert result["mean"] == pytest.approx(3 / 13)
    assert result["clusters"] == 11
    assert result["improved"] == 3
    assert result["tied"] == 10
    assert result["ci95"][0] == 0
    assert g._interval(ids, targets, a, a)["ci95"] == [0, 0]
    with pytest.raises(ValueError):
        g._interval(ids, targets, a, b[:-1])
    with pytest.raises(ValueError):
        g._interval(ids, targets, a, [list(range(1, 12))] * len(b))
