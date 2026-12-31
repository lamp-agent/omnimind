"""Cheap readiness checks and ownership of the ASGI worker's catalog."""

import hashlib
import json
from contextlib import asynccontextmanager, closing
from unittest.mock import Mock

import httpx
import pytest

from omnimind.core import KnowledgeBase
from omnimind.server import create_app

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def local(monkeypatch, tmp_path):
    for key in ("OMNIMIND_ACCESS_FILE", "OMNIMIND_LAMP_CONFIG", "OMNIMIND_AUDIT"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("OMNIMIND_HOME", str(tmp_path / "current #1"))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_OCR", "0")


@pytest.fixture
def catalog(tmp_path):
    with closing(KnowledgeBase(tmp_path / "current #1")) as kb:
        yield kb


@asynccontextmanager
async def _client(app):
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8765"
        ) as client,
    ):
        yield client


async def _expect(client, code):
    reply = await client.get("/healthz")
    assert reply.status_code == code and reply.content == b""
    assert "no-store" in reply.headers["cache-control"]
    assert "x-omnimind-request-id" not in reply.headers


async def test_probe_respects_local_boundary_and_skips_model_and_quota(catalog, monkeypatch):
    monkeypatch.setenv("OMNIMIND_REQUESTS_PER_MINUTE", "1")
    forbidden = Mock(side_effect=AssertionError("Unexpected inference"))
    monkeypatch.setattr(catalog.encoder, "encode", forbidden)
    async with _client(create_app(catalog)) as client:
        await _expect(client, 204)
        await _expect(client, 204)
        for headers in ({"origin": "https://other.example"}, {"host": "other.example"}):
            assert (await client.get("/healthz", headers=headers)).status_code == 403
        assert (await client.get("/api/status")).status_code == 200
        assert (await client.get("/api/status")).status_code == 429
        await _expect(client, 204)
    forbidden.assert_not_called()


async def test_probe_tracks_grant_reload_without_revealing_contents(catalog, monkeypatch, tmp_path):
    config = tmp_path / "access.json"
    subject = dict(
        tenant="unit",
        subject="reader",
        collections=["manual"],
        sha256=hashlib.sha256(b"reader").hexdigest(),
    )
    valid = json.dumps({"tokens": [subject]})
    config.write_text(valid)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(config))
    async with _client(create_app(catalog)) as client:
        await _expect(client, 204)
        assert (await client.get("/api/status")).status_code == 401
        auth = {"authorization": "Bearer reader"}
        assert (await client.get("/api/status", headers=auth)).status_code == 200
        config.unlink()
        await _expect(client, 503)
        for broken in (
            "{",
            '{"tokens": {}}',
            '{"tokens":[null]}',
            json.dumps({"tokens": [subject] * 2}),
        ):
            config.write_text(broken)
            await _expect(client, 503)
            assert (await client.get("/api/status", headers=auth)).status_code == 401
        config.write_text(valid)
        await _expect(client, 204)
        assert (await client.get("/api/status", headers=auth)).status_code == 200


@pytest.mark.parametrize(
    "change",
    [
        "UPDATE settings SET value='other' WHERE key='catalog_id'",
        "DELETE FROM settings WHERE key='encoder'",
        "PRAGMA user_version = 100",
        "DROP TABLE chunks",
    ],
)
async def test_probe_detects_mismatched_catalog(change, catalog):
    async with _client(create_app(catalog)) as client:
        await _expect(client, 204)
        with catalog.connection(write=True) as db:
            db.execute(change)
        await _expect(client, 503)


async def test_probe_does_not_recreate_lost_catalog_or_directory(catalog):
    async with _client(create_app(catalog)) as client:
        await _expect(client, 204)
        catalog.objects.rmdir()
        await _expect(client, 503)
        assert not catalog.objects.exists()
        catalog.objects.mkdir()
        await _expect(client, 204)
        path = catalog.root / "catalog.sqlite3"
        path.rename(path.with_suffix(".saved"))
        await _expect(client, 503)
        assert not path.exists()


async def test_lifespan_closes_only_worker_owned_storage(monkeypatch, catalog):
    close = Mock(wraps=catalog.close)
    monkeypatch.setattr(catalog, "close", close)
    async with _client(create_app(catalog)) as client:
        await _expect(client, 204)
    close.assert_not_called()
    monkeypatch.setattr("omnimind.core.KnowledgeBase", lambda root: catalog)
    async with _client(create_app()) as client:
        await _expect(client, 204)
        close.assert_not_called()
    close.assert_called_once_with()
