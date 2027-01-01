"""Optional local query–passage scoring for the hybrid retriever.

The cross-encoder sees only already authorized text. Pure media keep their
positions as well as their scores. No remote downloads occur at query time.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
from collections import OrderedDict
from functools import lru_cache, partial
from pathlib import Path
from threading import Lock
from time import monotonic
from typing import NamedTuple

import numpy as np

from .query_cache import _authority, _setting
from .types import Principal


class RerankBudget(NamedTuple):
    candidates: int
    tokens: int


# The window includes media slots. Pair length includes special tokens.
BUDGETS = {"full": RerankBudget(24, 384), "compact": RerankBudget(12, 192)}
_BATCH = 4
_LOCK = Lock()


class LogitCache:
    """Keep whole, ordered inference batches. Access only under the model lock."""

    def __init__(self, ttl_seconds: int):
        self.capacity = _setting("OMNIMIND_RERANK_CACHE_ENTRIES", 0, 4096)
        self.ttl = ttl_seconds
        self._salt = os.urandom(32)
        self._entries: OrderedDict[bytes, tuple[float, tuple[float, ...]]] = OrderedDict()

    def scorer(self, who, collection, modalities, grouped):
        if not self.capacity or not self.ttl or type(who) is not Principal:
            return None
        scope = (_authority(who, collection), sorted(modalities or ()), grouped)
        return partial(self._score, scope)

    def _score(self, scope, model, query, documents, hits, slots):
        # Dynamic quantization and padding can depend on the neighboring pairs.
        # Include every model input in order, even when only one result is requested.
        identity = [(i, hits[i]["id"], hits[i]["document_id"], hits[i]["version"]) for i in slots]
        raw = json.dumps((model.generation, scope, query, identity, documents)).encode()
        key = hashlib.blake2b(raw, key=self._salt, digest_size=32).digest()
        entry = self._entries.pop(key, None)
        if entry is not None and entry[0] > monotonic():
            self._entries[key] = entry
            return entry[1]
        logits = tuple(model.score(query, documents))
        if len(logits) != len(documents) or not all(math.isfinite(v) for v in logits):
            raise RuntimeError("Expected one finite relevance logit per text pair")
        if len(self._entries) >= self.capacity:
            self._entries.popitem(last=False)
        self._entries[key] = (monotonic() + self.ttl, logits)
        return logits


class _CrossEncoder:
    """CPU-only inference for a single-logit text-pair classification graph."""

    def __init__(self, directory: Path, tokens: int):
        model = directory / "model.onnx"
        tokenizer = directory / "tokenizer.json"
        if not model.is_file() or not tokenizer.is_file():
            raise RuntimeError("OMNIMIND_RERANK_MODEL needs model.onnx and tokenizer.json")
        try:
            import onnxruntime as ort
            from tokenizers import Tokenizer
        except ImportError as exc:
            raise RuntimeError("Install lamp-omnimind[rerank] to enable text reranking") from exc

        options = ort.SessionOptions()
        threads = os.getenv("OMNIMIND_RERANK_THREADS", "2")
        if threads not in {"1", "2", "3", "4"}:
            raise RuntimeError("OMNIMIND_RERANK_THREADS must be 1, 2, 3 or 4")
        options.intra_op_num_threads = int(threads)
        options.inter_op_num_threads = 1
        options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
        options.add_session_config_entry("session.intra_op.allow_spinning", "0")
        try:
            self.session = ort.InferenceSession(
                str(model), sess_options=options, providers=["CPUExecutionProvider"]
            )
            self.tokenizer = Tokenizer.from_file(str(tokenizer))
            self.tokenizer.no_padding()
            self.tokenizer.enable_truncation(max_length=tokens, strategy="longest_first")
        except Exception as exc:
            raise RuntimeError("Cannot load the configured local reranker") from exc

        self.generation = os.urandom(16).hex()
        pad = self.tokenizer.token_to_id("<pad>")
        self.pad = pad if pad is not None else self.tokenizer.token_to_id("[PAD]")
        inputs = self.session.get_inputs()
        self.names = {item.name for item in inputs}
        required = {"input_ids", "attention_mask"}
        if (
            self.pad is None
            or not required <= self.names <= required | {"token_type_ids"}
            or any(item.type != "tensor(int64)" for item in inputs)
            or len(self.session.get_outputs()) != 1
        ):
            raise RuntimeError("Incompatible ONNX reranker inputs, output or padding token")

    def score(self, query: str, documents: list[str]) -> list[float]:
        pairs = [self.tokenizer.encode(query[:1024], doc) for doc in documents]
        # Length bucketing reduces work from right-padding unrelated passages.
        order = sorted(range(len(pairs)), key=lambda i: len(pairs[i].ids))
        scores = [0.0] * len(pairs)
        for start in range(0, len(order), _BATCH):
            indexes = order[start : start + _BATCH]
            width = len(pairs[indexes[-1]].ids)
            shape = (len(indexes), width)
            values = {
                name: np.full(shape, self.pad if name == "input_ids" else 0, dtype=np.int64)
                for name in self.names
            }
            for row, i in enumerate(indexes):
                tokens = pairs[i]
                n = len(tokens.ids)
                values["input_ids"][row, :n] = tokens.ids
                values["attention_mask"][row, :n] = tokens.attention_mask
                if "token_type_ids" in values:
                    values["token_type_ids"][row, :n] = tokens.type_ids
            logits = self.session.run(None, values)[0]
            if (
                logits.shape not in {(len(indexes), 1), (len(indexes),)}
                or not np.isfinite(logits).all()
            ):
                raise RuntimeError("Expected one finite relevance logit per text pair")
            for i, logit in zip(indexes, logits.flat, strict=True):
                scores[i] = float(logit)
        return scores


@lru_cache(maxsize=1)
def _load_model(directory: Path, tokens: int) -> _CrossEncoder:
    return _CrossEncoder(directory, tokens)


def rerank(query: str, hits: list[dict], *, scorer=None) -> list[dict]:
    """Fuse text relevance with retrieval, treating media-only slots as fixed anchors."""
    directory = os.getenv("OMNIMIND_RERANK_MODEL", "").strip()
    if not directory or not query.strip():
        return hits
    budget = BUDGETS.get(os.getenv("OMNIMIND_RERANK_BUDGET", "full"))
    if budget is None:
        raise RuntimeError("OMNIMIND_RERANK_BUDGET must be full or compact")
    slots = [i for i, h in enumerate(hits[: budget.candidates]) if (h.get("text") or "").strip()]
    if len(slots) < 2:
        return hits

    documents = []
    for i in slots:
        hit = hits[i]
        title = (hit.get("title") or "")[:160].strip()
        documents.append(f"{title}\n{hit['text'][:4096]}".strip())

    # One session per process. Bound aggregate CPU and tokenizer work across requests.
    with _LOCK:
        model = _load_model(Path(directory).expanduser().resolve(), budget.tokens)
        try:
            logits = (
                model.score(query, documents)
                if scorer is None
                else scorer(model, query, documents, hits, slots)
            )
        except Exception as exc:
            raise RuntimeError("Local text reranking failed") from exc

    reranked = []
    for i, logit in zip(slots, logits, strict=True):
        hit = hits[i]
        prior = float(hit["score"])
        # Approximate scale matching, not a calibrated probability.
        evidence = 1 / (1 + math.exp(-max(-40, min(40, logit / 2.5))))
        fused = 0.35 * prior + 0.65 * evidence
        details = dict(hit.get("scores", {}), prior=prior, cross_encoder=logit, fused=fused)
        reranked.append({**hit, "scores": details, "score": fused})
    reranked.sort(key=lambda h: h["score"], reverse=True)

    # Bound each contiguous run by the scores of its unchanged neighbors.
    # This keeps returned scores monotone even when a stronger caption moves up.
    output = list(hits)
    lower = float("-inf")
    for i, hit in reversed(list(zip(slots, reranked, strict=True))):
        if i + 1 < len(hits) and (i + 1 not in slots):
            lower = hits[i + 1]["score"]
        output[i] = {**hit, "score": max(lower, hit["score"])}
    for i in slots:
        if i:
            output[i]["score"] = min(output[i - 1]["score"], output[i]["score"])
        output[i]["score"] = round(output[i]["score"], 7)
    return output
