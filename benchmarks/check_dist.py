"""Check package contents against this checkout without extracting either distribution."""

from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import tarfile
import tomllib
import zipfile
from email.parser import BytesParser
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]


def _digest(data):
    return hashlib.sha256(data).hexdigest()


def _payload(root):
    package = root / "src" / "omnimind"
    if (root / ".git").exists():
        # CI runs on an exact Git checkout. Ignore files created by builds or tests.
        paths = subprocess.check_output(
            ["git", "ls-tree", "-r", "--name-only", "-z", "HEAD", "--", "src/omnimind"],
            cwd=root,
        )
        names = {item.decode() for item in paths.split(b"\0") if item}
    else:
        # A source archive has no Git metadata. Check all runtime sources and assets.
        names = {
            p.relative_to(root).as_posix()
            for p in package.rglob("*")
            if p.is_file() and "__pycache__" not in p.parts
        }
    if "src/omnimind/__init__.py" not in names:
        raise ValueError("Missing package source")
    return {name: _digest((root / name).read_bytes()) for name in names}


def _compare(files, expected, *, archive, version, metadata):
    seen = set()
    for name, data in files:
        if name in seen:
            raise ValueError(f"Duplicate {archive} member: {name}")
        seen.add(name)
        if name not in expected:
            raise ValueError(f"Unexpected {archive} member: {name}")
        if expected[name] is not None and _digest(data) != expected[name]:
            raise ValueError(f"Changed {archive} member: {name}")
        if name == metadata:
            headers = BytesParser().parsebytes(data, headersonly=True)
            if headers["Name"] != "lamp-omnimind" or headers["Version"] != version:
                raise ValueError(f"Wrong {archive} project name or version")
    if missing := expected.keys() - seen:
        raise ValueError(f"Incomplete {archive}: {sorted(missing)}")


def _sources(archive):
    for member in archive:
        if member.isdir():
            continue
        if not member.isfile():
            raise ValueError("A source distribution must contain only regular files")
        with archive.extractfile(member) as stream:
            yield member.name, stream.read()


def check(dist: Path, root: Path = _ROOT) -> dict:
    """Validate packaging metadata and every runtime file against the same source bytes."""
    project = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf8"))["project"]
    version = project["version"]
    stem = f"lamp_omnimind-{version}"
    sdist, wheel = dist / f"{stem}.tar.gz", dist / f"{stem}-py3-none-any.whl"
    if list(dist.glob("*.tar.gz")) != [sdist] or list(dist.glob("*.whl")) != [wheel]:
        raise ValueError(f"Expected one sdist and one wheel for {stem}")

    payload = _payload(root)
    license_digest = _digest((root / "LICENSE").read_bytes())
    prefix = stem + "/"
    sources = {prefix + name: digest for name, digest in payload.items()}
    for name in ("pyproject.toml", "README.md", "LICENSE", ".gitignore"):
        sources[prefix + name] = _digest((root / name).read_bytes())
    sources[prefix + "PKG-INFO"] = None
    with tarfile.open(sdist, mode="r:gz") as archive:
        _compare(
            _sources(archive),
            sources,
            archive="sdist",
            version=version,
            metadata=prefix + "PKG-INFO",
        )

    info = stem + ".dist-info/"
    installed = {name.removeprefix("src/"): digest for name, digest in payload.items()}
    installed[info + "licenses/LICENSE"] = license_digest
    for name in ("METADATA", "WHEEL", "entry_points.txt", "RECORD"):
        installed[info + name] = None
    with zipfile.ZipFile(wheel) as archive:
        _compare(
            ((entry.filename, archive.read(entry)) for entry in archive.infolist()),
            installed,
            archive="wheel",
            version=version,
            metadata=info + "METADATA",
        )
    return {
        "version": version,
        "runtime_files": len(payload),
        "sdist_sha256": _digest(sdist.read_bytes()),
        "wheel_sha256": _digest(wheel.read_bytes()),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=_ROOT / "dist")
    print(json.dumps(check(parser.parse_args().dist), indent=2))
