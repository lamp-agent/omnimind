"""Build and replay a frozen, synthetic SQLite index with the real retrieval stack."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import shutil
import sqlite3
import statistics
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omnimind import __version__, evidence_review, retrieval
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import LookupRequest, lookup
from omnimind.storage import PAGE_SCHEMA, SCHEMA
from omnimind.types import Principal

PROTOCOL = "omnimind-scale-v1"
SEED = 20261231
GROUP = 100
MODES = ("lookup", "lexical", "dense", "hybrid")
CURRENT = "2026-12-01T00:00:00.000000+00:00"
PAST = "2026-11-01T00:00:00.000000+00:00"
DATA = "fixture.sqlite3"


def _json(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _spec(rows: int, dim: int) -> dict:
    if type(rows) is not int or not 8 <= rows <= 10_000_000:
        raise ValueError("Choose 8 through 10,000,000 current rows")
    if type(dim) is not int or not 16 <= dim <= 8192:
        raise ValueError("Choose 16 through 8192 dimensions")
    return dict(
        protocol=PROTOCOL,
        seed=SEED,
        synthetic=True,
        public_rows=rows,
        dimensions=dim,
        segments_per_document=GROUP,
        control_rows=6,
        public_documents=math.ceil(rows / GROUP),
    )


def _code(n):
    return f"MX{n:08d}"


class _Encoder:
    """The query and the matching record share an arbitrary deterministic unit vector."""

    def __init__(self, dim):
        self.dim = dim
        self.name = f"scale-v1-{SEED}-{dim}"

    def vectors(self, keys):
        data = b"".join(hashlib.shake_256(f"{SEED}/{k}".encode()).digest(self.dim) for k in keys)
        rows = np.frombuffer(data, dtype="u1").astype("<f4").reshape(-1, self.dim)
        rows -= 127.5
        # Exact sums of squares of twice the coordinates fit in float64.
        rows /= np.sqrt(np.sum(rows * rows, dtype=np.float64, axis=1, keepdims=True))
        return rows

    def encode(self, segments):
        return self.vectors([s.text for s in segments])


def _populate(db, spec):
    db.execute("PRAGMA foreign_keys=ON")
    db.execute("PRAGMA journal_mode=WAL")
    db.executescript(SCHEMA + PAGE_SCHEMA)
    encoder = _Encoder(spec["dimensions"])
    digest = hashlib.sha256(_json(spec))
    db.executemany(
        "INSERT INTO settings(key,value) VALUES(?,?)",
        [("encoder", encoder.name), ("catalog_id", digest.hexdigest()[:32]), ("epoch", "1")],
    )
    count = spec["public_rows"]
    seq = 0

    def add(key, records, tenant="support", collection="manuals", retired=False):
        nonlocal seq
        codes = [_code(i) for i in records]
        matrix = encoder.vectors(codes)
        name = "manual-00000000" if retired else key
        version = 2 if key == "manual-00000000" else 1
        texts = [f"Code: {code}\nRemedy: R{i:08d}" for code, i in zip(codes, records, strict=True)]
        body = "\n".join(texts).encode()
        doc = (
            key,
            tenant,
            collection,
            name,
            "manual",
            version,
            PAST if retired else CURRENT,
            CURRENT if retired else None,
            hashlib.sha256(body).hexdigest(),
            ".txt",
            '["model","v2"]',
            "text",
            len(body),
            len(records),
            PROTOCOL,
        )
        db.execute(
            """INSERT INTO documents(id,tenant,collection,source,title,version,created_at,
              retired_at,digest,suffix,tags,modality,size,segments,extractor)
              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            doc,
        )
        digest.update(_json(doc))
        digest.update(matrix.tobytes())
        chunks, terms, vectors = [], [], []
        for pos, (i, code, text) in enumerate(zip(records, codes, texts, strict=True)):
            seq += 1
            eid = f"row-{i:08d}" if key.startswith("manual-") else f"{key}-{pos}"
            start = pos * (len(text) + 1)
            meta = f'{{"char_start":{start},"char_end":{start + len(text)}}}'
            chunks.append((seq, eid, key, pos, text, meta))
            terms.append((seq, f"code {code.lower()} remedy r{i:08d}"))
            vectors.append((seq, matrix[pos].tobytes()))
        digest.update(_json(chunks))
        digest.update(_json(terms))
        db.executemany(
            """INSERT INTO chunks(seq,id,doc,pos,modality,text,meta)
               VALUES(?,?,?,?,'text',?,?)""",
            chunks,
        )
        db.executemany("INSERT INTO vectors(seq,vec) VALUES(?,?)", vectors)
        db.executemany("INSERT INTO words(rowid,heading,body) VALUES(?,'manual model v2',?)", terms)

    # Place distractors before the accessible records, including exact vector ties.
    # The second code exists only in inaccessible or retired material.
    controls = (0, count)
    add("retired", controls, retired=True)
    add("private", controls, collection="internal")
    add("other", controls, tenant="other")
    for start in range(0, count, GROUP):
        add(f"manual-{start:08d}", range(start, min(count, start + GROUP)))
        if (start + GROUP) % 5000 == 0:
            db.commit()
            if (start + GROUP) % 100000 == 0:
                print(f"{start + GROUP:,} public rows", file=sys.stderr, flush=True)
    db.commit()
    return digest.hexdigest()


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf8", newline="\n") as stream:
        json.dump(value, stream, indent=2, sort_keys=True, allow_nan=False)
        stream.write("\n")


def build(root: Path, rows: int, dim: int):
    spec = _spec(rows, dim)
    root.mkdir(parents=True, exist_ok=False)
    start = time.perf_counter()
    catalog = root / DATA
    with closing(sqlite3.connect(catalog)) as db:
        digest = _populate(db, spec)
    seal = {
        **spec,
        "build_version": __version__,
        "corpus_sha256": digest,
        "build_seconds": round(time.perf_counter() - start, 6),
        "index_bytes": catalog.stat().st_size,
        "index_sha256": _sha(catalog),
    }
    # Publish the manifest only after the writer has closed and the WAL was checkpointed.
    _write(root / "manifest.json", seal)
    return seal


def _counters():
    """Read process-wide IO counters and peak resident bytes, never machine-wide totals."""
    if sys.platform == "win32":
        import ctypes as c

        kernel = c.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = c.c_void_p
        handle = c.c_void_p(kernel.GetCurrentProcess())
        io = (c.c_ulonglong * 6)()

        class Memory(c.Structure):
            _fields_ = [
                ("cb", c.c_uint32),
                ("faults", c.c_uint32),
                ("peak", c.c_size_t),
                ("rest", c.c_size_t * 7),
            ]

        mem = Memory()
        mem.cb = c.sizeof(mem)
        if not kernel.K32GetProcessMemoryInfo(handle, c.byref(mem), mem.cb):
            raise c.WinError(c.get_last_error())
        if not kernel.GetProcessIoCounters(handle, c.byref(io)):
            raise c.WinError(c.get_last_error())
        return io[3], io[4], mem.peak
    import resource

    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak = rss if sys.platform == "darwin" else rss * 1024
    try:
        counters = dict(s.split(": ") for s in Path("/proc/self/io").read_text().splitlines())
        return int(counters["rchar"]), int(counters["wchar"]), peak
    except (OSError, KeyError):
        return None, None, peak


def _copy(root, scratch):
    manifest = root / "manifest.json"
    source = root / DATA
    if source.is_symlink() or manifest.is_symlink():
        raise ValueError("Expected a frozen scale fixture")
    seal = json.loads(manifest.read_bytes())
    spec = _spec(seal["public_rows"], seal["dimensions"])
    if not spec.items() <= seal.items() or source.stat().st_size != seal["index_bytes"]:
        raise ValueError("Unexpected scale manifest")
    catalog = scratch / "catalog.sqlite3"
    shutil.copyfile(source, catalog)
    if _sha(catalog) != seal["index_sha256"]:
        raise ValueError("Scale index checksum mismatch")
    return seal


def _schedule(rows, calls):
    # 0 has duplicate matches across a tenant, a denied collection and a past revision.
    # rows is an absent code whose only matches are outside the permitted current subset.
    result = [0]
    for i in range(1, calls):
        rand = int.from_bytes(hashlib.sha256(f"{SEED}/{i}".encode()).digest()[:8], "big")
        result.append(rows if i % 4 == 3 else rand % rows)
    return result


def _query(kb, mode, who, target, rows, approx, *, group_by="evidence"):
    needle = _code(target)
    if mode == "lookup":
        request = LookupRequest(code=needle, required_tags=["model", "v2"])
        start = time.perf_counter_ns()
        result = lookup(kb, who, request)
        elapsed = time.perf_counter_ns() - start
        if result["truncated"]:
            raise RuntimeError("Unexpected truncated lookup")
        hits = result["hits"]
    else:
        start = time.perf_counter_ns()
        hits = kb.search(who, needle, mode=mode, limit=5, group_by=group_by)
        elapsed = time.perf_counter_ns() - start
    ids = [h["evidence_id" if mode == "lookup" else "id"] for h in hits]
    for eid, h in zip(ids, hits, strict=True):
        if not (
            eid.startswith("row-") and h["collection"] == "manuals" and 0 <= int(eid[4:]) < rows
        ):
            raise RuntimeError("Retrieved an out-of-scope or retired record")
        n = int(eid[4:])
        if h["document_id"] != f"manual-{n // GROUP * GROUP:08d}" or h["version"] != (
            2 if n < GROUP else 1
        ):
            raise RuntimeError("Wrong document or revision")
    if group_by == "document" and len({h["document_id"] for h in hits}) != len(hits):
        raise RuntimeError("Duplicate document in grouped ranking")
    if len(ids) != len(set(ids)) or len(ids) > 5:
        raise RuntimeError("Duplicate or excessive hits")
    top = f"row-{target:08d}"
    positive = target != rows
    correct = bool(positive and ids and ids[0] == top)
    if mode in ("lookup", "lexical"):
        if ids != ([top] if positive else []):
            raise RuntimeError(f"{mode} returned the wrong record set")
    elif positive and not correct and not approx:
        raise RuntimeError(f"{mode} returned the wrong exact nearest neighbor")
    return elapsed, ids, correct


def _measure(kb, mode, targets, rows, workers, approx, *, collect=None, group_by="evidence"):
    def worker(slot):
        barrier.wait(timeout=30)
        return [
            (i, _query(kb, mode, who, targets[i], rows, approx, group_by=group_by))
            for i in range(slot, len(targets), workers)
        ]

    who = Principal("support", frozenset({"manuals"}), subject="reader")
    barrier = threading.Barrier(workers + 1)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [pool.submit(worker, i) for i in range(workers)]
        r0, w0, _ = _counters()
        cpu = time.process_time()
        start = time.perf_counter()
        barrier.wait(timeout=30)
        results = [pair for future in futures for pair in future.result()]
        wall = time.perf_counter() - start
        cpu = time.process_time() - cpu
        r, w, peak = _counters()
    ordered = [result for _, result in sorted(results)]
    elapsed = sorted(t for t, _, _ in ordered)
    rankings = [ids for _, ids, _ in ordered]
    if collect is not None:
        collect.extend(rankings)
    positives = sum(t != rows for t in targets)
    return {
        "workers": workers,
        "calls": len(targets),
        "wall_seconds": round(wall, 6),
        "cpu_seconds": round(cpu, 6),
        "calls_per_second": round(len(targets) / wall, 3),
        "p50_ms": round(statistics.median(elapsed) / 1e6, 4),
        "p95_ms": round(elapsed[math.ceil(len(elapsed) * 0.95) - 1] / 1e6, 4),
        "max_ms": round(elapsed[-1] / 1e6, 4),
        "peak_rss_bytes_to_date": peak,
        "read_bytes": r - r0 if r is not None and r0 is not None else None,
        "written_bytes": w - w0 if w is not None and w0 is not None else None,
        "positives": positives,
        "top1_hits": sum(ok for _, _, ok in ordered),
        "negatives": len(targets) - positives,
        "negative_empty": sum(
            t == rows and not ids for t, ids in zip(targets, rankings, strict=True)
        ),
        "rankings_sha256": hashlib.sha256(_json(rankings)).hexdigest(),
    }


def _trial(scratch, seal, mode, targets, workers, engine):
    ann = scratch / "ann-v1"
    rows = seal["public_rows"]
    approx = engine == "usearch" and mode in ("dense", "hybrid")
    start = time.perf_counter()
    with closing(KnowledgeBase(scratch, encoder=_Encoder(seal["dimensions"]))) as kb:
        opened = time.perf_counter() - start
        who = Principal("support", frozenset({"manuals"}))
        visible = kb.stats(who)
        if visible != {"documents": seal["public_documents"], "segments": rows, "collections": 1}:
            raise RuntimeError("Unexpected active scope")
        built = any(ann.glob("*/*.usearch"))
        first = _measure(kb, mode, [0], rows, 1, approx)
        if approx and not any(ann.glob("*/*.usearch")):
            raise RuntimeError("USearch did not produce an index")
        print(f"{mode} first {first['p50_ms']} ms", file=sys.stderr, flush=True)
        trials = []
        for n in workers:
            group = _measure(kb, mode, targets, rows, n, approx)
            print(f"{mode} workers={n} p95={group['p95_ms']} ms", file=sys.stderr, flush=True)
            if trials and trials[0]["rankings_sha256"] != group["rankings_sha256"]:
                raise RuntimeError("Inconsistent rankings across worker counts")
            trials.append(group)
        return {
            "open_seconds": round(opened, 6),
            "ann_before_first": built,
            "first": first,
            "warm": trials,
        }


def replay(
    root, *, modes=MODES, workers=(1, 4, 8), calls=24, engine="exact", cache_mb=64, spill_mb=0
):
    if not modes or len(set(modes)) != len(modes) or not set(modes) <= set(MODES):
        raise ValueError("Choose distinct lookup, lexical, dense or hybrid modes")
    if (
        not workers
        or len(set(workers)) != len(workers)
        or not 1 <= min(workers) <= max(workers) <= min(calls, 8)
    ):
        raise ValueError("Select distinct worker counts from one to eight, no more than calls")
    if type(spill_mb) is not int or not 0 <= spill_mb <= 65536:
        raise ValueError("Invalid temporary vector budget")
    if type(cache_mb) is not int or not 0 <= cache_mb <= 65536:
        raise ValueError("Invalid vector cache budget")
    if type(calls) is not int or not 4 <= calls <= 100000 or engine not in {"exact", "usearch"}:
        raise ValueError("Invalid replay parameters")
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        OMNIMIND_ANN=engine,
        OMNIMIND_ANN_MIN_ROWS="0",
        OMNIMIND_QUERY_CACHE_MB="0",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_CACHE_MB=str(cache_mb),
        OMNIMIND_VECTOR_SPILL_MB=str(spill_mb),
    )
    with (
        patch.dict(os.environ, config, clear=True),
        tempfile.TemporaryDirectory(prefix="scale-", dir=root.parent) as temp,
    ):
        scratch = Path(temp)
        seal = _copy(root, scratch)
        targets = _schedule(seal["public_rows"], calls)
        result = {
            "fixture": seal,
            "version": __version__,
            "platform": platform.system(),
            "python": platform.python_version(),
            "numpy": np.__version__,
            "sqlite": sqlite3.sqlite_version,
            "retrieval_sha256": _sha(Path(retrieval.__file__)),
            "lookup_sha256": _sha(Path(evidence_review.__file__)),
            "engine": engine,
            "cache_mb": cache_mb,
            "spill_mb": spill_mb,
            "limit": 5,
            "targets_sha256": hashlib.sha256(_json(targets)).hexdigest(),
            "modes": {m: _trial(scratch, seal, m, targets, workers, engine) for m in modes},
            "ann_bytes": sum(
                p.stat().st_size for p in (scratch / "ann-v1").rglob("*") if p.is_file()
            ),
        }
        if engine == "usearch":
            import usearch

            result["usearch"] = usearch.__version__
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    make = commands.add_parser("build", help="Create a new synthetic fixture directory")
    make.add_argument("directory", type=Path)
    make.add_argument("--rows", type=int, required=True)
    make.add_argument("--dimensions", "--dim", type=int, default=64)
    run = commands.add_parser("run", help="Verify a fixture and search a temporary copy")
    run.add_argument("directory", type=Path)
    run.add_argument("--modes", choices=MODES, nargs="+", default=MODES)
    run.add_argument("--workers", type=int, nargs="+", default=(1, 4, 8))
    run.add_argument(
        "--calls", type=int, default=24, help="Total warm calls per mode and worker count"
    )
    run.add_argument("--engine", choices=["exact", "usearch"], default="exact")
    run.add_argument("--cache-mb", type=int, default=64)
    run.add_argument("--spill-mb", type=int, default=0)
    run.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.action == "build":
        print(json.dumps(build(args.directory, args.rows, args.dimensions), indent=2))
    else:
        if args.output and (
            args.output.exists() or args.output.resolve().is_relative_to(args.directory.resolve())
        ):
            parser.error("Use a new output file outside the fixture directory")
        report = replay(
            args.directory,
            modes=args.modes,
            workers=args.workers,
            calls=args.calls,
            engine=args.engine,
            cache_mb=args.cache_mb,
            spill_mb=args.spill_mb,
        )
        if args.output:
            _write(args.output, report)
        else:
            print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
