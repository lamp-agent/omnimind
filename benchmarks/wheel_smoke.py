"""Check a freshly installed local wheel from a separate, offline working directory."""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import sysconfig
import tempfile
import tomllib
from contextlib import closing
from importlib import metadata, resources
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[1]
_ENTRY_POINTS = {"omnimind": "omnimind.cli:main", "omnimind-mcp": "omnimind.mcp_server:main"}
_TEXT = "项目记录。雪松计划的截止日期是周四。"
_QUESTION = "请问雪松计划的截止日期是什么？"


def _require(condition, message):
    if not condition:
        raise RuntimeError(message)


def _expected(dist):
    wheels = list(dist.glob("*.whl"))
    _require(len(wheels) == 1, "Expected exactly one wheel in the build directory")
    version = tomllib.loads((_ROOT / "pyproject.toml").read_text(encoding="utf8"))["project"][
        "version"
    ]
    wheel = wheels[0]
    _require(wheel.name.startswith(f"lamp_omnimind-{version}-"), "Unexpected wheel name or version")
    with wheel.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    static = _ROOT / "src" / "omnimind" / "static"
    assets = {
        p.relative_to(static).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in static.rglob("*")
        if p.is_file()
    }
    _require({"index.html", "app.js", "app.css", "logo.svg"} <= assets.keys(), "Missing UI assets")
    exhibits = static.parent / "_tour" / "assets"
    tour = {
        name: hashlib.sha256((exhibits / name).read_bytes()).hexdigest()
        for name in ("tide.txt", "guide.pdf", "poster.png", "chime.wav", "tide.webm")
    }
    return {"version": version, "sha256": digest, "assets": assets, "tour": tour}


def _environment(work):
    keep = {
        "PATH",
        "SYSTEMROOT",
        "SYSTEMDRIVE",
        "WINDIR",
        "COMSPEC",
        "LANG",
        "LC_ALL",
        "LD_LIBRARY_PATH",
    }
    env = {k: v for k, v in os.environ.items() if k.upper() in keep}
    env.update({key: str(work) for key in ("HOME", "USERPROFILE", "TMPDIR", "TMP", "TEMP")})
    env.update(
        PYTHONUTF8="1",
        PYTHONNOUSERSITE="1",
        PYTHONSAFEPATH="1",
        PYTHONDONTWRITEBYTECODE="1",
        OMNIMIND_HOME=str(work / "library"),
        OMNIMIND_TENANT="sample",
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_OCR="0",
        OMNIMIND_ANSWER_READER="default",
        OMNIMIND_ANN="exact",
        HF_HUB_OFFLINE="1",
        TRANSFORMERS_OFFLINE="1",
        CUDA_VISIBLE_DEVICES="",
        OMP_NUM_THREADS="1",
        OPENBLAS_NUM_THREADS="1",
        MKL_NUM_THREADS="1",
    )
    return env


def _launcher(name):
    scripts = Path(sysconfig.get_path("scripts"))
    return scripts / (name + (".exe" if os.name == "nt" else ""))


def _check_install(package, dist, expected):
    _require(package.__version__ == dist.version == expected["version"], "Wheel version mismatch")
    origin = Path(package.__file__).resolve()
    locations = {Path(sysconfig.get_path(k)).resolve() for k in ("purelib", "platlib")}
    _require(
        origin.parent.parent in locations
        and not origin.is_relative_to(_ROOT / "src")
        and origin == Path(dist.locate_file("omnimind/__init__.py")).resolve(),
        "Expected OmniMind from the installed distribution, not an editable checkout",
    )
    # pip records the archive digest for a direct wheel install. Equal versions
    # alone would also pass with an old wheel in the same environment.
    direct = json.loads(dist.read_text("direct_url.json") or "{}")
    archive = direct.get("archive_info", {})
    digest = archive.get("hashes", {}).get("sha256") or archive.get("hash", "").removeprefix(
        "sha256="
    )
    _require(
        direct.get("url", "").startswith("file:") and digest == expected["sha256"],
        "Installed distribution does not match the local wheel",
    )
    root = resources.files(package).joinpath("static")
    for name, checksum in expected["assets"].items():
        resource = root.joinpath(*name.split("/"))
        _require(
            resource.is_file() and hashlib.sha256(resource.read_bytes()).hexdigest() == checksum,
            f"Missing or changed static asset: {name}",
        )
    exhibits = resources.files(package).joinpath("_tour", "assets")
    for name, checksum in expected["tour"].items():
        resource = exhibits.joinpath(name)
        _require(
            resource.is_file() and hashlib.sha256(resource.read_bytes()).hexdigest() == checksum,
            f"Missing or changed tour file: {name}",
        )
    points = {e.name: e for e in dist.entry_points if e.group == "console_scripts"}
    for name, target in _ENTRY_POINTS.items():
        command = _launcher(name)
        _require(
            name in points
            and points[name].value == target
            and callable(points[name].load())
            and command.is_file()
            and os.access(command, os.X_OK),
            f"Missing console entry point: {name}",
        )


def _check_evidence(library, document):
    from omnimind.core import KnowledgeBase
    from omnimind.types import Principal

    who = Principal("sample", frozenset({"manuals"}))
    with closing(KnowledgeBase(library)) as kb:
        [hit] = kb.search(who, _QUESTION, collection="manuals", limit=1)
        result = kb.answer(who, _QUESTION, collection="manuals", limit=1)
        _require(result["grounded"] and "周四" in result["answer"], "Expected a grounded answer")
        [cited] = result["citations"]
        [support] = result["supports"]
        original = kb.evidence(who, cited["id"])
        _require(
            hit["id"] == original["id"] == cited["id"]
            and hit["document_id"]
            == cited["document_id"]
            == original["document_id"]
            == document["id"]
            and original["text"] == cited["text"] == _TEXT
            and kb.content(who, document["id"]).read_text(encoding="utf8") == _TEXT
            and support["citation"] == 1
            and 0 <= support["start"] < support["end"] <= len(_TEXT)
            and _TEXT[support["start"] : support["end"]] == support["quote"]
            and support["quote"] in result["answer"]
            and "周四" in support["quote"],
            "The citation did not resolve to the original evidence",
        )
        return original["id"]


async def _check_client(client, citation, version):
    info = await client.initialize()
    _require(
        info.serverInfo.name == "omnimind" and info.serverInfo.version == version,
        "MCP reported a different package or version",
    )
    tools = (await client.list_tools()).tools
    _require(
        len({t.name for t in tools}) == len(tools) == 14
        and all(t.annotations and t.annotations.readOnlyHint is True for t in tools),
        "Expected fourteen read-only tools",
    )
    found = await client.call_tool("kb_search", {"query": _QUESTION, "collection": "manuals"})
    _require(not found.isError, "MCP search failed")
    [hit] = found.structuredContent["hits"]
    _require(hit["id"] == citation, "MCP returned a different citation")
    source = await client.call_tool("kb_evidence", {"evidence_id": hit["id"]})
    _require(
        not source.isError
        and source.structuredContent["id"] == citation
        and source.structuredContent["text"] == _TEXT,
        "MCP could not reopen the original evidence",
    )


async def _check_mcp(citation, version):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    env = dict(os.environ, OMNIMIND_MCP_TENANT="sample", OMNIMIND_MCP_COLLECTIONS="manuals")
    server = StdioServerParameters(command=str(_launcher("omnimind-mcp")), env=env, cwd=Path.cwd())
    async with (
        asyncio.timeout(60),
        stdio_client(server) as (read, write),
        ClientSession(read, write) as client,
    ):
        await _check_client(client, citation, version)


def _probe():
    import omnimind

    work = Path.cwd()
    library = work / "library"
    _require(
        sys.flags.isolated
        and not work.is_relative_to(_ROOT)
        and Path(os.environ.get("OMNIMIND_HOME", "")) == library
        and not library.exists(),
        "Expected a fresh isolated working directory",
    )
    expected = json.load(sys.stdin)
    _check_install(omnimind, metadata.distribution("lamp-omnimind"), expected)
    banner = subprocess.run(
        [str(_launcher("omnimind")), "--version"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        encoding="utf8",
        check=True,
        timeout=30,
    )
    _require(
        banner.stdout.strip() == f"OmniMind {expected['version']}" and not library.exists(),
        "Wrong CLI version or unexpected library initialization",
    )
    (work / "guide.txt").write_text(_TEXT, encoding="utf8")
    tour = subprocess.run(
        [str(_launcher("omnimind")), "tour", "--check"],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        encoding="utf8",
        check=True,
        timeout=120,
    )
    result = json.loads(tour.stdout)
    _require(
        result.get("ok") is True
        and result.get("modalities") == ["text", "pdf", "image", "audio", "video"]
        and result.get("languages") == ["zh", "en"]
        and result.get("attachments") == 3
        and result.get("page") == 2
        and result.get("subtitle_seconds") == [4.25, 7.75]
        and not library.exists()
        and not list(work.glob("omnimind-tour-*")),
        "The isolated gallery failed verification",
    )
    # Reopen the CLI's persistent library for search and citation checks.
    ingest = subprocess.run(
        [
            str(_launcher("omnimind")),
            "ingest",
            "guide.txt",
            "-c",
            "manuals",
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        encoding="utf8",
        check=True,
        timeout=60,
    )
    citation = _check_evidence(library, json.loads(ingest.stdout))
    asyncio.run(_check_mcp(citation, expected["version"]))


def run(dist: Path) -> dict:
    expected = _expected(dist)
    with tempfile.TemporaryDirectory(prefix="omnimind-wheel-") as tmp:
        work = Path(tmp).resolve()
        launch = "import runpy, sys; runpy.run_path(sys.argv[1])['_probe']()"
        subprocess.run(
            [sys.executable, "-I", "-B", "-X", "utf8", "-c", launch, str(Path(__file__).resolve())],
            input=json.dumps(expected),
            encoding="utf8",
            check=True,
            cwd=work,
            env=_environment(work),
            timeout=300,
        )
    return {
        "ok": True,
        "version": expected["version"],
        "wheel_sha256": expected["sha256"],
        "entry_points": sorted(_ENTRY_POINTS),
        "static_files": len(expected["assets"]),
        "multimodal_tour_verified": True,
        "citation_verified": True,
        "mcp_citation_verified": True,
        "mcp_read_only_tools": 14,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=_ROOT / "dist")
    args = parser.parse_args()
    print(json.dumps(run(args.dist), indent=2))


if __name__ == "__main__":
    main()
