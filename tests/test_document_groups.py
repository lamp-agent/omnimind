"""The requested source count is separate from the number of matching segments."""

import json

import httpx
import numpy as np
import pytest
from typer.testing import CliRunner

from omnimind import media
from omnimind.cli import app
from omnimind.core import KnowledgeBase
from omnimind.server import create_app
from omnimind.types import Principal, Segment

USER = Principal("local", frozenset({"catalog"}), True)


class FixtureEncoder:
    name = "document-test"

    def encode(self, batch):
        # All the first document's segments are stronger matches than the second.
        return np.array(
            [[0.8, 0.6] if "secondary" in p.text else [1.0, 0.0] for p in batch],
            dtype="<f4",
        )


@pytest.fixture(autouse=True)
def isolate(monkeypatch):
    for name in ("ACCESS_FILE", "TENANT", "RERANK_MODEL", "ANN", "AUDIO_MODE"):
        monkeypatch.delenv("OMNIMIND_" + name, raising=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")


def test_long_source_does_not_exhaust_document_count(tmp_path, monkeypatch):
    def extract(path):
        if path.read_bytes() == b"short":
            yield Segment(text="secondary: Orion event coming in September.")
        else:
            for i in range(410):
                yield Segment(text=f"Orion Orion Orion {i}")

    monkeypatch.setattr(media, "extract", extract)
    kb = KnowledgeBase(tmp_path / "lib", encoder=FixtureEncoder())
    source = tmp_path / "title.txt"
    source.write_bytes(b"long")
    first = kb.ingest(USER, source, "catalog", source="first")
    source.write_bytes(b"short")
    second = kb.ingest(USER, source, "catalog", source="second")
    other = Principal("local", frozenset({"other"}), True)
    kb.ingest(other, source, "other", source="second")
    for mode in ("lexical", "dense", "hybrid"):
        plain = kb.search(USER, "Orion", mode=mode, limit=3)
        assert len(plain) == 3 and len({h["document_id"] for h in plain}) == 1
        results = kb.search(USER, "Orion", mode=mode, limit=3, group_by="document")
        assert [h["document_id"] for h in results] == [first["id"], second["id"]]
        assert results[0]["title"] == results[1]["title"] == "title.txt"
        assert results[0]["score"] >= results[1]["score"]
        assert kb.evidence(USER, results[1]["id"])["pos"] == 0
    with pytest.raises(ValueError, match="group_by"):
        kb.search(USER, "Orion", group_by="collection")
    assert not kb.search(Principal("none", USER.collections), "Orion", group_by="document")


@pytest.mark.asyncio
async def test_grouping_respects_revisions_and_reference_filters(tmp_path, monkeypatch):
    folder = tmp_path / "lib"
    monkeypatch.setenv("OMNIMIND_HOME", str(folder))
    kb = KnowledgeBase(folder)
    source = tmp_path / "version.txt"
    source.write_text("Orion catalog daily calendar. " * 95)
    old = kb.ingest(USER, source, "catalog")
    old_id = kb.segments(USER, old["id"])[0]["id"]
    source.write_text("Orion current guide to all evening services. " * 55)
    new = kb.ingest(USER, source, "catalog")
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 3124))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as http:
        req = {"group_by": "document", "query": "Orion"}
        now = (await http.post("search", json=req)).raise_for_status().json()
        assert len(now) == 1 and now[0]["document_id"] == new["id"]
        past = dict(req, as_of=old["created_at"], evidence_id=old_id)
        then = (await http.post("search", json=past)).raise_for_status().json()
        assert len(then) == 1 and then[0]["document_id"] == old["id"] and then[0]["id"] != old_id
        res = await http.post("search/media", data=req, files={"file": ("file.txt", b"Orion")})
        assert [h["document_id"] for h in res.raise_for_status().json()] == [new["id"]]
        assert (await http.post("search", json=dict(req, group_by="x"))).status_code == 422
    result = CliRunner().invoke(app, ["search", "Orion", "--group-by", "document"])
    assert result.exit_code == 0
    assert [h["id"] for h in json.loads(result.stdout)] == [now[0]["id"]]
