from __future__ import annotations

import io
import wave

import numpy as np

from ..types import Segment


def segment_text(segment: Segment) -> str:
    """Include optional enrichment even if a parser kept it separate from the passage."""
    pieces: list[str] = []
    for value in (
        segment.text,
        segment.meta.get("transcript"),
        segment.meta.get("ocr"),
        segment.meta.get("caption"),
    ):
        if (
            isinstance(value, str)
            and (value := value.strip())
            and all(value not in item for item in pieces)
        ):
            pieces.append(value)
    return "\n".join(pieces)


def samples(audio: np.ndarray) -> np.ndarray:
    signal = np.asarray(audio, dtype=np.float32)
    if signal.ndim != 1 or not signal.size or not np.isfinite(signal).all():
        raise ValueError("Audio must be a non-empty finite 16 kHz mono waveform")
    return np.clip(signal, -1.0, 1.0)


def wav_bytes(audio: np.ndarray) -> bytes:
    with io.BytesIO() as buf:
        with wave.open(buf, "wb") as out:
            out.setnchannels(1)
            out.setsampwidth(2)
            out.setframerate(16000)
            out.writeframes(np.rint(samples(audio) * 32767).astype("<i2").tobytes())
        return buf.getvalue()


def unit(xs: np.ndarray) -> np.ndarray:
    return xs / max(float(np.linalg.norm(xs)), 1e-12)
