"""Process-local blocks for exact search, with an optional temporary file per scope."""

from __future__ import annotations

import os
import tempfile
import threading
import zlib
from collections import OrderedDict
from contextlib import suppress
from dataclasses import dataclass, field
from typing import BinaryIO

import numpy as np

Block = tuple[np.ndarray, np.ndarray]
BLOCK_ROWS = 1024
MIB = 1024**2
MAX_SPILL_MIB = 65536


def memory_mib() -> int:
    return max(0, int(os.getenv("OMNIMIND_CACHE_MB", "64")))


def spill_mib() -> int:
    setting = os.getenv("OMNIMIND_VECTOR_SPILL_MB", "0")
    if (
        not setting.isascii()
        or not setting.isdecimal()
        or len(setting) > 8
        or int(setting) > MAX_SPILL_MIB
    ):
        raise ValueError(f"OMNIMIND_VECTOR_SPILL_MB must be 0 to {MAX_SPILL_MIB}")
    return int(setting)


@dataclass
class _Entry:
    generation: int
    blocks: list[Block] = field(default_factory=list)
    memory_bytes: int = 0
    stream: BinaryIO | None = None
    spans: list[tuple[int, int, int, int]] = field(default_factory=list)
    file_bytes: int = 0
    io: threading.Lock = field(default_factory=threading.Lock)
    complete: bool = False
    readers: int = 0
    evicted: bool = False

    def read(self):
        """Each read owns its bytes. Never share a mutable cursor between threads."""
        assert self.stream is not None
        for offset, length, rows, checksum in self.spans:
            with self.io:
                self.stream.seek(offset)
                payload = self.stream.read(length)
            if len(payload) != length or zlib.crc32(payload) != checksum:
                raise OSError("Incomplete vector cache block")
            yield (
                np.frombuffer(payload, dtype="<i8", count=rows),
                np.frombuffer(payload, dtype="<f4", offset=rows * 8).reshape(rows, -1),
            )


class VectorBlocks:
    """Cache an exact block prefix. An unreadable suffix is always read from SQLite."""

    def __init__(self, root):
        self._root = root
        self.disk_limit = spill_mib() * MIB
        self.disk_bytes = 0
        self.memory_bytes = 0
        self._entries = OrderedDict()
        self._lock = threading.Lock()
        self._builders = tuple(threading.RLock() for _ in range(32))
        self._generation = 0
        self._closed = False

    def __bool__(self):
        with self._lock:
            return bool(self._entries)

    def _drop_file(self, entry):
        """Called under _lock, including when a reserved file could not be created."""
        if entry.stream is not None:
            with suppress(OSError):
                entry.stream.close()
            entry.stream = None
        self.disk_bytes -= entry.file_bytes
        entry.file_bytes = 0
        entry.spans.clear()

    def _release(self, entry):
        """Only called with _lock held. Readers retain both quotas until the last unpin."""
        entry.evicted = True
        if not entry.readers:
            entry.blocks.clear()
            self.memory_bytes -= entry.memory_bytes
            entry.memory_bytes = 0
            self._drop_file(entry)

    def _evict(self, key):
        self._release(self._entries.pop(key))

    def _invalidate(self, *, close):
        with self._lock:
            if close:
                self._closed = True
            self._generation += 1
            while self._entries:
                self._evict(next(iter(self._entries)))

    def clear(self):
        self._invalidate(close=False)

    def close(self):
        """Allow outstanding requests to finish but never repopulate this instance."""
        self._invalidate(close=True)

    def _reserve(self, entry, cost, limit, *, disk=False):
        """Count cold builders as well as published and still-pinned entries."""
        retained = entry.file_bytes if disk else entry.memory_bytes
        if retained + cost > limit:
            return False
        with self._lock:
            if self._closed or entry.generation != self._generation:
                return False
            needed = (self.disk_bytes if disk else self.memory_bytes) + cost - limit
            if needed > 0:
                # Evict only when reclaiming unpinned entries can actually fit the block.
                victims = []
                for key, old in self._entries.items():
                    size = old.file_bytes if disk else old.memory_bytes
                    if size and not old.readers:
                        victims.append(key)
                        needed -= size
                        if needed <= 0:
                            break
                if needed > 0:
                    return False
                for key in victims:
                    self._evict(key)
            if disk:
                self.disk_bytes += cost
                entry.file_bytes += cost
            else:
                self.memory_bytes += cost
                entry.memory_bytes += cost
            return True

    def _append(self, entry, ids, matrix, cost):
        if self._root is None or not self._reserve(entry, cost, self.disk_limit, disk=True):
            return False
        if entry.stream is None:
            entry.stream = tempfile.TemporaryFile(dir=self._root, prefix="vectors-", buffering=0)
        at = entry.file_bytes - cost
        keys = memoryview(ids.astype("<i8", copy=False)).cast("B")
        values = memoryview(matrix).cast("B")
        if entry.stream.write(keys) != len(keys) or entry.stream.write(values) != len(values):
            raise OSError("Short vector cache write")
        entry.spans.append((at, cost, len(ids), zlib.crc32(values, zlib.crc32(keys))))
        return True

    def _build(self, key, budget, rows, consume, generation):
        entry = _Entry(generation)
        keep = True
        published = False
        try:
            for block in rows(None):
                consume(block)
                if not keep:
                    continue
                ids, matrix = block
                cost = matrix.nbytes + ids.nbytes
                if not entry.spans and self._reserve(entry, cost, budget):
                    entry.blocks.append(block)
                elif self.disk_limit:
                    try:
                        keep = self._append(entry, ids, matrix, cost)
                    except OSError:
                        # Drop the file, including any partial write. Keep the RAM prefix.
                        with self._lock:
                            self._drop_file(entry)
                        keep = False
                else:
                    keep = False
            if not entry.blocks and not entry.spans:
                return
            entry.complete = keep
            with self._lock:
                if self._closed or generation != self._generation or key in self._entries:
                    return
                while len(self._entries) >= 128:
                    self._evict(next(iter(self._entries)))
                self._entries[key] = entry
                published = True
        finally:
            if not published:
                with self._lock:
                    self._release(entry)

    def _pin(self, key, generation=None):
        with self._lock:
            if self._closed or (generation is not None and generation != self._generation):
                return None, None
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                entry.readers += 1
            return entry, self._generation

    def scan(self, key, budget, rows, consume):
        """Keep the caller's original 1024-row boundaries and its transaction snapshot."""
        entry, generation = self._pin(key) if budget or self.disk_limit else (None, None)
        if entry is None and generation is not None:
            # A burst of identical misses should incur one cold load. Hits need no builder lock.
            with self._builders[hash(key) % len(self._builders)]:
                entry, generation = self._pin(key, generation)
                if entry is None and generation is not None:
                    self._build(key, budget, rows, consume, generation)
                    return
        if entry is None:
            # A close or clear may have happened while waiting for the first builder.
            for block in rows(None):
                consume(block)
            return
        after = None
        damaged = False
        try:
            for block in entry.blocks:
                consume(block)
                after = int(block[0][-1])
            if entry.spans:
                reader = entry.read()
                while True:
                    try:
                        block = next(reader)
                    except StopIteration:
                        break
                    except OSError:
                        damaged = True
                        break
                    consume(block)
                    after = int(block[0][-1])
            if not entry.complete or damaged:
                for block in rows(after):
                    consume(block)
        finally:
            with self._lock:
                entry.readers -= 1
                if damaged and self._entries.get(key) is entry:
                    self._evict(key)
                elif entry.evicted:
                    self._release(entry)
