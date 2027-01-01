"""Assemble the Windows kit from the checkout and checksum-pinned Python wheels."""

from __future__ import annotations

import argparse
import hashlib
import os
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]


def build(output: Path, wheelhouse: Path | None = None) -> str:
    """Keep build tools separate from both the source tree and the shipped runtime."""
    if output.exists() or output.suffix.lower() != ".zip":
        raise ValueError("Choose a new .zip output")
    output = output.resolve()
    sources = []
    if wheelhouse is not None:
        if not wheelhouse.is_dir():
            raise ValueError("Supply a local directory of build and runtime wheels")
        sources = ["--no-index", "--find-links", str(wheelhouse.resolve())]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("PIP_", "PYTHON", "VIRTUAL_ENV", "OMNIMIND_"))
        and k.upper() != "SOURCE_DATE_EPOCH"
    }
    env["PIP_CONFIG_FILE"] = os.devnull

    def run(python, *args):
        subprocess.run([python, "-I", "-B", "-X", "utf8", *args], cwd=ROOT, check=True, env=env)

    with tempfile.TemporaryDirectory(prefix="omnimind-build-") as tmp:
        folder = Path(tmp)
        tools = folder / "tools"
        wheels = folder / "wheels"
        wheels.mkdir()
        run(sys.executable, "-m", "venv", tools)
        python = tools / "Scripts" / "python.exe"
        pip = ["-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input"]
        locked = ["--only-binary=:all:", "--require-hashes", *sources]
        run(python, *pip, "install", *locked, "-r", HERE / "requirements-build.txt")
        run(
            python,
            *pip,
            "download",
            *locked,
            "-r",
            HERE / "requirements-runtime.txt",
            "--dest",
            wheels,
        )
        run(python, "-m", "hatchling", "build", "-t", "wheel", "-d", wheels)
        (package,) = wheels.glob("lamp_omnimind-*.whl")
        # Check the checkout against the pinned runtime without consulting the index.
        run(
            python,
            *pip,
            "install",
            "--dry-run",
            "--ignore-installed",
            "--only-binary=:all:",
            "--no-index",
            "--find-links",
            wheels,
            package,
        )
        run(python, HERE / "pack.py", "--wheels", wheels, "--output", output)
    with output.open("rb") as archive:
        return hashlib.file_digest(archive, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="New ZIP file")
    parser.add_argument("--wheelhouse", type=Path, help="Use only these local wheels, offline")
    args = parser.parse_args()
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 12)
        or sysconfig.get_platform() != "win-amd64"
    ):
        parser.error("Use Windows x64 with 64-bit CPython 3.12")
    try:
        digest = build(args.output, args.wheelhouse)
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
    print(f"{digest}  {args.output.name}")


if __name__ == "__main__":
    main()
