"""Each method can vote once per page. Only directly ranked pages can surface."""

import pytest

from omnimind.page_fusion import fuse


def test_document_vote_never_creates_a_page():
    parents = {1: "v", 2: "w", 3: "v", 4: "v"}
    best = fuse([[2, 1, 3], [1, 2]], parents)
    assert [key for key, _ in best] == [1, 2, 3]
    one = best[0][1]
    assert one.ranks == (2, 1)
    assert one.direct == pytest.approx(1 / 11 + 1 / 12)
    assert one.document == pytest.approx(0.05 * (1 / 11 + 1 / 12 + 1 / 13))
    assert best[-1][1].ranks == (3, None)
    assert [key for key, _ in fuse([[2, 1, 3], [1, 2]], parents, document_support=False)] == [
        2,
        1,
        3,
    ]


def test_duplicates_and_depth():
    parents = {i: str(i) for i in range(120)}
    hits = fuse([[0, 0, 0, *range(120)], []], parents)
    assert len(hits) == 100 and hits[-1][0] == 99
    assert hits[1][1].ranks == (2, None)
    assert hits[9][1].document > 0
    assert hits[10][1].document == 0
    assert fuse([[], []], {}) == []
    with pytest.raises(ValueError):
        fuse([[1, 2]], {1: "a"})
    with pytest.raises(ValueError):
        fuse([], {})
    for bad in (["12"], [{1, 2}], {(1, 2)}):
        with pytest.raises(ValueError):
            fuse(bad, {1: "a", 2: "b", "1": "a", "2": "b"})


def test_preserve_float_addition_order_before_rounding():
    # The same three ranks in another order differ by one floating-point step.
    rankings = [
        ["a", "c", "b"],
        ["d", "e", "a", "f", "g", "h", "b"],
        ["b", "i", "j", "k", "l", "m", "a"],
    ]
    parents = {key: key for order in rankings for key in order}
    results = fuse(rankings, parents, document_support=False)
    assert [key for key, _ in results[:2]] == ["b", "a"]
    assert results[0][1].direct > results[1][1].direct


def test_corroboration_can_outweigh_single_high_ranks():
    parents = {i: str(i) for i in (1, 2, 3)}
    hits = fuse([[1, 3], [2, 3]], parents)
    assert [page for page, _ in hits] == [3, 1, 2]
    assert hits[0][1].ranks == (2, 2)
