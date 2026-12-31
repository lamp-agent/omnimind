"""Bounded worker-local usage, per-grant admission and optional redacted audit events."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import threading
from collections import OrderedDict, deque
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from time import monotonic
from uuid import uuid4

from fastapi import HTTPException

_MAX_SCOPES = 1024
_HISTORY = 128
_current: ContextVar[Trace | None] = ContextVar("omnimind_trace", default=None)


def _setting(name, maximum):
    value = os.environ.get("OMNIMIND_" + name, "0")
    if not re.fullmatch(r"[0-9]{1,6}", value) or int(value) > maximum:
        raise ValueError(f"OMNIMIND_{name} must be 0 to {maximum}")
    return int(value)


@dataclass
class _Stats:
    calls: int = 0
    failed: int = 0
    limited: int = 0
    evaluated: int = 0
    hits: int = 0
    samples: deque = field(default_factory=lambda: deque(maxlen=_HISTORY))

    def record(self, status, hit, duration):
        self.calls += 1
        self.failed += int(status >= 400)
        self.limited += int(status == 429)
        if hit is not None and 200 <= status < 300:
            self.evaluated += 1
            self.hits += int(hit)
        self.samples.append(duration)

    def view(self):
        values = sorted(self.samples)
        return dict(
            calls=self.calls,
            errors=self.failed,
            limited=self.limited,
            evaluated=self.evaluated,
            hits=self.hits,
            hit_rate=round(self.hits / self.evaluated, 6) if self.evaluated else None,
            latency_samples=len(values),
            p50_ms=values[math.ceil(0.50 * len(values)) - 1],
            p95_ms=values[math.ceil(0.95 * len(values)) - 1],
        )


@dataclass
class _Bucket:
    last: float
    active: int = 0
    starts: deque = field(default_factory=deque)
    counts: dict = field(default_factory=dict)

    def enter(self, now, limit, concurrency):
        self.last = now
        if concurrency and self.active >= concurrency:
            return 1
        if limit:
            # Durations are rounded up to the end of the second. A new window
            # never admits more than the configured number in sixty seconds.
            while self.starts and self.starts[0][0] + 60 <= now:
                self.starts.popleft()
            if sum(n for _, n in self.starts) >= limit:
                return max(1, math.ceil(self.starts[0][0] + 60 - now))
            tick = math.ceil(now)
            if self.starts and self.starts[-1][0] == tick:
                self.starts[-1][1] += 1
            else:
                self.starts.append([tick, 1])
        self.active += 1
        return 0


class Usage:
    """One instance per FastAPI application. No persistent identifiers or counters."""

    def __init__(self):
        self.limit = _setting("REQUESTS_PER_MINUTE", 60000)
        self.concurrency = _setting("MAX_INFLIGHT", 4096)
        self.audit = bool(_setting("AUDIT", 1))
        self._salt = os.urandom(32)
        self.lock = threading.Lock()
        self.buckets = OrderedDict()

    def alias(self, *values):
        data = json.dumps(values, ensure_ascii=True, separators=(",", ":")).encode()
        return hashlib.blake2b(data, key=self._salt, digest_size=16).hexdigest()

    def scope(self, who, client=()):
        return self.alias(
            "access", who.tenant, who.subject, sorted(who.collections), who.write, client
        )

    def view(self, who):
        with self.lock:
            bucket = self.buckets.get(self.scope(who))
            return dict(
                requests_per_minute=self.limit,
                max_inflight=self.concurrency,
                active=bucket.active if bucket else 0,
                operations={k: v.view() for k, v in sorted(bucket.counts.items())}
                if bucket
                else {},
            )

    def enter(self, key):
        with self.lock:
            now = monotonic()
            if key not in self.buckets:
                if len(self.buckets) >= _MAX_SCOPES:
                    for old, item in self.buckets.items():
                        if not item.active and now - item.last >= 61:
                            del self.buckets[old]
                            break
                    else:
                        return None, 1
                self.buckets[key] = _Bucket(now)
            self.buckets.move_to_end(key)
            bucket = self.buckets[key]
            return bucket, bucket.enter(now, self.limit, self.concurrency)


class Trace:
    def __init__(self, usage):
        self.usage = usage
        self.started = monotonic()
        self.id = uuid4().hex
        self.operation = None
        self.key = None
        self.bucket = None
        self.admitted = False
        self.hit = None
        self.references = []

    def __enter__(self):
        self.token = _current.set(self)
        return self

    def __exit__(self, *_):
        _current.reset(self.token)

    def admit(self, who, client=()):
        self.key = self.usage.scope(who, client)
        self.bucket, retry = self.usage.enter(self.key)
        if retry:
            raise HTTPException(429, "Knowledge service busy", headers={"Retry-After": str(retry)})
        self.admitted = True

    def finish(self, scope, status):
        elapsed = round((monotonic() - self.started) * 1000, 3)
        # Use only a registered route template or a validated tool name.
        # Never log a path, an authorization header, a username or a search term.
        method = scope["method"]
        if method not in ("GET", "POST", "DELETE", "PUT", "HEAD", "OPTIONS", "PATCH"):
            method = "OTHER"
        route = getattr(scope.get("route"), "path", "unknown")
        operation = self.operation or f"{method} {route}"
        if self.bucket is not None:
            with self.usage.lock:
                if self.admitted:
                    self.bucket.active -= 1
                self.bucket.last = monotonic()
                self.bucket.counts.setdefault(operation, _Stats()).record(status, self.hit, elapsed)
        if self.usage.audit:
            event = dict(
                event="omnimind.request",
                utc=datetime.now(UTC).isoformat(timespec="milliseconds"),
                request_id=self.id,
                scope=self.key,
                operation=operation,
                status=status,
                ms=elapsed,
                hit=self.hit if 200 <= status < 300 else None,
                references=self.references if 200 <= status < 300 else [],
            )
            try:
                sys.stderr.write(json.dumps(event, separators=(",", ":")) + "\n")
            except (OSError, ValueError):
                pass


def admit_lamp(who, identity, action):
    trace = _current.get()
    if trace:
        trace.operation = "lamp." + action
        trace.admit(who, tuple(identity))


def _hit(value):
    if isinstance(value, list):
        return bool(value)
    if not isinstance(value, dict):
        return None
    if "grounded" in value:
        return bool(value["grounded"])
    if "status" in value:
        return value["status"] in {"located", "observed", "consistent", "matched", "mismatch"}
    for label in ("hits", "moments", "sequences", "pairs", "matches"):
        if isinstance(value.get(label), list):
            return bool(value[label])
    if isinstance(value.get("evidence"), dict):
        return bool(value["evidence"].get("evidence_id") or value["evidence"].get("id"))
    if "evidence_id" in value or "id" in value:
        return True
    return None


def _evidence(value, depth=0):
    if depth > 4:
        return
    if isinstance(value, list):
        for row in value[:8]:
            yield from _evidence(row, depth + 1)
    elif isinstance(value, dict):
        for name in ("id", "evidence_id"):
            key = value.get(name)
            if isinstance(key, str) and re.fullmatch(r"[a-f0-9]{32}", key):
                yield key
        for name in (
            "hits",
            "moments",
            "sequences",
            "pairs",
            "segments",
            "citations",
            "first",
            "then",
            "attachments",
            "evidence",
            "matches",
        ):
            if name in value:
                yield from _evidence(value[name], depth + 1)


def observed(result, *, tool=None):
    """Capture only result shape. No response parsing or media copies."""
    trace = _current.get()
    if trace:
        if tool:
            trace.operation = "mcp." + tool
        trace.hit = _hit(result)
        if trace.usage.audit:
            for key in _evidence(result):
                ref = trace.usage.alias("evidence", trace.key, key)
                if ref not in trace.references:
                    trace.references.append(ref)
                if len(trace.references) >= 8:
                    break
    return result
