"""Bundle a prepared Windows wheel directory without resolving or installing packages."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from email.parser import BytesHeaderParser
from pathlib import Path

from packaging.tags import compatible_tags, cpython_tags
from packaging.utils import canonicalize_name, parse_wheel_filename
from packaging.version import Version

_ROOT = Path(__file__).resolve().parents[2]
_TAGS = set(cpython_tags((3, 12), ["cp312"], ["win_amd64"])) | set(
    compatible_tags((3, 12), "cp312", ["win_amd64"])
)


def _identify(path: Path):
    filename = path.name
    if (
        path.is_symlink()
        or not path.is_file()
        or ".." in filename
        or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._!+-]*\.whl", filename)
    ):
        raise ValueError(f"Expected a regular wheel file: {filename}")
    name, version, _, tags = parse_wheel_filename(filename)
    if tags.isdisjoint(_TAGS):
        raise ValueError(f"Incompatible with CPython 3.12 on Windows AMD64: {filename}")

    with zipfile.ZipFile(path) as wheel:
        metadata = [
            item
            for item in wheel.infolist()
            if re.fullmatch(r"[^/]+\.dist-info/METADATA", item.filename)
        ]
        if len(metadata) != 1:
            raise ValueError(f"Expected one wheel METADATA file: {filename}")
        directory = metadata[0].filename.removesuffix("METADATA")
        if not {directory + "WHEEL", directory + "RECORD"}.issubset(wheel.namelist()):
            raise ValueError(f"Incomplete wheel metadata: {filename}")
        headers = BytesHeaderParser().parsebytes(wheel.read(metadata[0]))
        if (
            len(headers.get_all("Name", [])) != 1
            or len(headers.get_all("Version", [])) != 1
            or canonicalize_name(headers["Name"]) != name
            or Version(headers["Version"]) != version
        ):
            raise ValueError(f"Wheel metadata differs from its filename: {filename}")
    return name, str(version)


def _member(name: str) -> zipfile.ZipInfo:
    # Fixed date, platform and permissions. Wheels are already compressed archives.
    item = zipfile.ZipInfo(name, (1980, 1, 1, 0, 0, 0))
    item.create_system = 3
    item.external_attr = 0o100644 << 16
    return item


def pack(wheels: Path, output: Path, *, root: Path = _ROOT) -> dict:
    """Create one new ZIP from the launcher, license and validated local wheels."""
    if output.suffix.lower() != ".zip" or output.resolve().is_relative_to(wheels.resolve()):
        raise ValueError("Choose a .zip output outside the wheel directory")
    paths = sorted(wheels.iterdir(), key=lambda path: path.name)
    versions = {}
    for path in paths:
        name, version = _identify(path)
        if name in versions:
            raise ValueError(f"Multiple wheels for {name}")
        versions[name] = version
    version = versions.get("lamp-omnimind")
    if not version:
        raise ValueError("Missing lamp_omnimind wheel")
    # Match the release format expected by the standalone launcher.
    expected = f"lamp_omnimind-{version}-py3-none-any.whl"
    if not re.fullmatch(r"\d+\.\d+\.\d+", version) or expected not in {p.name for p in paths}:
        raise ValueError("Expected an OmniMind release wheel for Python 3")

    launcher = root / "scripts" / "offline_windows"
    assets = [
        root / "LICENSE",
        launcher / "run.py",
        launcher / "OmniMind.cmd",
        launcher / "README.txt",
    ]
    prefix = f"OmniMind-{version}-Windows/"
    manifest = {"version": version, "python": "3.12", "wheels": []}
    output.parent.mkdir(parents=True, exist_ok=True)
    stream = output.open("xb")
    try:
        with stream, zipfile.ZipFile(stream, "w") as archive:
            for asset in assets:
                archive.writestr(_member(prefix + asset.name), asset.read_bytes())
            for path in paths:
                digest = hashlib.sha256()
                item = _member(prefix + "wheels/" + path.name)
                item.file_size = path.stat().st_size
                with path.open("rb") as src, archive.open(item, "w") as dst:
                    while chunk := src.read(1 << 20):
                        digest.update(chunk)
                        dst.write(chunk)
                manifest["wheels"].append({"filename": path.name, "sha256": digest.hexdigest()})
            archive.writestr(
                _member(prefix + "manifest.json"), json.dumps(manifest, indent=2) + "\n"
            )
    except BaseException:
        output.unlink(missing_ok=True)
        raise
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheels", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    try:
        manifest = pack(args.wheels, args.output)
    except (OSError, ValueError, zipfile.BadZipFile) as exc:
        parser.error(str(exc))
    print(
        f"Created {args.output} for OmniMind {manifest['version']} ({len(manifest['wheels'])} wheels)"
    )


if __name__ == "__main__":
    main()
