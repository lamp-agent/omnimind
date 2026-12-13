"""Pinned, checksum-verified ViDoRe v3 data. Retrieval reads only page and query inputs."""

from __future__ import annotations

import argparse
import hashlib
import os
import tempfile
import urllib.request
from functools import lru_cache
from pathlib import Path

# Each split contains the expected number of rows followed by (byte count, SHA256) pairs.
SPLITS = {
    "hr": {
        "revision": "0cdf0979f2c5a0fd3e335e6373b9da48a9fe3bc3",
        "corpus": (
            1110,
            (442091664, "79ae6980099204c7bc670317ef0ef31a0c9929c3e73476db64868a32f0594834"),
        ),
        "queries": (
            1908,
            (556978, "bbf0bfa70498e036e93b4b4567e37ce23ad3a658f2b7dd3567bbd70285c03606"),
        ),
        "qrels": (
            10386,
            (79602, "cebab8cba5e9c283de546a88ed1a99df2e4aa7fdfd6ea14e6332f94fda80040a"),
        ),
    },
    "finance_en": {
        "revision": "7f432c176d82e27546501ad8064a713ac3071809",
        "corpus": (
            2942,
            (449439390, "be17c9aa26e09d1e81fe6bf749ab220f129a99808d08315480a57c7f2b189e7f"),
            (367340393, "d7c0bc0dd3d8666476dc749d700b491c1b3e6335b4227b8563a75e4fec28b5f7"),
            (448564350, "4ee2a59bbc4d9c81726d6a231173a57022c79717e2690037083a8303ec43518d"),
        ),
        "queries": (
            1854,
            (505684, "3ab1f931bf8522750be06b300d5e8efe3b7cb68cb749705b19416b4032b7ad8b"),
        ),
        "qrels": (
            8766,
            (145165, "fedeef5802d0bcea2661601345222d40c98b7a09b09f142e63339aa0d671342d"),
        ),
    },
}
DEFAULT_DIR = Path("work/vidore/hr")
PARTS = ("corpus", "queries", "qrels")


def sources(data_dir, part):
    """Yield paths, URLs, byte counts and SHA-256 in the published shard order."""
    folder = Path(data_dir)
    if folder.name not in SPLITS or part not in PARTS:
        raise ValueError(f"Unsupported dataset or part: {folder.name} {part}")
    spec = SPLITS[folder.name]
    _, *files = spec[part]
    prefix = f"https://huggingface.co/datasets/vidore/vidore_v3_{folder.name}/resolve"
    for i, (size, digest) in enumerate(files):
        shard = f"test-{i:05}-of-{len(files):05}.parquet"
        path = folder / (part + ".parquet" if len(files) == 1 else f"{part}/{shard}")
        yield path, f"{prefix}/{spec['revision']}/{part}/{shard}?download=true", size, digest


@lru_cache(maxsize=32)
def _digest(path, mtime_ns, ctime_ns, size):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _verify(path, size, digest):
    stat = path.stat()
    if (
        stat.st_size != size
        or _digest(path.resolve(), stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size) != digest
    ):
        raise ValueError(f"Unexpected size or SHA-256 for {path}")


def verified_paths(data_dir, part):
    """Validate every shard before any reader parses the data."""
    paths = []
    for path, _, size, digest in sources(data_dir, part):
        _verify(path, size, digest)
        paths.append(path)
    return paths


def prepare(data_dir, parts=PARTS, *, download=False):
    """Verify local data. Only an explicit download option requests missing files."""
    for part in parts:
        for path, url, size, digest in sources(data_dir, part):
            if download and not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with tempfile.TemporaryDirectory(dir=path.parent) as staging:
                    stage = Path(staging) / path.name
                    with (
                        urllib.request.urlopen(url, timeout=120) as stream,
                        stage.open("xb") as out,
                    ):
                        while chunk := stream.read(1 << 20):
                            if out.tell() + len(chunk) > size:
                                raise ValueError(f"Too much data for {path}")
                            out.write(chunk)
                    _verify(stage, size, digest)
                    os.replace(stage, path)
            _verify(path, size, digest)
            print(f"{digest}  {path}", flush=True)


def read_columns(data_dir, part, columns):
    try:
        import pyarrow.parquet as pq
    except ImportError as exc:
        raise RuntimeError("Install the optional pyarrow>=20 package to read ViDoRe.") from exc

    paths = verified_paths(data_dir, part)
    table = pq.read_table([str(path) for path in paths], columns=columns)
    if len(table) != SPLITS[Path(data_dir).name][part][0]:
        raise ValueError(f"Unexpected number of {part} rows")
    return table


def load_inputs(data_dir=DEFAULT_DIR, languages=("english",)):
    """No supervision. Use verified_paths(data_dir, 'corpus') to stream optional image bytes."""
    pages = read_columns(data_dir, "corpus", ["corpus_id", "markdown"]).to_pylist()
    rows = read_columns(data_dir, "queries", ["query_id", "query", "language"]).to_pylist()
    selected = select_languages(rows, languages)
    return pages, [row for row in rows if row["language"] in selected]


def select_languages(rows, languages):
    available = {r["language"] for r in rows}
    if languages is None:
        return available
    if isinstance(languages, str):
        languages = (languages,)
    chosen = set(languages)
    if not chosen or chosen - available:
        raise ValueError(f"Languages must be drawn from {sorted(available)}")
    return chosen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("data_dir", type=Path, help="folder ending in hr or finance_en")
    parser.add_argument("--download", action="store_true", help="download missing files only")
    parser.add_argument("--parts", choices=PARTS, nargs="+", default=PARTS)
    args = parser.parse_args()
    prepare(args.data_dir, args.parts, download=args.download)


if __name__ == "__main__":
    main()
