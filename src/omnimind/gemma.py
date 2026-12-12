"""Native EmbeddingGemma 2, using only an operator-selected local snapshot.

Keep model imports out of package initialization. Inference never downloads
weights and cannot fall back to a different vector space on an error.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from .types import Segment

DIMENSION = 768
_TEXT_LIMIT = 2048
_FRAME_LIMIT = 32
_AUDIO_LIMIT = 30 * 16_000
_CONTROL = re.compile(r"<\|(image|video|audio)\|>")
_SNAPSHOT = (
    "config.json",
    "processor_config.json",
    "tokenizer.json",
    "tokenizer_config.json",
    "model.safetensors",
)


def _fingerprint(directory: Path) -> str:
    """Keep two different snapshots from silently sharing one index."""
    h = hashlib.sha256()
    for filename in _SNAPSHOT:
        path = directory / filename
        if not path.is_file():
            raise ValueError(f"Incomplete local EmbeddingGemma 2 snapshot: missing {filename}")
        with path.open("rb") as f:
            h.update(hashlib.file_digest(f, "sha256").digest())
    return h.hexdigest()[:24]


def _rgb(blob: bytes) -> Image.Image:
    with Image.open(io.BytesIO(blob)) as src:
        return src.convert("RGB")


def _prompt(segment: Segment) -> str:
    # Literal placeholder examples in a manual must not request nonexistent media.
    text = _CONTROL.sub(r"<| \1 |>", segment.text.strip())
    if not text:
        return ""
    if segment.meta.get("is_query") is True:
        return f"task: search result | query: {text}"
    return f"title: none | text: {text}"


def _prepare(segment: Segment, tokenizer) -> dict:
    """Place all media in this temporal window into a single model input."""
    inputs = {}
    parts = []
    if segment.frames:
        if len(segment.frames) > _FRAME_LIMIT:
            raise ValueError("Split video into windows of at most 32 decoded frames")
        frames = [_rgb(blob) for blob in segment.frames]
        width, height = frames[0].size
        inputs["videos"] = np.stack(
            [
                np.asarray(im if im.size == (width, height) else im.resize((width, height)))
                for im in frames
            ]
        )
        inputs["videos_kwargs"] = {"do_sample_frames": False, "add_timestamps": False}
        parts.append("<|video|>")
    elif segment.image:
        inputs["images"] = _rgb(segment.image)
        parts.append("<|image|>")
    if segment.audio is not None:
        audio = np.asarray(segment.audio, dtype=np.float32)
        if audio.ndim != 1 or not audio.size or not np.isfinite(audio).all():
            raise ValueError("Audio must be a nonempty, finite, mono 16 kHz waveform")
        if audio.size > _AUDIO_LIMIT:
            raise ValueError("Split audio into windows of at most 30 seconds")
        # Very short trailing clips may be shorter than one convolution window.
        inputs["audio"] = np.pad(audio, (0, max(0, 1600 - audio.size)))
        inputs["audio_kwargs"] = {"sampling_rate": 16_000}
        parts.append("<|audio|>")
    text = _prompt(segment)
    if text:
        # Reserve room for the visual/audio tokens. Never truncate *expanded*
        # placeholders: every media token must match an actual encoder output.
        if len(text) > _TEXT_LIMIT // 4:
            ids = tokenizer.encode(
                text, add_special_tokens=False, truncation=True, max_length=_TEXT_LIMIT
            )
            text = tokenizer.decode(ids, skip_special_tokens=False)
        parts.append(text)
    if not parts:
        raise ValueError("At least one text, image, audio, or video input is required")
    inputs["text"] = " ".join(parts)
    return inputs


class GemmaEncoder:
    """Thread-safe local Gemma inference for aligned text, vision, and sound."""

    def __init__(self) -> None:
        root = os.environ.get("OMNIMIND_GEMMA_PATH", "").strip()
        if not root:
            raise ValueError("Set OMNIMIND_GEMMA_PATH to a local google/embeddinggemma-2 snapshot")
        self._root = Path(root).expanduser().resolve()
        self._precision = os.environ.get("OMNIMIND_GEMMA_DTYPE", "auto")
        if self._precision not in ("auto", "float32", "bfloat16"):
            raise ValueError("OMNIMIND_GEMMA_DTYPE must be auto, float32 or bfloat16")
        self.name = f"gemma2:768:v1:{self._precision}:" + _fingerprint(self._root)
        self._lock = threading.Lock()
        self._device = os.environ.get("OMNIMIND_GEMMA_DEVICE", "cpu")
        if not re.fullmatch(r"cpu|cuda(?::\d+)?|mps", self._device):
            raise ValueError("OMNIMIND_GEMMA_DEVICE must be cpu, cuda, cuda:N or mps")
        self._batch_size = int(os.environ.get("OMNIMIND_GEMMA_BATCH_SIZE", "1"))
        if not 1 <= self._batch_size <= 8:
            raise ValueError("OMNIMIND_GEMMA_BATCH_SIZE must be between 1 and 8")
        self._model = None

    def _load(self) -> None:
        if self._model is not None:
            return
        try:
            import torch
            from transformers import EmbeddingGemma2Model, EmbeddingGemma2Processor
        except ImportError as exc:
            raise RuntimeError("Install lamp-omnimind[gemma] for local inference") from exc

        if self._device.startswith("cuda"):
            if not torch.cuda.is_available():
                raise RuntimeError("Requested CUDA device unavailable")
            dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float32
        else:
            dtype = torch.float32
        if self._precision != "auto":
            dtype = getattr(torch, self._precision)
        options = {"local_files_only": True}
        self._torch = torch
        self._processor = EmbeddingGemma2Processor.from_pretrained(self._root, **options)
        model = EmbeddingGemma2Model.from_pretrained(
            self._root, dtype=dtype, use_safetensors=True, **options
        )
        self._model = model.to(self._device).eval()

    def _infer(self, inputs: dict) -> np.ndarray:
        batch = self._processor(**inputs, return_tensors="pt")
        if batch["input_ids"].shape[-1] > 8192:
            raise ValueError("Segment exceeds the EmbeddingGemma 2 context window")
        batch = batch.to(device=self._device, dtype=self._model.dtype)
        states = self._model(**batch).last_hidden_state.float()
        mask = batch["attention_mask"].unsqueeze(-1).float()
        # The upstream head is mean pooling over all valid tokens (including
        # the task prefix), followed by L2 normalization, not a CLS embedding.
        mean = (states * mask).sum(dim=1) / mask.sum(dim=1).clamp(min=1)
        return mean.cpu().numpy()

    def encode(self, segments: list[Segment]) -> np.ndarray:
        if not segments:
            return np.empty((0, DIMENSION), dtype=np.float32)
        result = np.empty((len(segments), DIMENSION), dtype=np.float32)
        with self._lock:
            self._load()
            with self._torch.inference_mode():
                tokenizer = self._processor.tokenizer
                text_rows: list[int] = []
                image_rows: list[int] = []
                for i, segment in enumerate(segments):
                    if segment.frames or segment.audio is not None:
                        result[i] = self._infer(_prepare(segment, tokenizer))[0]
                    elif segment.image:
                        image_rows.append(i)
                    else:
                        text_rows.append(i)
                self._encode_group(segments, text_rows, result, images=False)
                self._encode_group(segments, image_rows, result, images=True)
        norms = np.linalg.norm(result, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms < 1e-12).any():
            raise RuntimeError("EmbeddingGemma 2 produced a non-finite or empty embedding")
        return result / norms

    def _encode_group(self, segments, rows, result, *, images: bool) -> None:
        """Batch compatible rows and restore their initial ordering."""
        rows.sort(key=lambda i: len(segments[i].text.encode("utf-8")))
        size = self._batch_size * (1 if images else 4)
        while rows:
            max_bytes = len(segments[rows[-1]].text.encode("utf-8"))
            n = 1 if max_bytes > 512 else min(size, 4096 // (max_bytes + 64))
            indices = rows[-n:]
            del rows[-n:]
            data = [_prepare(segments[i], self._processor.tokenizer) for i in indices]
            if len(data) == 1:
                result[indices] = self._infer(data[0])
            else:
                # Nested lists make one image per text explicit. A flat list
                # can also mean multiple images within a single prompt.
                batch = {"text": [entry["text"] for entry in data]}
                if images:
                    batch["images"] = [[entry["images"]] for entry in data]
                result[indices] = self._infer(batch)
