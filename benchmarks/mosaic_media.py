"""Verify the original MOSAIC media locally. Downloads require --download.

Check rights for your intended use before fetching any data. The pinned dataset
has no explicit redistribution license. See docs/mosaic-media.md.
"""

from __future__ import annotations

import argparse
import email.utils
import hashlib
import json
import re
import sys
import tempfile
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import unquote

import httpx
import numpy as np

from omnimind import media

from .mosaic import CANONICAL_IDS, PILOT_PERSONAS, REVISION, questions

DATASET = "gzone0111/MOSAIC"
_TREE = f"https://huggingface.co/api/datasets/{DATASET}/tree/{REVISION}/"
_FILES = f"https://huggingface.co/datasets/{DATASET}/resolve/{REVISION}/"
_LABELS = "dataset/stage2_human_filtered/"
_LABEL = re.compile(_LABELS + r"stage2_with_media_([0-9a-f]{8})\.json")
_ATTACHMENT = re.compile(
    r"dataset/media/(audio|image|video)/(evidence|required|filler)/[a-zA-Z0-9_.-]+\.(mp3|png|mp4)"
)
_MAX_BYTES = 16 * 1024**2


@dataclass(frozen=True)
class Scope:
    people: int
    questions: int
    media: int
    size: int
    ids: str
    git_inventory: str
    labels: str
    content: str


SCOPES = {
    "pilot": Scope(
        2,
        28,
        314,
        306_880_221,
        "df2ccd2587e7bf9263fc8f8d0e336782bd4ea8e187f2fc86ab11bbe0590922a5",
        "43657243034457c459001367fa4ed1efcc531eec694761b588d86f0d340fb26d",
        "01f65d72c489d4f15442b650f4f8ff7ee6efe59abae15b30a78c51b50cf9d503",
        "2c6c27681c149d1c864ac498cabac1d618fb1fd240a405b9902d276b2468decf",
    ),
    "all": Scope(
        70,
        923,
        10_765,
        9_309_401_205,
        CANONICAL_IDS,
        "fbf62463c323d88c32f583cc873b9d46643debdba77100561048913d291ab633",
        "337297f683482ce37be5f006aafb11da5f573de9d668d9605958cbbe8e63c555",
        "1cd5c44dedcf03c4396dc03738c7ca78b0aa855b691244eeb6d690409f0ea168",
    ),
}


def _hash(rows) -> str:
    return hashlib.sha256("\n".join(sorted(rows)).encode()).hexdigest()


def _fingerprint(digests: dict[str, str]) -> str:
    return _hash(f"{name}\t{digest}" for name, digest in digests.items())


def _path(root: Path, name: str) -> Path:
    if not (_LABEL.fullmatch(name) or _ATTACHMENT.fullmatch(name)):
        raise ValueError("Invalid MOSAIC release path")
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink():
        raise ValueError("Unsafe MOSAIC release path")
    return path


def _check(path: Path, size: int | None = None, expected: str | None = None) -> str:
    if not path.is_file():
        raise ValueError("Expected a regular MOSAIC file")
    n = path.stat().st_size
    if not 0 < n <= _MAX_BYTES or (size is not None and n != size):
        raise ValueError("Unexpected MOSAIC file size")
    with path.open("rb") as handle:
        if expected and len(expected) == 40:
            contents = handle.read()
            original = hashlib.sha1(b"blob %d\0" % n + contents).hexdigest()
            digest = hashlib.sha256(contents).hexdigest()
        else:
            digest = original = hashlib.file_digest(handle, "sha256").hexdigest()
    if expected and original != expected:
        raise ValueError("MOSAIC source hash mismatch")
    return digest


class _Throttle:
    def __init__(self):
        self.until = 0.0
        self.lock = threading.Lock()

    def before(self, request):
        host = request.url.host
        if (
            request.method != "GET"
            or request.url.scheme != "https"
            or request.url.port is not None
            or not (host == "huggingface.co" or host.endswith((".huggingface.co", ".hf.co")))
        ):
            raise ValueError("Unexpected MOSAIC download destination")
        while (remaining := self.until - time.monotonic()) > 0:
            time.sleep(remaining)

    def after(self, response):
        delay = 0
        limit = re.search(r";r=(\d+);t=(\d+)", response.headers.get("ratelimit", ""))
        if limit and int(limit[1]) <= 20:
            delay = int(limit[2]) + 2
        value = response.headers.get("Retry-After")
        if value:
            if value.isdecimal():
                delay = max(delay, int(value) + 1)
            else:
                stamp = email.utils.parsedate_to_datetime(value).timestamp()
                delay = max(delay, stamp - time.time() + 1)
        elif response.status_code == 429:
            delay = max(delay, 60)
        if delay:
            with self.lock:
                self.until = max(self.until, time.monotonic() + delay)


def _retry(action):
    for attempt in range(5):
        try:
            return action()
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in {408, 425, 429, 500, 502, 503, 504}:
                raise RuntimeError(
                    f"Release fetch failed with HTTP {exc.response.status_code}"
                ) from None
        except (httpx.RequestError, EOFError):
            pass
        if attempt < 4:
            time.sleep(2**attempt)
    raise RuntimeError("Interrupted transfer. Retry to resume verified release files.")


def _listing(client, folder):
    url = _TREE + folder
    visited = set()
    while url:
        if url in visited or unquote(url.partition("?")[0]) != _TREE + folder:
            raise ValueError("Unexpected pagination URL")
        visited.add(url)
        response = _retry(lambda url=url: client.get(url).raise_for_status())
        for item in response.json():
            if item["type"] == "file":
                name = item["path"]
                yield name, (item["size"], item.get("lfs", item)["oid"])
        url = response.links.get("next", {}).get("url")


def _fetch(client, root: Path, name: str, info: tuple[int, str]) -> str:
    size, digest = info
    if not 0 < size <= _MAX_BYTES:
        raise ValueError("Unexpected MOSAIC file size")
    target = _path(root, name)
    if target.exists():
        return _check(target, size, digest)
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(target.name + ".part")
    if partial.is_symlink() or (
        partial.exists() and (not partial.is_file() or partial.stat().st_nlink > 1)
    ):
        raise ValueError("Unsafe temporary file")

    def transfer():
        offset = partial.stat().st_size if partial.is_file() else 0
        if offset == size:
            return
        headers = {"Range": f"bytes={offset}-"} if 0 < offset < size else {}
        with client.stream("GET", _FILES + name, headers=headers) as response:
            response.raise_for_status()
            append = response.status_code == 206
            if (
                append
                and response.headers.get("content-range") != f"bytes {offset}-{size - 1}/{size}"
            ):
                raise ValueError("Invalid MOSAIC byte range")
            if response.status_code not in (200, 206):
                raise ValueError("Unexpected MOSAIC download status")
            with partial.open("ab" if append else "wb") as out:
                for data in response.iter_bytes(65536):
                    if out.tell() + len(data) > size:
                        raise ValueError("Oversized MOSAIC response")
                    out.write(data)
                if out.tell() != size:
                    raise EOFError

    _retry(transfer)
    try:
        result = _check(partial, size, digest)
    except ValueError:
        partial.rename(partial.with_suffix(f".bad-{time.time_ns()}"))
        raise
    partial.replace(target)
    return result


def _download(client, root, items, workers):
    pool = ThreadPoolExecutor(workers)
    try:

        def fetch(name):
            return name, _fetch(client, root, name, items[name])

        for i, _ in enumerate(pool.map(fetch, sorted(items)), 1):
            if i % 200 == 0:
                print(f"Verified {i}/{len(items)} release files", file=sys.stderr, flush=True)
    finally:
        pool.shutdown(cancel_futures=True)


def _prepare(root: Path, scope: str, workers: int, client=None) -> tuple[dict, list[str]]:
    spec = SCOPES[scope]
    folder = root / _LABELS
    if not folder.resolve().is_relative_to(root):
        raise ValueError("Unsafe MOSAIC source directory")
    if client is not None:
        metadata = {
            name: info
            for name, info in _listing(client, _LABELS.rstrip("/"))
            if (match := _LABEL.fullmatch(name)) and (scope == "all" or match[1] in PILOT_PERSONAS)
        }
        if (
            _hash(f"{p}\t{size}\t{oid}" for p, (size, oid) in metadata.items())
            != spec.git_inventory
        ):
            raise ValueError("MOSAIC Git inventory mismatch")
        _download(client, root, metadata, workers)
    paths = [p.relative_to(root).as_posix() for p in folder.glob("stage2_with_media_*.json")]
    if len(paths) != spec.people:
        raise ValueError("Unexpected persona count. Use separate pilot and full directories.")
    digests = {p: _check(_path(root, p)) for p in paths}
    if _fingerprint(digests) != spec.labels:
        raise ValueError("MOSAIC annotation checksum mismatch")
    ids = []
    needed = set()
    for item, _ in questions(root / "dataset", "native"):
        ids.append(item["question_id"])
        for session in item["haystack_sessions"]:
            for msg in session["messages"]:
                if attachment := msg.get("multimodal_content"):
                    rel = attachment["media_path"].partition("clean_output/media/")[2]
                    name = "dataset/media/" + rel
                    match = _ATTACHMENT.fullmatch(name)
                    if (
                        not match
                        or match[1] != attachment["modality"]
                        or media.modality_for(name) != match[1]
                    ):
                        raise ValueError("Unexpected attachment path or modality")
                    needed.add(name)
    if len(ids) != spec.questions or _hash(ids) != spec.ids or len(needed) != spec.media:
        raise ValueError("Unexpected MOSAIC population")
    if client is not None:
        folders = sorted({name.rsplit("/", 1)[0] for name in needed})
        assets = {
            name: meta
            for folder in folders
            for name, meta in _listing(client, folder)
            if name in needed
        }
        sha = {p: digest for p, (_, digest) in assets.items()}
        if assets.keys() != needed or _fingerprint(digests | sha) != spec.content:
            raise ValueError("MOSAIC LFS inventory mismatch")
        _download(client, root, assets, workers)
    return digests, sorted(needed)


def _decode(path: Path, kind: str) -> Counter:
    result = Counter()
    with closing(media.extract(path)) as stream:
        for seg in stream:
            if seg.modality != kind or (kind in ("video", "image") and not seg.image):
                raise ValueError("Inconsistent visual content")
            if kind == "audio" and seg.audio is None:
                raise ValueError("Missing audio")
            result["segments"] += 1
            result["frames"] += len(seg.frames)
            result["with_image"] += int(bool(seg.image))
            if seg.audio is not None:
                if not np.isfinite(seg.audio).all():
                    raise ValueError("Invalid audio samples")
                result["with_audio"] += 1
                result["nonzero_audio"] += int(seg.audio.any())
    if not result["segments"]:
        raise ValueError("No evidence in attachment")
    return result


def verify(root: Path, scope="pilot", *, download=False, workers=2, decode=False):
    """Only verified native payloads enter the decoder. Return aggregate counts."""
    root = root.resolve()
    spec = SCOPES[scope]
    if not 1 <= workers <= 4:
        raise ValueError("Expected 1 to 4 download workers")
    if download:
        print("Before downloading, check that the MOSAIC terms allow your use.", file=sys.stderr)
        gate = _Throttle()
        with httpx.Client(
            follow_redirects=True,
            trust_env=False,
            timeout=60,
            headers={"Accept-Encoding": "identity"},
            event_hooks={"request": [gate.before], "response": [gate.after]},
        ) as client:
            digests, paths = _prepare(root, scope, workers, client)
    else:
        digests, paths = _prepare(root, scope, workers)
    stats = {kind: Counter() for kind in ("audio", "image", "video")}
    for name in paths:
        path = _path(root, name)
        if not path.is_file():
            raise FileNotFoundError("Missing original attachment. Use --download to resume.")
        digests[name] = _check(path)
        channel = stats[media.modality_for(path)]
        channel["bytes"] += path.stat().st_size
        channel["files"] += 1
    total = sum(_path(root, p).stat().st_size for p in digests)
    if _fingerprint(digests) != spec.content or total != spec.size:
        raise ValueError("Unexpected MOSAIC content. Check the release or use a fresh directory.")
    if decode:
        failures = []
        for i, name in enumerate(paths, 1):
            kind = media.modality_for(name)
            try:
                stats[kind].update(_decode(_path(root, name), kind))
            except Exception as exc:
                failures.append({"path": name, "error": type(exc).__name__})
            if i % 200 == 0:
                print(f"Decoded {i}/{len(paths)} attachments", file=sys.stderr, flush=True)
        if failures:
            with tempfile.NamedTemporaryFile(
                dir=root,
                prefix="mosaic-errors-",
                suffix=".json",
                mode="w",
                encoding="utf8",
                delete=False,
            ) as log:
                json.dump(failures, log, indent=2)
            raise RuntimeError(
                f"{len(failures)} decode failures. See {Path(log.name).name} under --root."
            )
    return {
        "repo": DATASET,
        "revision": REVISION,
        "scope": scope,
        "personas": spec.people,
        "questions": spec.questions,
        "ids_sha256": spec.ids,
        "media": len(paths),
        "bytes": total,
        "content_sha256": spec.content,
        "decoded": decode,
        "by_modality": stats,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--root", required=True, type=Path, help="Private directory containing dataset/")
    p.add_argument("--scope", choices=SCOPES, default="pilot")
    p.add_argument(
        "--download", action="store_true", help="Fetch only after checking rights for your use"
    )
    p.add_argument("--workers", type=int, choices=range(1, 5), default=2)
    p.add_argument("--decode", action="store_true", help="Fully decode all verified attachments")
    print(json.dumps(verify(**vars(p.parse_args(argv))), indent=2))


if __name__ == "__main__":
    main()
