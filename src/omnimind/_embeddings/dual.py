"""Equal cosine weights for aligned E5-Omni and EmbeddingGemma 2 retrieval."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

import numpy as np

from .. import e5, gemma
from ..types import Segment

if TYPE_CHECKING:
    from ..embeddings import Backend


_PREFIX = f"e5+gemma:v1:{e5.NAME}:"
_GEMMA = re.compile(r"gemma2:768:v1:bfloat16:[0-9a-f]{24}")
DIMENSION = e5.DIMENSION + gemma.DIMENSION


def dual_name(gemma_name: str) -> str:
    """Include both model identities in the index contract."""
    if not _GEMMA.fullmatch(gemma_name):
        raise ValueError("e5+gemma requires OMNIMIND_GEMMA_DTYPE=bfloat16 and a local snapshot")
    return _PREFIX + gemma_name


def is_dual(name: str) -> bool:
    return name.startswith(_PREFIX) and _GEMMA.fullmatch(name[len(_PREFIX) :]) is not None


def _checked(matrix, shape):
    if not isinstance(matrix, np.ndarray) or matrix.dtype != np.float32 or matrix.shape != shape:
        raise RuntimeError("Unexpected component embedding shape or dtype in e5+gemma")
    norms = np.linalg.norm(matrix, axis=1)
    if not np.isfinite(norms).all() or not np.allclose(norms, 1, rtol=1e-5):
        raise RuntimeError("Expected finite unit vectors from both e5+gemma components")
    return matrix


class DualEncoder:
    """Use both backends for each segment, including every query and media window."""

    def __init__(self, e5_backend: Backend, gemma_backend: Backend):
        if e5_backend.name != e5.NAME:
            raise ValueError("Unexpected E5-Omni component identity")
        self.name = dual_name(gemma_backend.name)
        self.e5 = e5_backend
        self.gemma = gemma_backend

    def encode(self, segments: list[Segment]) -> np.ndarray:
        if not segments:
            return np.empty((0, DIMENSION), dtype=np.float32)
        primary = _checked(self.e5.encode(segments), (len(segments), e5.DIMENSION))
        secondary = _checked(self.gemma.encode(segments), (len(segments), gemma.DIMENSION))
        joined = np.concatenate((primary, secondary), axis=1)
        joined *= np.float32(2**-0.5)
        return joined

    @staticmethod
    def similarities(rows: np.ndarray, queries: np.ndarray) -> np.ndarray:
        # Each component has norm 1/sqrt(2) after concatenation.
        # Sum the half-weighted scores before any filtering.
        if any(matrix.ndim != 2 or matrix.shape[1] != DIMENSION for matrix in (rows, queries)):
            raise ValueError("Expected e5+gemma index dimensions")
        split = e5.DIMENSION
        first = np.einsum("ij,kj->ik", rows[:, :split], queries[:, :split], optimize=False)
        first += np.einsum("ij,kj->ik", rows[:, split:], queries[:, split:], optimize=False)
        return first
