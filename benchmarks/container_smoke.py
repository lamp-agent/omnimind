"""Run a disposable, network-isolated Docker deployment and recovery drill."""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

from reportlab.pdfbase import cidfonts, pdfmetrics

from . import pdf_tables

# Run the client on the same private loopback as the server. Pass tokens on stdin only.
_CLIENT = """
import base64, json, os, sys
import httpx

opts = json.load(sys.stdin)
def auth(name):
    return {"Authorization": "Bearer " + opts[name]}

assert os.getuid() == 10001
with httpx.Client(base_url="http://127.0.0.1:8765", trust_env=False, timeout=60) as api:
    health = api.get("/healthz")
    assert health.status_code == 204 and not health.content
    assert api.get("/api/status").status_code == 401
    info = api.get("/api/status", headers=auth("reader")).raise_for_status().json()
    assert not info["write"]
    if opts.get("pdf"):
        assert info["documents"] == 0
        for role, status in (("reader", 403), ("owner", 200)):
            result = api.post(
                "/api/documents", headers=auth(role),
                data={"collection": "manuals", "tags": "Model-X,v2"},
                files={"file": ("table.pdf", base64.b64decode(opts["pdf"]), "application/pdf")},
            )
            assert result.status_code == status, (role, result.status_code)
    else:
        assert info["documents"] == 1
    body = {"question": "Model-X v2 E17 怎么处理？", "collection": "manuals"}
    result = api.post("/api/ticket", json=body, headers=auth("reader")).raise_for_status().json()
    assert result["status"] == "consistent" and result["answer"] == "复位", result["status"]
    [cite] = result["citations"]
    assert cite["page"] == 1 and cite["table"]["header"]["quote"] == "处理办法"
    address = "/api/evidence/" + cite["evidence_id"]
    evidence = api.get(address, headers=auth("reader")).raise_for_status().json()
    assert evidence["text"][cite["quote_start"]:cite["quote_end"]] == "复位"
    assert api.get(address, headers=auth("other")).status_code in (403, 404)
    print(json.dumps({"id": cite["evidence_id"], "version": info["version"]}))
"""


def _docker(*args, data=None):
    return (
        subprocess.run(
            ["docker", *args], input=data, stdout=subprocess.PIPE, timeout=150, check=True
        )
        .stdout.decode()
        .strip()
    )


def _wait(cid):
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        state = json.loads(_docker("inspect", "--format", "{{json .State}}", cid))
        if not state["Running"]:
            raise RuntimeError("Container stopped before it was ready")
        if state["Health"]["Status"] == "healthy":
            return
        time.sleep(1)
    raise TimeoutError("Docker did not mark the container healthy")


@contextmanager
def _service(image, volume, grants, home, *, require_existing=False):
    command = (
        ("omnimind", "serve", "--host", "0.0.0.0", "--require-existing") if require_existing else ()
    )
    cid = _docker(
        "create",
        "--pull=never",
        "--network",
        "none",
        "--mount",
        f"type=volume,source={volume},target=/data",
        "-e",
        "OMNIMIND_ACCESS_FILE=/tmp/grants.json",
        "-e",
        f"OMNIMIND_HOME=/data/{home}",
        image,
        *command,
    )
    try:
        _docker("cp", str(grants), f"{cid}:/tmp/grants.json")
        _docker("start", cid)
        _wait(cid)
        yield cid
    finally:
        _docker("stop", "-t", "20", cid)
        _docker("rm", cid)


def _check(cid, tokens, pdf=None):
    payload = dict(tokens)
    if pdf:
        payload["pdf"] = base64.b64encode(pdf.read_bytes()).decode()
    return json.loads(
        _docker("exec", "-i", cid, "python", "-I", "-c", _CLIENT, data=json.dumps(payload).encode())
    )


def evaluate(image):
    with tempfile.TemporaryDirectory() as td:
        folder = Path(td)
        grants = folder / "grants.json"
        tokens = {role: secrets.token_urlsafe(32) for role in ("owner", "reader", "other")}
        rows = [
            dict(
                sha256=hashlib.sha256(token.encode()).hexdigest(),
                tenant="second" if role == "other" else "first",
                subject=role,
                write=role == "owner",
                collections=["manuals"],
            )
            for role, token in tokens.items()
        ]
        grants.write_text(json.dumps(dict(tokens=rows)), encoding="utf8")
        grants.chmod(0o644)
        pdfmetrics.registerFont(cidfonts.UnicodeCIDFont("STSong-Light"))
        pdf = folder / "table.pdf"
        pdf_tables._draw(pdf, pdf_tables._case("zh", "column", (0, 1, 2)))
        image_id = _docker("image", "inspect", "--format", "{{.Id}}", image)
        volume = _docker("volume", "create", "--label", "omnimind-test=container")
        try:
            with _service(image_id, volume, grants, "live") as cid:
                initial = _check(cid, tokens, pdf)
                _docker("restart", cid)
                _wait(cid)
                if _check(cid, tokens) != initial:
                    raise RuntimeError("Restart changed the evidence")
                for args in (
                    ("backup", "/data/copy"),
                    ("restore", "/data/copy", "/data/recovered"),
                ):
                    result = _docker(
                        "exec", cid, "env", "-u", "OMNIMIND_ACCESS_FILE", "omnimind", *args
                    )
                    if not json.loads(result)["ok"]:
                        raise RuntimeError("Recovery drill failed")
                # The same image must reject a typo instead of creating a second library.
                _docker(
                    "exec",
                    cid,
                    "python",
                    "-I",
                    "-c",
                    "from pathlib import Path\n"
                    "import os,subprocess\n"
                    "target = Path('/data/missing')\n"
                    "result = subprocess.run(['omnimind', 'serve', '--host', '0.0.0.0', "
                    "'--require-existing'], env=dict(os.environ, OMNIMIND_HOME=str(target)), "
                    "capture_output=True, timeout=25)\n"
                    "assert result.returncode != 0 and b'Library not found' in result.stderr\n"
                    "assert not target.exists()",
                )
            with _service(image_id, volume, grants, "recovered", require_existing=True) as cid:
                if _check(cid, tokens) != initial:
                    raise RuntimeError("Recovery changed the evidence")
        finally:
            _docker("volume", "rm", volume)
    return dict(
        protocol="omnimind-container-v2",
        image=image_id,
        omnimind=initial["version"],
        docker=_docker("version", "--format", "{{.Server.Version}}"),
        checks=[
            "nonroot",
            "docker_health",
            "grants",
            "unembedded_cjk_table",
            "citation",
            "tenant_isolation",
            "restart",
            "online_backup",
            "restore",
            "missing_library_refused",
            "guarded_start",
        ],
        passed=True,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", help="A trusted local image name")
    parser.add_argument("--output", type=Path)
    opts = parser.parse_args()
    result = json.dumps(evaluate(opts.image), indent=2, sort_keys=True)
    if opts.output:
        opts.output.parent.mkdir(parents=True, exist_ok=True)
        with opts.output.open("x", encoding="utf8", newline="\n") as dest:
            dest.write(result + "\n")
    print(result)


if __name__ == "__main__":
    main()
