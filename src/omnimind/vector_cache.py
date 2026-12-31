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


@dataclass
class _Entry:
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
        setting = os.getenv("OMNIMIND_VECTOR_SPILL_MB", "0")
        if (
            not setting.isascii()
            or not setting.isdecimal()
            or len(setting) > 8
            or int(setting) > 65536
        ):
            raise ValueError("OMNIMIND_VECTOR_SPILL_MB must be 0 to 65536")
        self._root = root
        self.disk_limit = int(setting) * 1024**2
        self.disk_bytes = 0
        self.memory_bytes = 0
        self._entries = OrderedDict()
        self._lock = threading.Lock()
        self._builders = tuple(threading.RLock() for _ in range(32))
        self._generation = 0

    def __bool__(self):
        with self._lock:
            return bool(self._entries)

    def _release(self, entry):
        """Only called with _lock held. A pinned reader retains its file and quota."""
        entry.evicted = True
        if not entry.readers and entry.stream is not None:
            with suppress(OSError):
                entry.stream.close()
            entry.stream = None
            self.disk_bytes -= entry.file_bytes
            entry.file_bytes = 0

    def _evict(self, key):
        entry = self._entries.pop(key)
        self.memory_bytes -= entry.memory_bytes
        self._release(entry)

    def clear(self):
        with self._lock:
            self._generation += 1
            while self._entries:
                self._evict(next(iter(self._entries)))

    def _append(self, entry, ids, matrix, cost):
        if self._root is None or cost > self.disk_limit - entry.file_bytes:
            return False
        if entry.stream is None:
            entry.stream = tempfile.TemporaryFile(dir=self._root, prefix="vectors-", buffering=0)
        with self._lock:
            if self.disk_bytes + cost > self.disk_limit:
                # Retain pinned entries. Competing cold scopes can skip caching.
                for key in list(self._entries):
                    old = self._entries[key]
                    if old.file_bytes and not old.readers:
                        self._evict(key)
                        if self.disk_bytes + cost <= self.disk_limit:
                            break
            if self.disk_bytes + cost > self.disk_limit:
                return False
            at = entry.file_bytes
            self.disk_bytes += cost
            entry.file_bytes += cost
        keys = memoryview(ids.astype("<i8", copy=False)).cast("B")
        values = memoryview(matrix).cast("B")
        if entry.stream.write(keys) != len(keys) or entry.stream.write(values) != len(values):
            raise OSError("Short vector cache write")
        entry.spans.append((at, cost, len(ids), zlib.crc32(values, zlib.crc32(keys))))
        return True

    def _build(self, key, budget, rows, consume):
        entry = _Entry()
        generation = self._generation
        keep = True
        published = False
        try:
            for block in rows(None):
                consume(block)
                if not keep:
                    continue
                ids, matrix = block
                cost = matrix.nbytes + ids.nbytes
                if not entry.spans and entry.memory_bytes + cost <= budget:
                    entry.blocks.append(block)
                    entry.memory_bytes += cost
                elif self.disk_limit:
                    try:
                        keep = self._append(entry, ids, matrix, cost)
                    except OSError:
                        # Drop the file, including any partial write. Keep the RAM prefix.
                        with self._lock:
                            self._release(entry)
                        entry.spans.clear()
                        entry.evicted = False
                        keep = False
                else:
                    keep = False
            if not entry.blocks and not entry.spans:
                return
            entry.complete = keep
            with self._lock:
                if generation != self._generation or key in self._entries:
                    return
                while self._entries and (
                    self.memory_bytes + entry.memory_bytes > budget or len(self._entries) >= 128
                ):
                    self._evict(next(iter(self._entries)))
                self.memory_bytes += entry.memory_bytes
                self._entries[key] = entry
                published = True
        finally:
            if not published:
                with self._lock:
                    self._release(entry)

    def _pin(self, key):
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
                entry.readers += 1
            return entry

    def scan(self, key, budget, rows, consume):
        """Keep the caller's original 1024-row boundaries and its transaction snapshot."""
        if not budget and not self.disk_limit:
            for block in rows(None):
                consume(block)
            return
        entry = self._pin(key)
        if entry is None:
            # A burst of identical misses should incur one cold load. Hits need no builder lock.
            with self._builders[hash(key) % len(self._builders)]:
                entry = self._pin(key)
                if entry is None:
                    self._build(key, budget, rows, consume)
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
