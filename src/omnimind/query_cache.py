"""Bounded, per-library reuse of pure text query embeddings."""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections import OrderedDict
from time import monotonic

import numpy as np

from . import e5, gemma
from ._embeddings.dual import DualEncoder
from .embeddings import Encoder
from .types import Principal, Segment


def _setting(name, default, limit):
    raw = os.getenv(name, str(default))
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 9 or int(raw) > limit:
        raise ValueError(f"{name} must be an integer from 0 to {limit}")
    return int(raw)


def _stamp(path):
    s = path.stat()
    return s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns


def _snapshots(encoder):
    """Recognize concrete backends, never a name copied by a replay adapter."""
    model = encoder._backend if type(encoder) is Encoder else encoder
    if getattr(model, "name", "").startswith("joint-v1:gemma2:"):
        from ._embeddings.fusion import SignalFusion

        if type(model) is SignalFusion:
            model = model.model
    parts = (model.e5, model.gemma) if type(model) is DualEncoder else (model,)
    files = []
    for part in parts:
        if type(part) is e5.E5Encoder and hasattr(part, "_stamp"):
            files.extend(
                (part._root / name, stamp)
                for name, stamp in zip(e5._FILES, part._stamp, strict=True)
            )
        elif type(part) is gemma.GemmaEncoder and hasattr(part, "_root"):
            files.extend((part._root / name, _stamp(part._root / name)) for name in gemma._SNAPSHOT)
        else:
            return ()
    return tuple(files)


class QueryCache:
    """Memoize only one-row float32 inputs. Every search still reads its own catalog."""

    def __init__(self, encoder):
        self._encoder = encoder
        self._files = _snapshots(encoder)
        mb = _setting("OMNIMIND_QUERY_CACHE_MB", 4 if self._files else 0, 256)
        self.capacity_bytes = mb * 1024**2
        self.ttl_seconds = _setting("OMNIMIND_QUERY_CACHE_TTL", 300, 86400)
        self._salt = os.urandom(32)
        self._entries: OrderedDict[bytes, tuple[float, bytes]] = OrderedDict()
        self._used = 0
        self._lock = threading.Lock()

    def _check_snapshot(self):
        try:
            if any(_stamp(path) != stamp for path, stamp in self._files):
                raise RuntimeError("Local model snapshot changed. Restart the service.")
        except OSError as exc:
            raise RuntimeError("Local model snapshot is unavailable.") from exc

    def _lookup(self, key):
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                return None
            expires, data = item
            if expires <= monotonic():
                del self._entries[key]
                self._used -= len(data)
                return None
            self._entries.move_to_end(key)
        self._check_snapshot()
        # Consumers can modify the array without poisoning any later requests.
        return np.frombuffer(data, dtype=np.float32).reshape(1, -1).copy()

    def _store(self, key, value):
        if (
            not isinstance(value, np.ndarray)
            or value.dtype != np.float32
            or value.ndim != 2
            or value.shape[0] != 1
            or not 0 < value.nbytes <= self.capacity_bytes
            or not np.isfinite(value).all()
        ):
            return
        data = value.tobytes()
        with self._lock:
            while len(self._entries) >= 4096 or self._used + len(data) > self.capacity_bytes:
                _, (_, evicted) = self._entries.popitem(last=False)
                self._used -= len(evicted)
            self._entries[key] = (monotonic() + self.ttl_seconds, data)
            self._used += len(data)

    def encode(self, kb, who, query, collection):
        def compute():
            return kb.encode([Segment(text=query, meta={"is_query": True})])

        if (
            not self.capacity_bytes
            or not self.ttl_seconds
            or type(who) is not Principal
            or self._encoder is not kb.encoder
        ):
            return compute()
        scope = (who.tenant, who.subject, sorted(who.collections), who.write, collection)
        raw = json.dumps((kb.encoder.name, scope, query)).encode("utf8")
        key = hashlib.blake2b(raw, key=self._salt, digest_size=32).digest()
        cached = self._lookup(key)
        if cached is not None:
            return cached
        # The KB already serializes inference with a reentrant lock. Check again
        # under that lock so concurrent misses don't queue duplicate inference.
        with kb._model:
            cached = self._lookup(key)
            if cached is not None:
                return cached
            self._check_snapshot()
            vector = compute()
            self._check_snapshot()
            self._store(key, vector)
            return vector
