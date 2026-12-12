"""Independent Okapi BM25 baseline with no serving-engine dependencies."""

from __future__ import annotations

import math
import re
import unicodedata
from collections import Counter, defaultdict

from .metrics import Document


def _terms(text: str) -> list[str]:
    # Split CJK runs before the general Unicode word branch.
    terms = []
    for match in re.finditer(
        r"[\u3400-\u9fff]+|[^\W_\u3400-\u9fff]+",
        unicodedata.normalize("NFKC", text).casefold(),
    ):
        part = match.group()
        if "\u3400" <= part[0] <= "\u9fff":
            terms += list(part) + [part[i : i + 2] for i in range(len(part) - 1)]
        else:
            terms.append(part)
    return terms


class BM25:
    """Okapi k1=1.2, b=0.75. Sparse retrieval, deterministic tie break by insertion rank."""

    def __init__(self, docs: list[Document]):
        from omnimind.media import extract

        self.rows = []
        self.lengths = []
        self.postings: dict[str, list[tuple[int, int]]] = defaultdict(list)
        for doc in docs:
            for seg in extract(doc.path):
                terms = _terms(seg.text)
                if not terms:
                    continue
                row = len(self.rows)
                self.rows.append(
                    {"doc": doc.key, "page": seg.page, "start": seg.start, "end": seg.end}
                )
                self.lengths.append(len(terms))
                for term, freq in Counter(terms).items():
                    self.postings[term].append((row, freq))
        self.avg = sum(self.lengths) / max(1, len(self.lengths))

    def search(self, query: str, limit: int) -> list[dict]:
        scores: Counter[int] = Counter()
        count = len(self.rows)
        for term in sorted(set(_terms(query))):
            posting = self.postings.get(term, ())
            n = len(posting)
            idf = math.log(1 + (count - n + 0.5) / (n + 0.5))
            for row, freq in posting:
                factor = 0.25 + 0.75 * self.lengths[row] / self.avg
                scores[row] += idf * freq * 2.2 / (freq + 1.2 * factor)
        order = sorted(scores, key=lambda row: (-scores[row], row))[:limit]
        return [self.rows[row] for row in order]
