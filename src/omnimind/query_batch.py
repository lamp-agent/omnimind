"""Optional synchronous coalescing for short text embeddings in a single library."""

from __future__ import annotations

import threading
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass, field
from time import monotonic

import numpy as np

# Extra requests outside this budget take the normal serialized path. A repeated
# key can still join its existing call, even after its collection window closes.
_MAX_PENDING = 16


@dataclass(repr=False)
class _Window:
    deadline: float
    prompts: dict[bytes, str] = field(default_factory=dict)
    full: threading.Event = field(default_factory=threading.Event)
    result: Future[dict[bytes, np.ndarray]] = field(default_factory=Future)

    def wait(self):
        self.full.wait(max(0, self.deadline - monotonic()))


class QueryBatch:
    """Each group's first caller does the work. There is no worker or timer thread."""

    def __init__(self, milliseconds: int, size: int):
        self.seconds = milliseconds / 1000
        self.size = size
        self._lock = threading.Lock()
        self._open: dict[bytes, _Window] = {}
        self._pending: dict[bytes, _Window] = {}

    def _join(self, scope, key, text):
        with self._lock:
            if key in self._pending:
                return self._pending[key], False
            if len(self._pending) >= _MAX_PENDING:
                return None, False
            window = self._open.get(scope)
            now = monotonic()
            leader = window is None or now >= window.deadline
            if leader:
                window = self._open[scope] = _Window(now + self.seconds)
            window.prompts[key] = text
            self._pending[key] = window
            if len(window.prompts) == self.size:
                del self._open[scope]
                window.full.set()
            return window, leader

    def _seal(self, scope, window):
        if self._open.get(scope) is window:
            del self._open[scope]

    def _dispatch(self, scope, window, compute):
        try:
            window.wait()
            with self._lock:
                self._seal(scope, window)
            return compute(window.prompts)
        finally:
            # Drop failures before waking callers so an immediate retry gets a new window.
            with self._lock:
                self._seal(scope, window)
                for item in window.prompts:
                    del self._pending[item]
                window.prompts.clear()

    def encode(
        self,
        scope: bytes,
        key: bytes,
        text: str,
        compute: Callable[[dict[bytes, str]], dict[bytes, np.ndarray]],
    ) -> np.ndarray:
        window, leader = self._join(scope, key, text)
        if window is None:
            return compute({key: text})[key]
        if leader:
            try:
                values = self._dispatch(scope, window, compute)
            except BaseException as exc:
                window.result.set_exception(exc)
                raise
            window.result.set_result(values)
        # No waiter may mutate another caller's vector or retain the rest of the batch.
        return window.result.result()[key].copy()
