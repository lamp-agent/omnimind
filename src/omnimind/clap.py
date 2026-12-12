"""Optional local LAION CLAP expert for natural-language and acoustic retrieval.

A zero row means "no acoustic evidence". Only use this in a channel that can
represent missing modalities. Video frames and transcriptions never replace audio.
"""

from __future__ import annotations

import hashlib
import os
import re
import threading
from pathlib import Path

import numpy as np
from scipy.signal import resample_poly

from .types import Segment

_RATE = 16_000
_WINDOW = 10 * _RATE
_FILES = (
    "config.json",
    "preprocessor_config.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.json",
    "merges.txt",
)
_OFFICIAL_BIN = "1cd3c601bc4afe0fa87be3de4c13dd2cfadd249fac1e29acf74a9b296c3219bb"


def _snapshot(root: Path) -> tuple[bool, str]:
    """Prefer safetensors and accept only LAION's pinned original binary."""
    safe = (root / "model.safetensors").is_file()
    weights = "model.safetensors" if safe else "pytorch_model.bin"
    fingerprint = hashlib.sha256()
    for name in (*_FILES, weights):
        path = root / name
        if not path.is_file():
            raise ValueError(f"Incomplete local CLAP snapshot: missing {name}")
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256")
        if name == "pytorch_model.bin" and digest.hexdigest() != _OFFICIAL_BIN:
            raise ValueError(
                "CLAP binary SHA256 mismatch. Use the official snapshot or safetensors"
            )
        fingerprint.update(digest.digest())
    return safe, fingerprint.hexdigest()[:24]


def _parts(segments: list[Segment]):
    """Separate modalities before inference, retaining every input position."""
    text = []
    audio = []
    for index, segment in enumerate(segments):
        if segment.audio is not None:
            samples = np.asarray(segment.audio, dtype=np.float32)
            if samples.ndim != 1 or not np.isfinite(samples).all():
                raise ValueError("CLAP requires finite mono 16 kHz audio")
            if samples.size > 30 * _RATE:
                raise ValueError("Split CLAP audio into windows of at most 30 seconds")
            # The upstream processor chooses a random crop for long recordings.
            # Use contiguous, nonoverlapping windows so every sample contributes.
            for offset in range(0, len(samples), _WINDOW):
                window = samples[offset : offset + _WINDOW]
                if window.any():
                    audio.append((index, window))
        elif (
            segment.modality == "text"
            and not segment.frames
            and segment.image is None
            and segment.text.strip()
        ):
            text.append((index, segment.text.strip()))
    return text, audio


class ClapEncoder:
    """A deterministic FP32 channel. Nonzero vectors are unit length."""

    dimension = 512

    def __init__(self) -> None:
        directory = os.environ.get("OMNIMIND_CLAP_PATH", "").strip()
        if not directory:
            raise ValueError("Set OMNIMIND_CLAP_PATH to a local laion/clap-htsat-unfused snapshot")
        self._root = Path(directory).expanduser().resolve()
        self._device = os.environ.get("OMNIMIND_CLAP_DEVICE", "cpu")
        if not re.fullmatch(r"cpu|cuda(?::\d+)?", self._device):
            raise ValueError("OMNIMIND_CLAP_DEVICE must be cpu, cuda or cuda:N")
        self._batch = int(os.environ.get("OMNIMIND_CLAP_BATCH_SIZE", "4"))
        if not 1 <= self._batch <= 8:
            raise ValueError("OMNIMIND_CLAP_BATCH_SIZE must be between 1 and 8")
        self._safe, digest = _snapshot(self._root)
        self.name = f"clap-htsat-unfused:{self.dimension}:v1:float32:{digest}"
        self._lock = threading.Lock()
        self._model = None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import ClapFeatureExtractor, ClapModel, RobertaTokenizer
        except ImportError as exc:
            raise RuntimeError("CLAP requires torch, transformers and safetensors") from exc

        if self._device.startswith("cuda") and not torch.cuda.is_available():
            raise RuntimeError("Requested CLAP CUDA device unavailable")
        self._torch = torch
        local = {"local_files_only": True}
        self._tokenizer = RobertaTokenizer.from_pretrained(self._root, **local)
        self._extractor = ClapFeatureExtractor.from_pretrained(self._root, **local)
        model = ClapModel.from_pretrained(
            self._root,
            dtype=torch.float32,
            use_safetensors=self._safe,
            weights_only=True,
            **local,
        )
        if (
            model.config.projection_dim != self.dimension
            or model.config.audio_config.enable_fusion
            or self._extractor.sampling_rate != 48_000
            or self._extractor.nb_max_samples != 3 * _WINDOW
        ):
            raise ValueError("Expected a 512-dimensional, 48 kHz unfused CLAP model")
        self._model = model.eval().to(self._device)

    def _text(self, texts: list[str]):
        inputs = self._tokenizer(
            texts, padding=True, truncation=True, max_length=512, return_tensors="pt"
        )
        return self._model.get_text_features(
            input_ids=inputs["input_ids"].to(self._device),
            attention_mask=inputs["attention_mask"].to(self._device),
        ).pooler_output

    def _sound(self, waveforms: list[np.ndarray]):
        # Polyphase upsampling preserves the original 16 kHz clock.
        inputs = self._extractor(
            [resample_poly(waveform, 3, 1) for waveform in waveforms],
            sampling_rate=48_000,
            padding="repeatpad",
            truncation="rand_trunc",
            return_tensors="pt",
        )
        return self._model.get_audio_features(
            input_features=inputs["input_features"].to(self._device, self._torch.float32),
            is_longer=inputs["is_longer"].to(self._device),
        ).pooler_output

    def encode(self, segments: list[Segment]) -> np.ndarray:
        matrix = np.zeros((len(segments), self.dimension), dtype=np.float32)
        text, audio = _parts(segments)
        if not text and not audio:
            return matrix
        with self._lock:
            self._load()
            with self._torch.inference_mode():
                for rows, forward in ((text, self._text), (audio, self._sound)):
                    for start in range(0, len(rows), self._batch):
                        chunk = rows[start : start + self._batch]
                        vectors = forward([value for _, value in chunk]).float().cpu().numpy()
                        if vectors.shape != (len(chunk), self.dimension):
                            raise RuntimeError("Unexpected CLAP feature shape")
                        for (index, value), vector in zip(chunk, vectors, strict=True):
                            # For long audio, weight each feature by its unpadded duration.
                            matrix[index] += vector * (len(value) / _WINDOW if rows is audio else 1)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or any(norms[i, 0] <= 1e-12 for i, _ in text + audio):
            raise RuntimeError("CLAP produced an empty or non-finite embedding")
        return matrix / np.where(norms > 0, norms, 1)
