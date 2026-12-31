"""Distribution checks run without building or installing packages in the test process."""

import io
import tarfile
import zipfile

import pytest

from benchmarks.check_dist import check

_STEM = "lamp_omnimind-1.2.3"
_INFO = _STEM + ".dist-info/"
_METADATA = b"Name: lamp-omnimind\nVersion: 1.2.3\n"
_CODE = "omnimind/__init__.py"
_DATA = "omnimind/_tour/assets/chime.wav"


@pytest.fixture
def packages(tmp_path):
    dist = tmp_path / "dist"
    dist.mkdir()
    project = {
        "pyproject.toml": b'[project]\nversion = "1.2.3"\n',
        "LICENSE": b"license",
        "README.md": b"text",
        ".gitignore": b"",
        "src/" + _CODE: b'"""Example."""',
        "src/" + _DATA: b"\x00\xff",
    }
    for name, data in project.items():
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(data)
    runtime = {_CODE: project["src/" + _CODE], _DATA: project["src/" + _DATA]}
    runtime.update({_INFO + key: b"" for key in ("RECORD", "entry_points.txt", "WHEEL")})
    runtime[_INFO + "licenses/LICENSE"] = project["LICENSE"]

    def build(*, source=None, wheel=None, link=False):
        with tarfile.open(dist / (_STEM + ".tar.gz"), "w:gz") as package:
            entries = {**project, "PKG-INFO": _METADATA, **(source or {})}
            for name, data in entries.items():
                member = tarfile.TarInfo(f"{_STEM}/{name}")
                if link and name == "README.md":
                    member.type = tarfile.SYMTYPE
                    member.linkname = "LICENSE"
                if data is not None:
                    member.size = len(data)
                    package.addfile(member, io.BytesIO(data))
        with zipfile.ZipFile(dist / (_STEM + "-py3-none-any.whl"), "w") as package:
            entries = {**runtime, _INFO + "METADATA": _METADATA, **(wheel or {})}
            for name, data in entries.items():
                if data is not None:
                    package.writestr(name, data)
        return dist

    return build


def test_same_runtime_and_source(tmp_path, packages):
    dist = packages()
    result = check(dist, tmp_path)
    assert result["version"] == "1.2.3" and result["runtime_files"] == 2
    assert len(result["sdist_sha256"]) == len(result["wheel_sha256"]) == 64
    (dist / "previous.whl").touch()
    with pytest.raises(ValueError, match="Expected one"):
        check(dist, tmp_path)


@pytest.mark.parametrize(
    ("change", "error"),
    [
        ({"wheel": {_DATA: b"\x00"}}, "Changed wheel"),
        ({"source": {"src/" + _CODE: None}}, "Incomplete sdist"),
        ({"source": {"notes.txt": b"local"}}, "Unexpected sdist"),
        ({"wheel": {"omnimind/local.csv": b"local"}}, "Unexpected wheel"),
        ({"wheel": {_INFO + "METADATA": b"Name: lamp-omnimind\nVersion: 1.2.2\n"}}, "Wrong wheel"),
        ({"link": True}, "regular files"),
    ],
)
def test_refuses_unexpected_payloads(tmp_path, packages, change, error):
    with pytest.raises(ValueError, match=error):
        check(packages(**change), tmp_path)


def test_duplicate_member_is_an_error_even_with_the_same_bytes(tmp_path, packages):
    dist = packages()
    with zipfile.ZipFile(next(dist.glob("*.whl")), "a") as package:
        with pytest.warns(UserWarning, match="Duplicate"):
            package.writestr(_DATA, b"\x00\xff")
    with pytest.raises(ValueError, match="Duplicate wheel"):
        check(dist, tmp_path)
