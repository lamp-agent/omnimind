"""Exercise wheel acceptance checks without installing a package into the test interpreter."""

from __future__ import annotations

import hashlib
import json
import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from typer.testing import CliRunner

from benchmarks import wheel_smoke as smoke
from omnimind import __version__, cli
from omnimind.core import KnowledgeBase


def test_requires_one_local_release(tmp_path):
    with pytest.raises(RuntimeError, match="exactly one"):
        smoke.run(tmp_path)
    (tmp_path / "other.whl").touch()
    with pytest.raises(RuntimeError, match="wheel name"):
        smoke.run(tmp_path)
    (tmp_path / "second.whl").touch()
    with pytest.raises(RuntimeError, match="exactly one"):
        smoke.run(tmp_path)


def test_launch_drops_inherited_configuration_and_removes_sample(tmp_path, monkeypatch):
    (tmp_path / f"lamp_omnimind-{__version__}-py3-none-any.whl").write_bytes(b"sample")
    for name in (
        "OMNIMIND_ACCESS_FILE",
        "OMNIMIND_ANSWER_URL",
        "OMNIMIND_TOKEN",
        "PYTHONPATH",
        "OMNIMIND_HOME",
        "OMNIMIND_ENCODER",
        "OMNIMIND_GEMMA_PATH",
    ):
        monkeypatch.setenv(name, "inherited-value")
    workspaces = []

    def inspect(command, *, input, cwd, env, **options):
        workspaces.append(cwd)
        assert "-I" in command and options["check"]
        assert "inherited-value" not in env.values()
        assert env["HOME"] == env["USERPROFILE"] == str(cwd)
        assert env["OMNIMIND_HOME"] == str(cwd / "library")
        assert env["OMNIMIND_ENCODER"] == "local" and env["HF_HUB_OFFLINE"] == "1"
        assert "index.html" in json.loads(input)["assets"]
        assert len(json.loads(input)["tour"]) == 5
        (cwd / "library").mkdir()

    monkeypatch.setattr(smoke, "subprocess", SimpleNamespace(run=inspect))
    result = smoke.run(tmp_path)
    assert len(workspaces) == 1 and not workspaces[0].exists()
    assert result["multimodal_tour_verified"]
    assert result["wheel_sha256"] == hashlib.sha256(b"sample").hexdigest()
    assert os.environ["OMNIMIND_HOME"] == "inherited-value"


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ("version", "version mismatch"),
        ("source", "editable checkout"),
        ("archive", "local wheel"),
        ("editable", "local wheel"),
        ("static", "static asset"),
        ("entry", "entry point"),
        ("script", "entry point"),
        ("gallery", "tour file"),
    ],
)
def test_rejects_incomplete_or_stale_distribution(tmp_path, monkeypatch, change, message):
    # Temporary files model a wheel layout. Nothing is added to sys.path.
    package_dir = tmp_path / "site" / "omnimind"
    (package_dir / "static").mkdir(parents=True)
    asset = package_dir / "static" / "index.html"
    asset.write_bytes(b"index")
    gallery = package_dir / "_tour" / "assets" / "tide.txt"
    gallery.parent.mkdir(parents=True)
    gallery.write_bytes(b"exhibit")
    package = SimpleNamespace(__file__=package_dir / "__init__.py", __version__="1.0.0")
    url = {
        "url": (tmp_path / "sample.whl").as_uri(),
        "archive_info": {"hashes": {"sha256": "a" * 64}},
    }
    points = []
    for name, target in smoke._ENTRY_POINTS.items():
        script = tmp_path / (name + (".exe" if os.name == "nt" else ""))
        script.touch()
        script.chmod(0o700)
        points.append(
            SimpleNamespace(name=name, group="console_scripts", value=target, load=lambda: print)
        )
    dist = SimpleNamespace(
        version="1.0.0",
        locate_file=package_dir.parent.joinpath,
        read_text=lambda _: json.dumps(url),
        entry_points=points,
    )
    expected = dict(
        version="1.0.0",
        sha256="a" * 64,
        assets={"index.html": hashlib.sha256(b"index").hexdigest()},
        tour={"tide.txt": hashlib.sha256(b"exhibit").hexdigest()},
    )
    paths = SimpleNamespace(
        get_path=lambda key: tmp_path if key == "scripts" else package_dir.parent
    )
    monkeypatch.setattr(smoke, "sysconfig", paths)
    monkeypatch.setattr(smoke, "resources", SimpleNamespace(files=lambda _: package_dir))
    smoke._check_install(package, dist, expected)
    if change == "version":
        package.__version__ = "0.9.0"
    elif change == "source":
        package.__file__ = smoke._ROOT / "src" / "omnimind" / "__init__.py"
    elif change == "archive":
        expected["sha256"] = "b" * 64
    elif change == "editable":
        url.clear()
        url["dir_info"] = {"editable": True}
    elif change == "static":
        asset.write_bytes(b"changed")
    elif change == "gallery":
        gallery.unlink()
    elif change == "entry":
        points.pop()
    elif change == "script":
        script.unlink()
    with pytest.raises(RuntimeError, match=message):
        smoke._check_install(package, dist, expected)


def test_real_ingest_and_citation_check_in_disposable_library(tmp_path, monkeypatch):
    library = tmp_path / "library"
    guide = tmp_path / "guide.txt"
    guide.write_text(smoke._TEXT, encoding="utf8")
    with patch.dict(os.environ, smoke._environment(tmp_path), clear=True):
        result = CliRunner().invoke(cli.app, ["ingest", str(guide), "-c", "manuals"])
        assert result.exit_code == 0, result.exception
        record = json.loads(result.stdout)
        smoke._check_evidence(library, record)
        answer = KnowledgeBase.answer

        def wrong_offset(*args, **kwargs):
            result = answer(*args, **kwargs)
            result["supports"][0]["start"] += 1
            return result

        monkeypatch.setattr(KnowledgeBase, "answer", wrong_offset)
        with pytest.raises(RuntimeError, match="original evidence"):
            smoke._check_evidence(library, record)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "variant",
    ["valid", "name", "version", "write", "duplicate", "few", "search", "reopen", "changed"],
)
async def test_installed_client_contract(variant):
    tools = [
        SimpleNamespace(name=f"kb_{i}", annotations=SimpleNamespace(readOnlyHint=True))
        for i in range(14)
    ]
    if variant == "write":
        tools[0].annotations.readOnlyHint = False
    if variant == "duplicate":
        tools[-1].name = tools[0].name
    if variant == "few":
        tools.pop()

    class Client:
        async def initialize(self):
            self.ready = True
            return SimpleNamespace(
                serverInfo=SimpleNamespace(
                    name="other" if variant == "name" else "omnimind",
                    version="0.1.0" if variant == "version" else "0.2.0",
                )
            )

        async def list_tools(self):
            assert self.ready
            return SimpleNamespace(tools=tools)

        async def call_tool(self, name, args):
            if name == "kb_search":
                assert args == {"collection": "manuals", "query": smoke._QUESTION}
                data = {"hits": [{"id": "wrong" if variant == "search" else "quote"}]}
            else:
                assert name == "kb_evidence" and args == {"evidence_id": "quote"}
                data = {
                    "id": "wrong" if variant == "reopen" else "quote",
                    "text": "other" if variant == "changed" else smoke._TEXT,
                }
            return SimpleNamespace(isError=False, structuredContent=data)

    if variant == "valid":
        await smoke._check_client(Client(), "quote", "0.2.0")
    else:
        with pytest.raises(RuntimeError):
            await smoke._check_client(Client(), "quote", "0.2.0")
