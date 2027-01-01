"""Start the Windows offline edition with the Python installation on this machine."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import socket
import subprocess
import sys
import sysconfig
import threading
import time
from pathlib import Path
from urllib.request import ProxyHandler, build_opener

ROOT = Path(__file__).resolve().parent
MANIFEST = "manifest.json"


def _hash(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _read_bundle(root):
    data = json.loads((root / MANIFEST).read_bytes())
    if data["python"] != "3.12" or not re.fullmatch(r"\d+\.\d+\.\d+", data["version"]):
        raise ValueError("Expected a release for Python 3.12")
    paths = []
    for item in data["wheels"]:
        name = item["filename"]
        if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_+.!-]*\.whl", name):
            raise ValueError("Invalid package filename")
        path = root / "wheels" / name
        if _hash(path) != item["sha256"]:
            raise ValueError(f"Package checksum mismatch: {name}")
        paths.append(str(path.relative_to(root)))
    expected = f"lamp_omnimind-{data['version']}-py3-none-any.whl"
    if [Path(p).name for p in paths if Path(p).name.startswith("lamp_omnimind-")] != [expected]:
        raise ValueError("Incorrect OmniMind package")
    return data["version"], paths


def _environment():
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.upper().startswith(("OMNIMIND_", "PYTHON", "PIP_", "VIRTUAL_ENV"))
    }
    env.update(
        PIP_CONFIG_FILE=os.devnull,
        PIP_NO_INDEX="1",
        PIP_DISABLE_PIP_VERSION_CHECK="1",
        OPENBLAS_NUM_THREADS="1",
        OMP_NUM_THREADS="1",
        OMNIMIND_ENCODER="local",
        OMNIMIND_TENANT="local",
        OMNIMIND_OCR="0",
    )
    return env


def _prepare(root, env):
    version, paths = _read_bundle(root)
    runtime = root / "runtime"
    python = runtime / "Scripts" / "python.exe"
    marker = runtime / "omnimind-installed.txt"
    fingerprint = _hash(root / MANIFEST)

    def run(exe, *args):
        subprocess.run(
            [exe, "-I", "-B", "-X", "utf8", "-m", *args],
            env=env,
            cwd=root,
            check=True,
            stdout=sys.stderr,
        )

    if runtime.exists():
        if not marker.is_file() or marker.read_text("ascii") != fingerprint or not python.is_file():
            raise ValueError("请将原压缩包解压到新的空文件夹再启动。Extract into a fresh folder.")
    else:
        print(
            "正在本机安装，首次启动需要一点时间。Installing offline…", file=sys.stderr, flush=True
        )
        runtime.mkdir()
        run(sys.executable, "venv", runtime)
        run(
            python,
            "pip",
            "--isolated",
            "install",
            "--no-index",
            "--no-deps",
            "--no-cache-dir",
            "--only-binary=:all:",
            "--disable-pip-version-check",
            "--quiet",
            *paths,
        )
        run(python, "pip", "--isolated", "check")
        marker.write_text(fingerprint, encoding="ascii")
    actual = subprocess.check_output(
        [python, "-I", "-B", "-m", "omnimind", "--version"], env=env, cwd=root, text=True
    )
    if actual.strip() != f"OmniMind {version}":
        raise ValueError("Installed program does not match the bundle")
    return [python, "-I", "-B", "-X", "utf8", "-m", "omnimind"]


def _personal(env, *, create=False):
    parent = Path(env.get("LOCALAPPDATA", ""))
    if not parent.is_absolute() or not parent.is_dir():
        raise ValueError("Missing local application data directory")
    home = parent / "OmniMind" / "Offline" / "Library"
    env["OMNIMIND_HOME"] = str(home)
    print("个人资料库 / Personal library", home, flush=True)
    if create:
        if home.exists():
            raise ValueError(
                "资料库目录已存在，请选择 2 打开。Use option 2 for an existing library."
            )
        return ["serve"]
    if not home.is_dir():
        raise ValueError("个人库目录不存在。首次使用请选择 4，已有资料请先恢复。See README.txt.")
    return ["serve", "--require-existing"]


def _open(url, process):
    opener = build_opener(ProxyHandler({}))
    for _ in range(180):
        if process.poll() is not None:
            return
        try:
            with opener.open(url + "healthz", timeout=1) as response:
                if response.status == 204 and process.poll() is None:
                    break
        except OSError:
            pass
        time.sleep(0.5)
    else:
        return
    try:
        os.startfile(url)
    except OSError:
        print("请手动打开 / Open in your browser", url, flush=True)


def _menu():
    print(
        "OmniMind\n1  体验展览 / Temporary demo\n2  打开个人库 / Open personal library"
        "\n3  安装并自检 / Check installation\n4  首次建库 / Create personal library\n0  退出 / Exit"
    )
    return {"1": "tour", "2": "personal", "3": "check", "4": "create"}.get(input("> ").strip())


def _select(mode, env):
    interactive = mode is None
    command = None
    while selected := (_menu() if interactive else mode):
        if command is None:
            command = _prepare(ROOT, env)
        if selected != "check":
            return selected, command
        result = subprocess.call([*command, "tour", "--check"], env=env, cwd=ROOT)
        if result or not interactive:
            return None, result
        print("五类示例自检通过。请选择下一步。 / All five formats passed. Choose an option.")
    return None, 0


def _check_port(mode, port, *, no_browser=False):
    try:
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", port))
    except OSError as exc:
        other = 8878 if port == 8877 else 8877
        retry = rf".\OmniMind.cmd --{mode} --port {other}"
        if no_browser:
            retry += " --no-browser"
        raise ValueError(
            f"无法监听 127.0.0.1:{port}。请在解压目录中用 PowerShell 换个可用端口。\n"
            f"Cannot listen on 127.0.0.1:{port}. Try a free port from the extracted folder.\n"
            f"{exc}\n{retry}"
        ) from exc


def main():
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    for key in ("tour", "personal", "check", "create"):
        group.add_argument("--" + key, dest="mode", action="store_const", const=key)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    if args.port is not None and not 1 <= args.port <= 65535:
        parser.error("Use a port between 1 and 65535")
    if (
        sys.platform != "win32"
        or sys.version_info[:2] != (3, 12)
        or sysconfig.get_platform() != "win-amd64"
    ):
        raise ValueError("请使用 Windows x64 版 Python 3.12 / Use Python 3.12 for Windows x64")
    env = _environment()
    mode, command = _select(args.mode, env)
    if mode is None:
        return command
    port = args.port or (8766 if mode == "tour" else 8765)
    _check_port(mode, port, no_browser=args.no_browser)
    url = f"http://127.0.0.1:{port}/"
    command.extend(["tour"] if mode == "tour" else _personal(env, create=mode == "create"))
    command.extend(["--port", str(port)])
    print(url, "  Ctrl+C 退出 / Stop", flush=True)
    with subprocess.Popen(command, env=env, cwd=ROOT) as process:
        if not args.no_browser:
            threading.Thread(target=_open, args=(url, process), daemon=True).start()
        try:
            return process.wait()
        except KeyboardInterrupt:
            # Console Ctrl+C is delivered to the foreground service as well.
            process.wait()
            return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        print("启动失败 / Startup failed", exc, file=sys.stderr)
        raise SystemExit(1) from None
