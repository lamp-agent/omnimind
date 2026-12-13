"""Compare two exact-search implementations on five unlabeled ViDoRe questions."""

from __future__ import annotations

import argparse
import ctypes
import gc
import hashlib
import importlib.util
import multiprocessing
import os
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from time import perf_counter
from unittest.mock import patch

from omnimind import retrieval
from omnimind.core import KnowledgeBase

from . import vidore_lexical as pages
from .vidore_data import SPLITS

REFERENCE = "08faab83713f898fc67d5e862cb84007c773562f"
REFERENCE_SHA = "e53cfe79ff7a896ddfe70790c805974e51cb2c6aaea09a9619a24aabc60824d1"
# Combined ordered IDs from the first five English rows of the frozen full Finance run.
FINANCE_SHA = "cef0639d21d4eb5bf93a81a48158b50a7cdb24da3a10d192bb001594c36d84e3"
PAIRS = (("old", 64), ("new", 64), ("old", 128), ("new", 128))
ORDERS = {"forward": (*PAIRS, ("new", 0)), "reverse": tuple(reversed(PAIRS))}


def _reference_source():
    """Use a single pinned Git blob. Never switch branches or load a caller-supplied module."""
    result = subprocess.run(
        ["git", "cat-file", "blob", REFERENCE + ":src/omnimind/retrieval.py"],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        check=False,
    )
    if result.returncode:
        raise RuntimeError(f"The local checkout needs history containing {REFERENCE}")
    if hashlib.sha256(result.stdout).hexdigest() != REFERENCE_SHA:
        raise ValueError("Unexpected SHA-256 for reference retriever")
    return result.stdout


def _io_counter():
    if os.name != "nt":
        return None
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.GetCurrentProcess.restype = ctypes.c_void_p
    handle = kernel.GetCurrentProcess()
    values = ctypes.c_ulonglong * 6
    kernel.GetProcessIoCounters.argtypes = [ctypes.c_void_p, ctypes.POINTER(values)]
    kernel.GetProcessIoCounters.restype = ctypes.c_int

    def read():
        sample = values()
        if not kernel.GetProcessIoCounters(handle, ctypes.byref(sample)):
            raise ctypes.WinError(ctypes.get_last_error())
        return sample[3], sample[4]

    return read


def _measure(kb, inputs, questions, docs, bm25, blank, tie, counter):
    elapsed = 0.0
    read = written = 0
    ranks = {m: {} for m in pages.METHODS}
    for qid, query in questions.items():
        for method in pages.METHODS:
            before = counter() if counter else None
            start = perf_counter()
            if method == "whole":
                hits = bm25.rank(query)
            elif method == "rrf":
                hits = pages.rrf(ranks["whole"][qid], ranks["hybrid"][qid], tie)
            else:
                hits = pages._grouped(kb, query, method, inputs, blank, docs)
            elapsed += perf_counter() - start
            if counter:
                after = counter()
                read += after[0] - before[0]
                written += after[1] - before[1]
            ranks[method][qid] = hits
    return {
        "seconds": elapsed,
        "read_bytes": read if counter else None,
        "write_bytes": written if counter else None,
        "cache_bytes": kb._retriever._size,
        "rankings_sha256": hashlib.sha256(pages._json(ranks)).hexdigest(),
    }


def _worker(scratch, inputs, questions, docs, order):
    spec = importlib.util.spec_from_file_location(
        "omnimind._cache_reference", scratch / "reference.py"
    )
    previous = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(previous)
    counter = _io_counter()
    tie = {pid: i for i, pid in enumerate(inputs)}
    blank = {pid for pid, text in inputs.items() if not text.strip()}
    bm25 = pages.PageBM25(inputs)
    trials = []
    kb = KnowledgeBase(scratch / "catalog")
    try:
        for name, budget in order:
            os.environ["OMNIMIND_CACHE_MB"] = str(budget)
            kb._retriever = (previous if name == "old" else retrieval).Retriever(kb)
            gc.collect()
            row = _measure(kb, inputs, questions, docs, bm25, blank, tie, counter)
            if row["cache_bytes"] > budget * 1024**2:
                raise RuntimeError("Retriever exceeded configured array budget")
            trials.append({"version": name, "budget_mib": budget, **row})
    finally:
        kb.close()
    return trials


def compare(data_dir: Path, output: Path):
    """Only a new scratch catalog can be opened. The output keeps aggregate measurements."""
    output = output.resolve()
    if output.exists() or any((p / "catalog.sqlite3").exists() for p in output.parents):
        raise FileExistsError("Choose a new output directory outside any existing catalog")
    source = _reference_source()
    inputs, queries = pages._inputs(data_dir)
    questions = dict(list(queries.items())[:5])
    if len(questions) != 5:
        raise ValueError("Expected at least five English questions")
    blank = {pid for pid, text in inputs.items() if not text.strip()}
    output.mkdir(parents=True, exist_ok=False)
    results = {}
    with tempfile.TemporaryDirectory(dir=output) as tmp, patch.dict(os.environ):
        for key in list(os.environ):
            if key.startswith("OMNIMIND_"):
                del os.environ[key]
        os.environ.update(OMNIMIND_ENCODER="local", OMNIMIND_ANN="exact", OMNIMIND_AUDIO_MODE="off")
        scratch = Path(tmp)
        (scratch / "reference.py").write_bytes(source)
        kb = KnowledgeBase(scratch / "catalog")
        try:
            docs, chunks = pages._catalog(kb, inputs, blank, scratch)
        finally:
            kb.close()
        # Use a fresh process per order, a fresh vector cache per trial and one disposable catalog.
        for name, order in ORDERS.items():
            with ProcessPoolExecutor(
                max_workers=1, mp_context=multiprocessing.get_context("spawn")
            ) as pool:
                results[name] = pool.submit(
                    _worker, scratch, inputs, questions, docs, order
                ).result()
    hashes = {r["rankings_sha256"] for group in results.values() for r in group}
    if len(hashes) != 1:
        raise ValueError("Ordered page IDs differ across trials")
    if data_dir.name == "finance_en" and hashes != {FINANCE_SHA}:
        raise ValueError("Ordered page IDs differ from the archived Finance rankings")
    report = {
        "dataset": f"vidore/vidore_v3_{data_dir.name}",
        "revision": SPLITS[data_dir.name]["revision"],
        "pages": len(inputs),
        "chunks": chunks,
        "english_queries": len(questions),
        "methods": list(pages.METHODS),
        "limit": pages.LIMIT,
        "old_commit": REFERENCE,
        "old_sha256": REFERENCE_SHA,
        "new_sha256": hashlib.sha256(Path(retrieval.__file__).read_bytes()).hexdigest(),
        "trials": results,
    }
    (output / "report.json").write_bytes(pages._json(report))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "data_dir", type=Path, help="Pinned ViDoRe folder ending in finance_en or hr"
    )
    parser.add_argument("output", type=Path, help="New output directory, outside any catalog")
    args = parser.parse_args()
    print(pages._json(compare(args.data_dir, args.output)).decode(), end="")


if __name__ == "__main__":
    main()
