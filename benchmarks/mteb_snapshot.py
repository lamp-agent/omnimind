"""Read pinned result trees and explicit task blobs from a local MTEB archive."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path


def git(repo: Path, *args: str, payload: bytes | None = None) -> bytes:
    # Do not follow ambient Git overrides, replace refs or fetch missing promisor objects.
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith("GIT_")}
    env.update(
        GIT_CONFIG_NOSYSTEM="1",
        GIT_CONFIG_GLOBAL=os.devnull,
        GIT_CEILING_DIRECTORIES=str(repo.resolve().parent),
        GIT_NO_LAZY_FETCH="1",
        GIT_ALLOW_PROTOCOL="",
        GIT_NO_REPLACE_OBJECTS="1",
        GIT_TERMINAL_PROMPT="0",
    )
    try:
        return subprocess.run(
            ["git", "-C", str(repo.resolve()), *args],
            env=env,
            stdin=subprocess.DEVNULL if payload is None else None,
            input=payload,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        raise ValueError("Git could not read the pinned commit, trees or blobs offline") from None


def manifest(listing: bytes, task: str, digest: str) -> list[tuple[str, str]]:
    filename = f"{task}.json".encode()
    records = sorted(
        line
        for line in listing.split(b"\0")
        if line.partition(b"\t")[2].rsplit(b"/", 1)[-1] == filename
    )
    signature = hashlib.sha256(b"\0".join(records) + b"\0").hexdigest()
    if not listing.endswith(b"\0") or signature != digest:
        raise ValueError("Incomplete or changed task manifest")
    pairs = []
    for record in records:
        header, path = record.decode("ascii").split("\t")
        pairs.append((path, header.split()[2]))
    return pairs


def read_blob(blob: str, raw: bytes) -> dict:
    header = f"blob {len(raw)}\0".encode()
    if hashlib.sha1(header + raw, usedforsecurity=False).hexdigest() != blob:
        raise ValueError("Git blob checksum mismatch")
    return json.loads(raw)


def results(repo: Path, commit: str, task: str, digest: str):
    """Read one pinned task selection in a single batch, without a checkout."""
    rows = manifest(git(repo, "ls-tree", "-r", "-z", commit), task, digest)
    ids = "".join(blob + "\n" for _, blob in rows).encode("ascii")
    stream = git(repo, "cat-file", "--batch", payload=ids)
    offset = 0
    for path, blob in rows:
        end = stream.index(b"\n", offset)
        key, kind, size = stream[offset:end].decode("ascii").split()
        offset = end + 1
        stop = offset + int(size)
        if key != blob or kind != "blob" or stream[stop : stop + 1] != b"\n":
            raise ValueError("Missing or misaligned task blob")
        yield path, blob, read_blob(blob, stream[offset:stop])
        offset = stop + 1
    if offset != len(stream):
        raise ValueError("Trailing task data")
