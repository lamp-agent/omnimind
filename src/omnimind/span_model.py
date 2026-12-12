"""Optional CPU extraction of exact source spans using pinned SQuAD 2.0 readers."""

from __future__ import annotations

import hashlib
import os
import threading
from dataclasses import dataclass
from pathlib import Path

import numpy as np

# SHA-256 of tokenizer.json and onnx/model_int8.onnx, in that order.
_SNAPSHOTS = {
    # onnx-community/tinyroberta-squad2-ONNX @ 7c9f69b7e6228375169a4553bcfa6639152e3a69
    "tinyroberta-squad2-int8": (
        "7b62d797c95d1563d3467f48daad0eca3e150f2d587e7e687b557c9ef1b25473",
        "4db70e7a019e32bf652fb9d30a5c24d18b6949fae2f1dd00d9fe6d43052b77cd",
    ),
    # onnx-community/xlm-roberta-base-squad2-distilled-ONNX @ 484112fae76dde6ad01b640192d559cbc2d488e1
    "xlmr-squad2-int8": (
        "3a56def25aa40facc030ea8b0b87f3688e4b3c39eb8b45d5702b3a1300fe2a20",
        "7e9eb6a4b524a076b137eb976d0457378216e195b218a4d63fd6f4f694bc26cc",
    ),
}
_TOKENIZER = "tokenizer.json"
_GRAPH = "onnx/model_int8.onnx"
_MAX_QUESTION_CHARS = 1024
_MAX_QUESTION_TOKENS = 128
_MAX_CONTEXTS = 24
_MAX_CONTEXT_CHARS = 8192
_MAX_WINDOWS = 64
_WINDOW = 384
_OVERLAP = 96
_MAX_ANSWER_TOKENS = 32


@dataclass(frozen=True, slots=True)
class SpanResult:
    """One candidate. Offsets are Python string indices, with an exclusive end."""

    text: str
    start: int
    end: int
    score: float
    null_score: float

    @property
    def margin(self) -> float:
        """Difference in logits between the best span and no answer in its own window."""
        return self.score - self.null_score


def _directory(path: str | Path | None) -> Path:
    if path is None:
        path = os.getenv("OMNIMIND_SPAN_PATH", "").strip()
    if not path:
        raise ValueError("Set OMNIMIND_SPAN_PATH to a local QA model directory")
    return Path(path).expanduser().resolve()


def verify_span_model(path: str | Path | None = None) -> str:
    """Verify a complete matching snapshot without loading any inference dependencies."""
    directory = _directory(path)
    candidates = dict(_SNAPSHOTS)
    for index, filename in enumerate((_TOKENIZER, _GRAPH)):
        try:
            with (directory / filename).open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
        except OSError:
            raise ValueError(f"Missing or unreadable QA model file: {filename}") from None
        candidates = {name: pair for name, pair in candidates.items() if pair[index] == digest}
        if not candidates:
            raise ValueError(f"QA model SHA-256 mismatch: {filename}")
    return next(iter(candidates))


def _best_span(context: str, encoding, starts: np.ndarray, ends: np.ndarray) -> SpanResult | None:
    offsets = encoding.offsets
    n = len(offsets)
    if n == 0 or any(v.shape != (1, n) or not np.isfinite(v).all() for v in (starts, ends)):
        raise RuntimeError("Expected one finite start and end logit per token")
    # Both readers place the null-answer token <s> at index zero.
    null = float(starts[0, 0]) + float(ends[0, 0])
    in_context = (np.asarray(encoding.sequence_ids, dtype=object) == 1) & (
        np.asarray(encoding.special_tokens_mask) == 0
    )
    # Byte-level tokens can have zero-width offsets. Keep them inside a span
    # but never let them anchor a boundary or decode token strings as evidence.
    usable = np.array(
        [0 <= a < b <= len(context) and not context[a:b].isspace() for a, b in offsets]
    )
    positions = np.flatnonzero(in_context & usable)
    if not len(positions):
        return None

    # Search every legal start/end pair without a quadratic token matrix.
    left = positions[:, None]
    right = left + np.arange(_MAX_ANSWER_TOKENS)
    valid = right < n
    right = right.clip(max=n - 1)
    valid &= usable[right]
    barriers = np.r_[0, np.cumsum(~in_context)]
    valid &= barriers[right + 1] == barriers[left]
    boundaries = np.asarray(offsets)
    valid &= boundaries[left, 0] < boundaries[right, 1]
    scores = starts[0, left].astype(np.float64) + ends[0, right]
    scores[~valid] = -np.inf
    i, j = np.unravel_index(scores.argmax(), scores.shape)
    begin, finish = offsets[positions[i]][0], offsets[right[i, j]][1]
    fragment = context[begin:finish]
    text = fragment.strip()
    if not text:
        return None
    begin += len(fragment) - len(fragment.lstrip())
    return SpanResult(text, begin, begin + len(text), float(scores[i, j]), null)


class SpanModel:
    """One reusable, serialized CPU reader. The caller decides when to abstain."""

    def __init__(self, path: str | Path | None = None):
        directory = _directory(path)
        self.name = verify_span_model(directory)
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError:
            raise RuntimeError("Install onnxruntime and tokenizers for local QA") from None
        self._lock = threading.Lock()
        self._tokenizer = Tokenizer.from_file(str(directory / _TOKENIZER))
        self._tokenizer.no_padding()
        self._tokenizer.encode_special_tokens = True
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        self._session = ort.InferenceSession(
            str(directory / _GRAPH), sess_options=options, providers=["CPUExecutionProvider"]
        )

    def _windows(self, question: str, contexts: list[str]) -> list[tuple[int, object]]:
        tokenizer = self._tokenizer
        tokenizer.no_truncation()
        if len(tokenizer.encode(question, add_special_tokens=False).ids) > _MAX_QUESTION_TOKENS:
            raise ValueError(f"QA question exceeds {_MAX_QUESTION_TOKENS} tokens")
        tokenizer.enable_truncation(max_length=_WINDOW, stride=_OVERLAP, strategy="only_second")
        windows = []
        for index, context in enumerate(contexts):
            if not context.strip():
                continue
            first = tokenizer.encode(question, context)
            for window in (first, *first.overflowing):
                windows.append((index, window))
                if len(windows) > _MAX_WINDOWS:
                    raise ValueError(f"QA request exceeds {_MAX_WINDOWS} context windows")
        return windows

    def predict(self, question: str, contexts: list[str]) -> list[SpanResult | None]:
        """Preserve context order and negative margins. Empty contexts yield None."""
        if not isinstance(question, str) or not question.strip():
            raise ValueError("QA requires a nonempty question")
        if len(question) > _MAX_QUESTION_CHARS:
            raise ValueError(f"QA question exceeds {_MAX_QUESTION_CHARS} characters")
        if not isinstance(contexts, (list, tuple)) or len(contexts) > _MAX_CONTEXTS:
            raise ValueError(f"QA expects a list of at most {_MAX_CONTEXTS} contexts")
        if any(not isinstance(c, str) or len(c) > _MAX_CONTEXT_CHARS for c in contexts):
            raise ValueError(f"QA expects text contexts of at most {_MAX_CONTEXT_CHARS} characters")
        results: list[SpanResult | None] = [None] * len(contexts)
        with self._lock:
            # Dynamic quantization can change logits when unrelated passages are
            # batched. Score one unpadded window at a time for stable margins.
            windows = self._windows(question.strip(), contexts)
            for index, window in windows:
                inputs = {
                    "input_ids": np.asarray([window.ids], dtype=np.int64),
                    "attention_mask": np.asarray([window.attention_mask], dtype=np.int64),
                }
                try:
                    starts, ends = self._session.run(["start_logits", "end_logits"], inputs)
                except Exception:
                    raise RuntimeError("Local QA inference failed") from None
                candidate = _best_span(contexts[index], window, starts, ends)
                previous = results[index]
                if candidate and (previous is None or candidate.margin > previous.margin):
                    results[index] = candidate
        return results
