"""Exercise binding mutations through the public CLI and granted ASGI interface."""

import hashlib
import json

import httpx
import pytest
from PIL import Image
from typer.testing import CliRunner

from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal
from omnimind.verify import verify


@pytest.mark.asyncio
async def test_granted_bindings_across_interfaces(monkeypatch, tmp_path):
    root = tmp_path / "store"
    config = tmp_path / "access.json"
    monkeypatch.setenv("OMNIMIND_HOME", str(root))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(config))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    grants = [
        {
            "sha256": hashlib.sha256(key.encode()).hexdigest(),
            "collections": ["hall"],
            "tenant": "studio",
            "write": write,
            "subject": "example",
        }
        for key, write in [("viewer", False), ("editor", True)]
    ]
    config.write_text(json.dumps({"tokens": grants}))
    owner = Principal("studio", frozenset({"hall"}), True)
    kb = KnowledgeBase(root)
    txt = tmp_path / "label.txt"
    txt.write_text("📷 北厅 展览", encoding="utf-8")
    photo = tmp_path / "image.png"
    Image.new("RGB", (32, 32), "blue").save(photo)

    def put(path):
        return kb.segments(owner, kb.ingest(owner, path, "hall")["id"])[0]["id"]

    a, b = put(txt), put(photo)
    url = f"bindings/{a}/{b}"
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 4031))
    request = {"start": 2, "end": 4}
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        assert (await api.put(url, json=request)).status_code == 401
        api.headers["Authorization"] = "Bearer viewer"
        assert (await api.put(url, json=request)).status_code == 403
        assert (await api.delete(url)).status_code == 403
        api.headers["Authorization"] = "Bearer editor"
        for invalid in (
            dict(start=True),
            dict(end=0),
            dict(end=8),
            dict(start="2"),
            dict(text="unknown"),
        ):
            assert (await api.put(url, json={**request, **invalid})).status_code == 422
        result = (await api.put(url, json=request)).raise_for_status().json()
        assert result == dict(request, text_id=a, media_id=b)
        assert (await api.put(url, json=request)).json() == result
        api.headers["Authorization"] = "Bearer viewer"
        other = (await api.get(f"evidence/{b}/related")).raise_for_status().json()[0]
        assert other["scores"]["binding"] == result
        assert other["text"][2:4] == "北厅"
        assert (await api.delete(url)).status_code == 403
        assert verify(root, owner)["media_bindings"] == 1
        assert verify(root, Principal("other", owner.collections))["media_bindings"] == 0
        api.headers["Authorization"] = "Bearer editor"
        for removed in (True, False):
            assert (await api.delete(url)).json() == {"removed": removed}

    runner = CliRunner()
    monkeypatch.setenv("OMNIMIND_TOKEN", "editor")
    result = runner.invoke(app, ["bind-media", a, b, "--start", "2", "--end", "4"])
    assert result.exit_code == 0
    assert json.loads(result.stdout)["media_id"] == b
    assert verify(root, owner)["ok"]
    with kb.connection(write=True) as con:
        con.execute("UPDATE media_bindings SET end=100")
    assert verify(root, owner)["issues"] == {"invalid_media_binding": 1}
    assert verify(root, Principal("other", owner.collections))["ok"]
    result = runner.invoke(app, ["unbind-media", a, b])
    assert result.exit_code == 0 and json.loads(result.stdout)["removed"]
    assert verify(root, owner)["ok"]
