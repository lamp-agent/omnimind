"""One embedding space per index, regardless of query and evidence modality."""

from __future__ import annotations

import os
from typing import Protocol

import numpy as np

from .types import Segment


class Backend(Protocol):
    name: str

    def encode(self, segments: list[Segment]) -> np.ndarray: ...


def is_e5(name: str) -> bool:
    """Recognize the pinned profile for both configured and injected encoders."""
    if name.startswith("e5+gemma:"):
        from ._embeddings.dual import is_dual

        return is_dual(name)
    if not name.startswith("e5-omni:"):
        return False
    from .e5 import NAME

    return name == NAME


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
        elif choice == "e5":
            from .e5 import E5Encoder

            self._backend = E5Encoder()
        elif choice == "e5+gemma":
            from ._embeddings.dual import DualEncoder
            from .e5 import E5Encoder
            from .gemma import GemmaEncoder

            if os.environ.get("OMNIMIND_GEMMA_DTYPE") != "bfloat16":
                raise ValueError("e5+gemma requires OMNIMIND_GEMMA_DTYPE=bfloat16")
            self._backend = DualEncoder(E5Encoder(), GemmaEncoder())
        else:
            raise ValueError(
                "OMNIMIND_ENCODER must be local, wemm, wemm+signal, gemma, gemma+signal, "
                "e5 or e5+gemma"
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
