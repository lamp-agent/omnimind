"""Optional late fusion of learned semantics and local signal similarity.

Candidate generation sees a semantic-dominant vector. Final scores use the native
encoder alone for text queries and preserve open-vocabulary retrieval in both
directions. Only a high-confidence shared physical signal can boost a candidate.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from ..types import Segment
from .local import LocalEncoder


def _unit(rows):
    norms = np.linalg.norm(rows, axis=1, keepdims=True)
    return rows / np.maximum(norms, 1e-8)


class SignalFusion:
    """A single index supports a semantic channel and an optional perceptual channel."""

    def __init__(self, model: Any):
        self.model = model
        self.name = f"joint-v1:{model.name}:{LocalEncoder.name}"

    def encode(self, segments: list[Segment]) -> np.ndarray:
        learned = np.asarray(self.model.encode(segments), dtype=np.float32)
        if (
            learned.ndim != 2
            or learned.shape[0] != len(segments)
            or np.any(np.linalg.norm(learned, axis=1) < 1e-10)
        ):
            raise RuntimeError("Missing native embedding in signal fusion")
        # A model receiving text or captions must not accidentally condition the signal channel.
        raw = [
            Segment(image=x.image, frames=x.frames, audio=x.audio, modality=x.modality)
            if x.image or x.frames or x.audio is not None
            else None
            for x in segments
        ]
        ids = [i for i, x in enumerate(raw) if x is not None]
        side = np.zeros((len(raw), LocalEncoder.dimension), dtype=np.float32)
        if ids:
            side[ids] = _unit(LocalEncoder.encode([raw[i] for i in ids]))
        return _unit(np.hstack([_unit(learned), 0.45 * side]))

    @staticmethod
    def similarities(rows: np.ndarray, queries: np.ndarray) -> np.ndarray:
        split = -LocalEncoder.dimension
        semantic = np.einsum("ij,kj->ik", _unit(rows[:, :split]), _unit(queries[:, :split]))
        physical, probes = rows[:, split:], queries[:, split:]
        if not np.any(probes) or not np.any(physical):
            return semantic
        shared = np.clip(LocalEncoder.similarities(_unit(physical), _unit(probes)), 0, 1)
        # A high match can recover exact sound/visual evidence despite a weak semantic score.
        # Leave unmatched items and text-only candidates on the native similarity scale.
        reliability = np.clip((shared - 0.68) / 0.30, 0, 1)
        score = semantic + reliability * np.maximum(0.0, shared - semantic) * 0.9
        # Tonal recordings of different pitches can be nearly identical in the model
        # space. Interpolate toward a match only when narrow spectra also agree.
        tonal = LocalEncoder.tonal_agreement(physical, probes)
        gate = tonal * np.clip((shared - 0.45) / 0.25, 0, 1)
        return score + gate * (1 - score) * 0.93
