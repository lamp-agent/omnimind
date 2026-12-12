"""One embedding space per index, regardless of query and evidence modality."""

from __future__ import annotations

import os
from typing import Protocol

import numpy as np

from .types import Segment


class Backend(Protocol):
    name: str

    def encode(self, segments: list[Segment]) -> np.ndarray: ...


class Encoder:
    """Select an encoder once. Never swap a failing model for an unrelated space."""

    def __init__(self) -> None:
        choice = os.getenv("OMNIMIND_ENCODER", "local").lower().strip()
        combine = choice in {"gemma+signal", "wemm+signal"}
        if combine:
            choice = choice.removesuffix("+signal")
        self._backend: Backend
        if choice == "local":
            from ._embeddings.local import LocalEncoder

            self._backend = LocalEncoder()
        elif choice == "wemm":
            from ._embeddings.wemm import WeMMEncoder

            self._backend = WeMMEncoder()
        elif choice == "gemma":
            from .gemma import GemmaEncoder

            self._backend = GemmaEncoder()
        else:
            raise ValueError(
                "OMNIMIND_ENCODER must be local, wemm or gemma (neural models allow +signal)"
            )
        if combine:
            from ._embeddings.fusion import SignalFusion

            self._backend = SignalFusion(self._backend)
        self.name = self._backend.name
        self.similarities = getattr(self._backend, "similarities", None)

    def encode(self, segments: list[Segment]) -> np.ndarray:
        """Return finite unit vectors in input order, rejecting invalid provider output."""
        matrix = np.asarray(self._backend.encode(segments), dtype=np.float32)
        if matrix.ndim != 2 or matrix.shape[0] != len(segments) or not matrix.shape[1]:
            raise RuntimeError("Unexpected embedding matrix shape")
        norms = np.linalg.norm(matrix.astype(np.float64), axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms <= 1e-12).any():
            raise RuntimeError("Encoder returned a non-finite or empty vector")
        return np.ascontiguousarray(matrix / norms, dtype=np.float32)
