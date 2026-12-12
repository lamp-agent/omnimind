"""Optional offline Chinese-to-English query expansion using a pinned Marian model."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from pathlib import Path

import numpy as np

# Helsinki-NLP/opus-mt-zh-en @ cf109095479db38d6df799875e34039d4938aaa6
# onnx-community/opus-mt-zh-en @ 8e3032ebeebbacda779fe95efa64c03b962f83f3
_SHA256 = {
    "source.spm": "e27a3a1b539f4959ec72ea60e453f49156289f95d4e6000b29332efc45616203",
    "target.spm": "6a881f4717cd7265f53fea54fd3dc689c767c05338fac7a4590f3088cb2d7855",
    "vocab.json": "c0f79ee4c413ccb24cd808a0c727eec85b2130f23c82802cc1caeb07b5f0d458",
    "onnx/encoder_model.onnx": "92257f4246886bae8cc9c98dddb41224058a6bba11794d12c6c85dbdb7389d52",
    "onnx/decoder_model_merged.onnx": "0a76c93e440bac256d9f99ce0d2a6b7ae2b38a40980a5249d4dd3c8604430630",
}
_EOS, _UNKNOWN, _START_PAD = 0, 1, 65000
_BEAM_WIDTH = 3
_MAX_CHARACTERS = 512
_MAX_PIECES = 128


def _verified_directory() -> Path:
    configured = os.environ.get("OMNIMIND_TRANSLATION_PATH", "").strip()
    if not configured:
        raise ValueError("Set OMNIMIND_TRANSLATION_PATH to a local OPUS-MT model directory")
    directory = Path(configured).expanduser().resolve()
    for name, expected in _SHA256.items():
        try:
            with (directory / name).open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            raise ValueError(f"Missing or unreadable translation model file: {name}") from None
        if digest != expected:
            raise ValueError(f"Translation model SHA-256 mismatch: {name}")
    return directory


class LocalTranslator:
    """CPU-only query translator. Reuse one instance across requests."""

    def __init__(self) -> None:
        directory = _verified_directory()
        try:
            import onnxruntime as ort
            from sentencepiece import SentencePieceProcessor
        except ImportError:
            raise RuntimeError("Install lamp-omnimind[translation] for OPUS-MT") from None

        self._lock = threading.Lock()
        self._source = SentencePieceProcessor(
            model_proto=(directory / "source.spm").read_bytes(), num_threads=1
        )
        self._target = SentencePieceProcessor(
            model_proto=(directory / "target.spm").read_bytes(), num_threads=1
        )
        self._vocab = json.loads((directory / "vocab.json").read_bytes())
        self._pieces = {value: key for key, value in self._vocab.items()}

        options = ort.SessionOptions()
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        options.enable_cpu_mem_arena = False
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
        options.log_severity_level = 3

        def session(name: str):
            return ort.InferenceSession(
                str(directory / "onnx" / name),
                sess_options=options,
                providers=["CPUExecutionProvider"],
            )

        self._encoder = session("encoder_model.onnx")
        self._decoder = session("decoder_model_merged.onnx")
        self._past_inputs = tuple(
            field.name for field in self._decoder.get_inputs() if field.name.startswith("past_key")
        )

    def english(self, text: str) -> str:
        """Translate one short query, without truncation or a fallback to a network service."""
        if not isinstance(text, str):
            raise ValueError("Translation requires a text query")
        text = text.strip()
        if not text:
            return ""
        if len(text) > _MAX_CHARACTERS:
            raise ValueError(f"Translation accepts up to {_MAX_CHARACTERS} characters")
        with self._lock:
            pieces = self._source.encode(text, out_type=str)
            if len(pieces) > _MAX_PIECES:
                raise ValueError(f"Translation accepts up to {_MAX_PIECES} source tokens")
            tokens = [self._vocab.get(piece, _UNKNOWN) for piece in pieces] + [_EOS]
            try:
                output = self._decode(np.asarray([tokens], dtype=np.int64))
                result = self._target.decode([self._pieces[token] for token in output]).strip()
            except Exception:
                # An inference backend's raw exception may contain user-provided data.
                raise RuntimeError("Local OPUS-MT translation failed") from None
            if not result:
                raise RuntimeError("Local OPUS-MT translation was empty")
            return result

    def _decode(self, ids: np.ndarray) -> list[int]:
        mask = np.ones_like(ids)
        hidden = self._encoder.run(None, {"input_ids": ids, "attention_mask": mask})[0]
        prefixes = np.array([[_START_PAD]], dtype=np.int64)
        scores = np.zeros(1, dtype=np.float64)
        completed: list[tuple[float, list[int]]] = []

        for step in range(min(96, 3 * ids.shape[1] + 15)):
            # The merged export accepts zero-length KV tensors in its full-prefix branch.
            # Replaying bounded prefixes also keeps beam histories and encoder context aligned.
            count = len(scores)
            empty = np.empty((count, 8, 0, 64), dtype=np.float32)
            inputs = {name: empty for name in self._past_inputs}
            inputs.update(
                encoder_hidden_states=np.repeat(hidden, count, axis=0),
                encoder_attention_mask=np.repeat(mask, count, axis=0),
                input_ids=prefixes,
                use_cache_branch=np.array([False]),
            )
            logits = self._decoder.run(["logits"], inputs)[0][:, -1, :_START_PAD].copy()
            logits -= logits.max(axis=1, keepdims=True)
            logits -= np.log(np.exp(logits).sum(axis=1, keepdims=True))
            candidates = (logits + scores[:, None]).ravel()
            # At most one EOS per beam, so these candidates cover all live continuations.
            limit = 2 * _BEAM_WIDTH
            top = np.argpartition(-candidates, limit - 1)[:limit]
            active = []
            for rank, index in enumerate(top[np.argsort(-candidates[top])]):
                parent, token = divmod(index, _START_PAD)
                if token != _EOS:
                    active.append(index)
                    if len(active) == _BEAM_WIDTH:
                        break
                elif step and rank < _BEAM_WIDTH:
                    mean_score = candidates[index] / (step + 1)
                    completed.append((mean_score, prefixes[parent, 1:].tolist()))

            scores = candidates[active]
            if len(completed) >= _BEAM_WIDTH and max(completed)[0] >= scores[0] / (step + 1):
                break
            parents, tokens = divmod(np.asarray(active, dtype=np.int64), _START_PAD)
            prefixes = np.column_stack((prefixes[parents], tokens))

        if not completed:
            raise RuntimeError("Translation exceeded the decoding budget")
        return max(completed)[1]
