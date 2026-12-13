"""Combine ranked pages without treating segment scores as probabilities."""

from __future__ import annotations

from collections import Counter
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import TypeVar

Key = TypeVar("Key", bound=Hashable)
RANK_CONSTANT = 10
DOCUMENT_WEIGHT = 0.05
MAX_DEPTH = 100


@dataclass(frozen=True)
class PageScore:
    """Contribution of each input list and of other matches in this revision."""

    ranks: tuple[int | None, ...]
    direct: float
    document: float

    @property
    def score(self):
        return self.direct + self.document


def fuse(
    orders: Sequence[Sequence[Key]],
    revisions: dict[Key, str],
    *,
    document_support: bool = True,
) -> list[tuple[Key, PageScore]]:
    """Rank the union of up to 100 distinct pages per signal.

    Both the page keys and parent revision IDs must come from the same
    authorized snapshot. A missing representation contributes no points.
    Ties follow first appearance, including the ten slots for revision support.
    """
    if (
        not isinstance(orders, Sequence)
        or not 1 <= len(orders) <= 8
        or any(
            isinstance(order, (str, bytes)) or not isinstance(order, Sequence) for order in orders
        )
    ):
        raise ValueError("Expected 1..8 page rankings")
    direct = Counter()
    ranks = {}
    for index, order in enumerate(orders):
        seen = set()
        for key in order:
            if key in seen:
                continue
            if not revisions.get(key):
                raise ValueError("Unknown page or missing revision")
            seen.add(key)
            rank = len(seen)
            ranks.setdefault(key, [None] * len(orders))[index] = rank
            direct[key] += 1.0 / (RANK_CONSTANT + rank)
            if rank == MAX_DEPTH:
                break

    support = Counter()
    if document_support:
        for key, value in direct.most_common(10):
            support[revisions[key]] += value
    result = [
        (key, PageScore(tuple(ranks[key]), value, DOCUMENT_WEIGHT * support[revisions[key]]))
        for key, value in direct.items()
    ]
    return sorted(result, key=lambda pair: -pair[1].score)
