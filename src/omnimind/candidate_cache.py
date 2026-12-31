"""Optional reuse of two ordered, first-page score lists in one live catalog."""

from __future__ import annotations

import hashlib
import json
import os
from collections import OrderedDict
from struct import Struct
from threading import Lock
from time import monotonic

from .query_cache import _authority, _setting
from .types import Principal

# SQLite rowid and score. Preserve insertion order and full floating-point precision.
_PAIR = Struct("<qd")


def _pack(scores):
    return b"".join(_PAIR.pack(seq, value) for seq, value in scores.items())


class CandidateCache:
    """Scope every entry to its read transaction's catalog identity and publication epoch."""

    def __init__(self, ttl_seconds: int):
        self.capacity = _setting("OMNIMIND_CANDIDATE_CACHE_ENTRIES", 0, 1024)
        self.ttl = ttl_seconds
        self._salt = os.urandom(32)
        self._lock = Lock()
        self._entries: OrderedDict[bytes, tuple[float, bytes, bytes]] = OrderedDict()
        self._stripes = tuple(Lock() for _ in range(64)) if self.capacity and self.ttl else ()

    def close(self):
        with self._lock:
            self.capacity = 0
            self._entries.clear()

    def key(self, db, who, collection, request, vectors):
        if not self.capacity or not self.ttl or type(who) is not Principal:
            return None
        settings = dict(
            db.execute("SELECT key,value FROM settings WHERE key IN ('epoch','catalog_id')")
        )
        if not settings.get("catalog_id") or not settings.get("epoch"):
            return None
        # Batching or a remote service can produce distinct vectors for the same text.
        layout = None if vectors is None else (vectors.dtype.str, vectors.shape)
        identity = (
            settings["catalog_id"],
            settings["epoch"],
            _authority(who, collection),
            request,
            layout,
        )
        digest = hashlib.blake2b(json.dumps(identity).encode(), key=self._salt, digest_size=32)
        if vectors is not None:
            digest.update(vectors.tobytes())
        return digest.digest()

    def read(self, key, collect):
        # Share a concurrent first scan. Never hold the metadata lock across SQLite
        # calls, vector scoring, or the user's subsequent evidence fetch.
        with self._stripes[key[0] % len(self._stripes)]:
            with self._lock:
                item = self._entries.pop(key, None)
                if item is not None and item[0] > monotonic():
                    self._entries[key] = item
                else:
                    item = None
            if item is not None:
                return dict(_PAIR.iter_unpack(item[1])), dict(_PAIR.iter_unpack(item[2]))

            sparse, dense = collect()
            if max(len(sparse), len(dense)) <= 400:
                item = (monotonic() + self.ttl, _pack(sparse), _pack(dense))
                with self._lock:
                    if self.capacity:
                        if len(self._entries) >= self.capacity:
                            self._entries.popitem(last=False)
                        self._entries[key] = item
            return sparse, dense
