"""Measure scoped logit reuse against the same live catalog and CPU session."""

from __future__ import annotations

import argparse
import json
import os
import platform
import tempfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from pathlib import Path
from threading import Barrier
from time import perf_counter_ns
from unittest.mock import patch

from omnimind import __version__, rerank
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

from .encoder_latency import _BURST, _CUES, _FRESH, _digest, _subtitle
from .public_support import _configuration, _rerank_profile
from .support import _latency

_OWNER = Principal("demo", frozenset({"office"}), True)
_READER = Principal("demo", frozenset({"office"}), subject="staff")
_PROMPT = "员工手册 " + _FRESH[0][1]
_OTHER = "员工手册 " + _BURST[1]
_PROFILES = ("off", "on")


def _one(kb, prompt, gate=None):
    if gate:
        gate.wait(timeout=60)
    start = perf_counter_ns()
    hits = kb.search(_READER, prompt, collection="office", limit=8)
    latency = perf_counter_ns() - start
    if len(hits) != len(_CUES) or any("cross_encoder" not in h["scores"] for h in hits):
        raise RuntimeError("Expected the entire eight-passage reranking window")
    return latency, hits


def _paired(libraries, model, path):
    phases = {}
    for phase, prompt, count in [
        ("first", _PROMPT, 1),
        ("repeat", _PROMPT, 32),
        ("same", _OTHER, 4),
        ("revision", _PROMPT, 1),
    ]:
        if phase == "revision":
            path.write_text(_subtitle().replace("有效证件", "有效护照"), encoding="utf8")
            new = libraries["off"].ingest(_OWNER, path, "office")
            if new["version"] != 2:
                raise RuntimeError("Expected an updated revision")
        rows = {name: [] for name in _PROFILES}
        calls = dict.fromkeys(_PROFILES, 0)
        with patch.object(model, "score", wraps=model.score) as monitor:
            for i in range(1 if phase == "same" else count):
                for name in _PROFILES[:: -1 if i % 2 else 1]:
                    kb = libraries[name]
                    before = monitor.call_count
                    if phase == "same":
                        gate = Barrier(count)
                        with ThreadPoolExecutor(max_workers=count) as pool:
                            jobs = [pool.submit(_one, kb, prompt, gate) for _ in range(count)]
                            rows[name].extend(job.result() for job in jobs)
                    else:
                        rows[name].append(_one(kb, prompt))
                    calls[name] += monitor.call_count - before

        reference = rows["off"][0][1]
        if any(hits != reference for batch in rows.values() for _, hits in batch):
            raise RuntimeError("Search results differ")
        if phase == "revision" and any(h["document_id"] != new["id"] for h in reference):
            raise RuntimeError("Stale revision")
        if calls != {"off": count, "on": 0 if phase == "repeat" else 1}:
            raise RuntimeError("Unexpected number of reranker calls")
        phases[phase] = {
            name: dict(_latency([ns for ns, _ in batch]), model_calls=calls[name])
            for name, batch in rows.items()
        }
    return phases


def run(directory: Path):
    profile = _rerank_profile(directory)
    config = _configuration("local", None, "cpu", "float32")
    config.update(
        OMNIMIND_RERANK_MODEL=str(directory.resolve()),
        OMNIMIND_RERANK_THREADS="1",
        OMNIMIND_QUERY_CACHE_TTL="86400",
    )
    with (
        tempfile.TemporaryDirectory() as temp,
        patch.dict(os.environ, config, clear=True),
        ExitStack() as stack,
    ):
        root = Path(temp)
        libraries = {}
        for name, entries in zip(_PROFILES, (0, 256), strict=True):
            os.environ["OMNIMIND_RERANK_CACHE_ENTRIES"] = str(entries)
            libraries[name] = stack.enter_context(closing(KnowledgeBase(root / "index")))
        path = root / "员工手册.srt"
        path.write_text(_subtitle(), encoding="utf8")
        libraries["off"].ingest(_OWNER, path, "office")
        model = rerank._load_model(directory.resolve(), rerank.BUDGETS["full"].tokens)
        _one(libraries["off"], "员工手册 预热")
        _one(libraries["on"], "员工手册 预热")
        phases = _paired(libraries, model, path)
        return dict(
            protocol="omnimind-rerank-latency-v1",
            version=__version__,
            platform=platform.system(),
            python=platform.python_version(),
            encoder=libraries["on"].encoder.name,
            reranker=profile,
            panel_sha256=_digest([_CUES, _PROMPT, _OTHER]),
            identical_responses=True,
            phases=phases,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.exists() or args.output.resolve().is_relative_to(args.model.resolve()):
        parser.error("Choose a new file outside the model folder")
    report = run(args.model)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(report, stream, sort_keys=True, allow_nan=False, indent=2)
        stream.write("\n")


if __name__ == "__main__":
    main()
