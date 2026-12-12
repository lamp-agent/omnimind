"""Research-only OpenAI CLIP ViT-B/32 control for benchmarks.vision.

Use the same extracted RGB images and raw captions as the other encoders.
This control has no product registration or model download behavior.
"""

from __future__ import annotations

import hashlib
import io
import os
from itertools import groupby
from pathlib import Path

import numpy as np
from PIL import Image

from omnimind.types import Segment

REVISION = "3d74acf9a28c67741b2f4f2ea7635f0aaf6f0268"
# openai/clip-vit-base-patch32. Verify the binary before loading it, and
# verify the preprocessing files so that changing them can't skew the control.
_SHA256 = {
    "pytorch_model.bin": "a63082132ba4f97a80bea76823f544493bffa8082296d62d71581a4feff1576f",
    "config.json": "b575ef3c36f2a057fa19e221650105052d61cc9c1a972ec15019c6261ec98770",
    "preprocessor_config.json": "910e70b3956ac9879ebc90b22fb3bc8a75b6a0677814500101a4c072bd7857bd",
    "merges.txt": "f526393189112391ce6f9795d4695f704121ce452c3aad1f5335cc41337eba85",
    "special_tokens_map.json": "f8c0d6c39aee3f8431078ef6646567b0aba7f2246e9c54b8b99d55c22b707cbf",
    "tokenizer_config.json": "34b7336e4bee12e0a9730eaf5189f582ef3c3eea5027f65730e5717256755aad",
    "tokenizer.json": "b556ac8c99757ffb677208af34bc8c6721572114111a6e0aaf5fa69ff0b8d842",
    "vocab.json": "5047b556ce86ccaf6aa22b3ffccfc52d391ea4accdab9c2f2407da5b742d4363",
}


def _verify_snapshot() -> Path:
    root = os.getenv("OMNIMIND_CLIP_PATH", "").strip()
    if not root:
        raise ValueError(
            "Set OMNIMIND_CLIP_PATH to the local openai/clip-vit-base-patch32 snapshot"
        )
    directory = Path(root).expanduser().resolve()
    for name, expected in _SHA256.items():
        path = directory / name
        if not path.is_file():
            raise ValueError(f"Missing {name} in local CLIP snapshot")
        with path.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected SHA256 for {name}. Use revision {REVISION}")
    return directory


def _is_photo(segment: Segment) -> bool:
    if (
        segment.frames
        or segment.audio is not None
        or bool(segment.image) == bool(segment.text.strip())
    ):
        raise ValueError("The CLIP control requires a single image or a nonempty English caption")
    return bool(segment.image)


def _rgb(data: bytes) -> Image.Image:
    with Image.open(io.BytesIO(data)) as image:
        return image.convert("RGB")


class _ClipEncoder:
    similarities = None

    def __init__(self) -> None:
        self._device = os.getenv("OMNIMIND_CLIP_DEVICE", "cpu")
        if self._device not in ("cpu", "cuda"):
            raise ValueError("OMNIMIND_CLIP_DEVICE must be cpu or cuda")
        dtype = os.getenv("OMNIMIND_CLIP_DTYPE", "float32")
        if dtype not in ("float32", "bfloat16"):
            raise ValueError("OMNIMIND_CLIP_DTYPE must be float32 or bfloat16")
        self._batch = int(os.getenv("OMNIMIND_CLIP_BATCH_SIZE", "4"))
        if not 1 <= self._batch <= 16:
            raise ValueError("OMNIMIND_CLIP_BATCH_SIZE must be in [1,16]")
        root = _verify_snapshot()
        import torch
        from transformers import CLIPModel, CLIPProcessor

        self.name = f"clip-vit-base-patch32:512:{dtype}:{REVISION}"
        self._processor = CLIPProcessor.from_pretrained(root, local_files_only=True)
        self._model = (
            CLIPModel.from_pretrained(
                root,
                local_files_only=True,
                use_safetensors=False,
                weights_only=True,
                dtype=getattr(torch, dtype),
            )
            .eval()
            .to(self._device)
        )

    def encode(self, batch: list[Segment]) -> np.ndarray:
        import torch

        blocks = []
        with torch.inference_mode():
            for photos, rows in groupby(batch, key=_is_photo):
                rows = list(rows)
                size = self._batch if photos else self._batch * 4
                for start in range(0, len(rows), size):
                    chunk = rows[start : start + size]
                    if photos:
                        inputs = self._processor(
                            images=[_rgb(item.image) for item in chunk], return_tensors="pt"
                        )
                        values = self._model.get_image_features(
                            pixel_values=inputs["pixel_values"].to(self._device, self._model.dtype)
                        )
                    else:
                        inputs = self._processor(
                            text=[item.text for item in chunk],
                            padding=True,
                            truncation=True,
                            max_length=self._model.config.text_config.max_position_embeddings,
                            return_tensors="pt",
                        )
                        values = self._model.get_text_features(
                            input_ids=inputs["input_ids"].to(self._device),
                            attention_mask=inputs["attention_mask"].to(self._device),
                        )
                    vectors = values.pooler_output.float()
                    blocks.append(torch.nn.functional.normalize(vectors, dim=-1).cpu().numpy())
        if not blocks:
            return np.empty((0, 512), dtype=np.float32)
        matrix = np.vstack(blocks)
        if matrix.shape != (len(batch), 512) or not np.allclose(np.linalg.norm(matrix, axis=1), 1):
            raise ValueError("CLIP returned invalid feature vectors")
        return matrix


def make_encoder() -> _ClipEncoder:
    return _ClipEncoder()
