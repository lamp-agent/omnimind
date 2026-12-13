"""The interchange format for extraction, embedding, and authorization."""

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Segment:
    text: str = ""
    modality: str = "text"
    start: float | None = None
    end: float | None = None
    page: int | None = None
    image: bytes | None = None
    audio: np.ndarray | None = None
    meta: dict = field(default_factory=dict)
    frames: tuple[bytes, ...] = ()
    # Transient local model input. Evidence and enrichment always use image.
    encoder_image: bytes | None = field(default=None, repr=False)


@dataclass(frozen=True)
class Principal:
    tenant: str
    collections: frozenset[str]
    write: bool = False
    subject: str = "local"
