"""Exercise the offline ZIP builder with tiny, local wheel archives."""

import hashlib
import json
import os
import runpy
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from scripts.offline_windows.pack import pack


def _wheel(directory, name, version="1.2.3", tag="py3-none-any", *, metadata=None):
    path = directory / f"{name}-{version}-{tag}.whl"
    info = f"{name}-{version}.dist-info/"
    with zipfile.ZipFile(path, "w") as wheel:
        wheel.writestr(info + "METADATA", metadata or f"Name: {name}\nVersion: {version}\n")
        wheel.writestr(info + "WHEEL", f"Wheel-Version: 1.0\nTag: {tag}\n")
        wheel.writestr(info + "RECORD", b"")
    return path


@pytest.fixture
def wheels(tmp_path):
    (tmp_path / "LICENSE").write_bytes(b"sample license\n")
    launch = tmp_path / "scripts" / "offline_windows"
    launch.mkdir(parents=True)
    for name in ["run.py", "OmniMind.cmd", "README.txt"]:
        (launch / name).write_bytes(name.encode() + b"\r\n")
    directory = tmp_path / "wheels"
    directory.mkdir()
    _wheel(directory, "lamp_omnimind", metadata="Name: lamp-omnimind\nVersion: 1.2.3\n")
    return directory


def test_reproducible_layout_and_digests(tmp_path, wheels, monkeypatch):
    _wheel(wheels, "zlib_test", tag="cp312-cp312-win_amd64")
    _wheel(wheels, "abc", tag="cp311-abi3-win_amd64")
    _wheel(wheels, "dual", tag="py2.py3-none-any")
    _wheel(wheels, "native", tag="py3-none-win_amd64")
    sources = {file.name: file.read_bytes() for file in wheels.iterdir()}
    first = tmp_path / "result.zip"
    pack(wheels, first, root=tmp_path)
    for path in wheels.iterdir():
        os.utime(path, (1234567890, 1234567890))
    second = tmp_path / "next" / "result.zip"
    script = Path("scripts/offline_windows/pack.py")
    shutil.copyfile(Path(__file__).resolve().parents[1] / script, tmp_path / script)
    monkeypatch.setattr(
        sys, "argv", [str(script), "--wheels", str(wheels), "--output", str(second)]
    )
    runpy.run_path(str(tmp_path / script), run_name="__main__")
    assert first.read_bytes() == second.read_bytes()
    assert {file.name: file.read_bytes() for file in wheels.iterdir()} == sources

    prefix = "OmniMind-1.2.3-Windows/"
    with zipfile.ZipFile(first) as archive:
        assets = ["LICENSE", "run.py", "OmniMind.cmd", "README.txt"]
        names = [*assets, *("wheels/" + name for name in sorted(sources)), "manifest.json"]
        assert archive.namelist() == [prefix + name for name in names]
        assert archive.read(prefix + "LICENSE") == b"sample license\n"
        for name in assets[1:]:
            assert archive.read(prefix + name) == name.encode() + b"\r\n"
        for name, data in sources.items():
            assert archive.read(prefix + "wheels/" + name) == data
        assert json.loads(archive.read(prefix + "manifest.json")) == {
            "version": "1.2.3",
            "python": "3.12",
            "wheels": [
                {"filename": name, "sha256": hashlib.sha256(sources[name]).hexdigest()}
                for name in sorted(sources)
            ],
        }


@pytest.mark.parametrize("bad", ["note.txt", "broken.whl", "bad name-1-py3-none-any.whl"])
def test_rejects_unexpected_files(tmp_path, wheels, bad):
    (wheels / bad).write_bytes(b"unexpected")
    output = tmp_path / "result.zip"
    with pytest.raises(ValueError):
        pack(wheels, output, root=tmp_path)
    assert not output.exists()


@pytest.mark.parametrize("tag", ["cp311-cp311-win_amd64", "cp312-abi3-win_arm64", "py3-none-win32"])
def test_wrong_target(tmp_path, wheels, tag):
    _wheel(wheels, "other", tag=tag)
    with pytest.raises(ValueError, match="Incompatible"):
        pack(wheels, tmp_path / "out.zip", root=tmp_path)


def test_checks_identity_and_duplicates(tmp_path, wheels):
    output = tmp_path / "out.zip"
    (tmp_path / "empty").mkdir()
    with pytest.raises(ValueError, match="Missing lamp_omnimind"):
        pack(tmp_path / "empty", output, root=tmp_path)
    extra = _wheel(wheels, "other", metadata="Name: renamed\nVersion: 1.2.3\n")
    with pytest.raises(ValueError, match="metadata"):
        pack(wheels, output, root=tmp_path)
    extra.unlink()
    _wheel(wheels, "Lamp_OmniMind", "1.2.4")
    with pytest.raises(ValueError, match="Multiple wheels"):
        pack(wheels, output, root=tmp_path)
    assert not output.exists()


def test_disallows_fake_wheels(tmp_path, wheels):
    fake = wheels / "sample-1.0-py3-none-any.whl"
    fake.write_bytes(b"not a zip")
    output = tmp_path / "out.zip"
    with pytest.raises(zipfile.BadZipFile):
        pack(wheels, output, root=tmp_path)
    with zipfile.ZipFile(fake, "w") as archive:
        archive.writestr("sample.py", b"")
    with pytest.raises(ValueError, match="METADATA"):
        pack(wheels, output, root=tmp_path)
    with zipfile.ZipFile(fake, "w") as archive:
        archive.writestr("sample-1.0.dist-info/METADATA", b"Name: sample\nVersion: 1.0\n")
    with pytest.raises(ValueError, match="Incomplete"):
        pack(wheels, output, root=tmp_path)
    assert not output.exists()


def test_rejects_a_release_the_launcher_cannot_open(tmp_path):
    directory = tmp_path / "wheels"
    directory.mkdir()
    _wheel(directory, "lamp_omnimind", version="1.0.0rc1")
    with pytest.raises(ValueError, match="release wheel"):
        pack(directory, tmp_path / "out.zip", root=tmp_path)


def test_never_overwrites_or_leaves_a_partial_bundle(tmp_path, wheels):
    output = tmp_path / "out.zip"
    output.write_bytes(b"keep")
    with pytest.raises(FileExistsError):
        pack(wheels, output, root=tmp_path)
    assert output.read_bytes() == b"keep"
    with pytest.raises(ValueError, match="outside"):
        pack(wheels, wheels / "bundle.zip", root=tmp_path)
    (tmp_path / "LICENSE").unlink()
    new = tmp_path / "fresh.zip"
    with pytest.raises(FileNotFoundError):
        pack(wheels, new, root=tmp_path)
    assert not new.exists()
