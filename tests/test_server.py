"""Public ASGI entry point tests, including upload streaming and grant reloads."""

import hashlib
import json
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest

from omnimind.server import create_app

pytestmark = pytest.mark.asyncio


@pytest.fixture(autouse=True)
def local(monkeypatch):
    for key in (
        "OMNIMIND_ACCESS_FILE",
        "OMNIMIND_LAMP_CONFIG",
        "OMNIMIND_MAX_UPLOAD_MB",
        "OMNIMIND_TENANT",
    ):
        monkeypatch.delenv(key, raising=False)


class Desk:
    encoder = SimpleNamespace(name="test")
    staged: Path | None = None

    def stats(self, who):
        return {"documents": 0, "segments": 0, "collections": len(who.collections)}

    def ingest(self, who, path, collection, **metadata):
        self.staged = path
        assert path.is_file()
        return {
            "id": "a",
            "collection": collection,
            **metadata,
            "created_at": "2026-01-01T00:00:00Z",
            "segments": 1,
            "version": 1,
            "size": path.stat().st_size,
            "modality": "text",
        }

    def search(self, who, **kwargs):
        raise RuntimeError("private device path")


def _client(kb, peer="127.0.0.1"):
    transport = httpx.ASGITransport(app=create_app(kb), client=(peer, 1234))
    return httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8765")


async def test_desk_and_offline_contract():
    async with _client(Desk()) as client:
        index = await client.get("/")
        assert index.status_code == 200 and "OmniMind" in index.text
        assert "media-src 'self' blob:" in index.headers["Content-Security-Policy"]
        assert (await client.get("/static/logo.svg")).status_code == 200
        docs = await client.get("/api/docs")
        assert "/api/search/media" in docs.text
        spec = (await client.get("/api/openapi.json")).json()
        endpoint = spec["paths"]["/api/search"]["post"]
        assert endpoint["security"] == [{"HTTPBearer": []}]
        status = await client.get("/api/status")
        assert "no-store" in status.headers["cache-control"]
        assert status.json()["tenant"] == "local"
        assert status.json()["allowed_collections"] is None


async def test_bounds_and_cleanup(monkeypatch):
    monkeypatch.setenv("OMNIMIND_MAX_UPLOAD_MB", "1")
    kb = Desk()
    async with _client(kb) as client:
        url = "/api/documents"
        data = {"collection": "娴嬭瘯", "tags": "RAG, 鏂囨。"}
        res = await client.post(url, data=data, files={"file": ("docs/notes.txt", b"archive")})
        assert res.status_code == 200
        assert res.json()["source"] == res.json()["title"] == "notes.txt"
        assert res.json()["tags"] == ["RAG", "鏂囨。"]
        assert kb.staged and not kb.staged.exists()
        files = {"file": ("notes.txt", b"x" * ((1 << 20) + 1))}
        assert (await client.post(url, data=data, files=files)).status_code == 413
        for name, content in [("empty.txt", b""), ("bad", b"text")]:
            res = await client.post(url, data=data, files={"file": (name, content)})
            assert res.status_code == 422

        async def stream():
            for _ in range(70):
                yield b"x" * 1024

        oversized = await client.post(
            "/api/search", headers={"Content-Type": "application/json"}, content=stream()
        )
        assert oversized.status_code == 413
        assert (await client.post("/api/search", content=b"x" * 65537)).status_code == 413


async def test_authority_and_validation():
    async with _client(Desk(), "192.0.2.5") as client:
        assert (await client.get("/api/status")).status_code == 403
    async with _client(Desk()) as client:
        assert (await client.get("http://other.example/api/status")).status_code == 403
        origin = {"Origin": "https://other.example"}
        assert (await client.post("/api/documents", headers=origin)).status_code == 403
        for body in (
            {"query": "  "},
            {"query": "sky", "tenant": "other"},
            {"query": "sky", "mode": "bad"},
            {"query": "sky", "limit": 101},
            {"query": "sky", "modalities": ["bad"]},
        ):
            reply = await client.post("/api/search", json=body)
            assert reply.status_code == 422
            assert isinstance(reply.json()["detail"], str)
        result = await client.post("/api/search", json={"query": "sky"})
        assert result.status_code == 503
        assert "private device" not in result.text


def grant(tenant: str, token: str, *, write: bool) -> dict:
    return {
        "tenant": tenant,
        "subject": "test",
        "collections": ["demo"],
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "write": write,
    }


async def test_authenticated_boundary(tmp_path, monkeypatch):
    access = tmp_path / "grants.json"
    access.write_text(json.dumps({"tokens": [grant("acme", "read", write=False)]}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    async with _client(Desk(), "192.0.2.9") as client:
        url = "/api/documents"
        assert (await client.get("/api/openapi.json")).status_code == 200
        assert (await client.post(url)).status_code == 401
        assert (await client.get("/api/status?token=read")).status_code == 401
        client.headers["authorization"] = "Bearer read"
        status = (await client.get("/api/status")).json()
        assert status["write"] is False
        assert status["allowed_collections"] == ["demo"]
        assert (await client.post(url)).status_code == 403
        assert (await client.delete(url + "/a")).status_code == 403
        access.write_text(json.dumps({"tokens": []}))
        assert (await client.get("/api/status")).status_code == 401


@pytest.mark.parametrize("conditional", [True, False])
async def test_concurrent_edit_requires_fresh_delete_confirmation(
    tmp_path, monkeypatch, conditional
):
    from omnimind.core import KnowledgeBase

    tokens = [grant("team", name, write=name != "reader") for name in ("a", "b", "reader")]
    tokens.append(grant("other", "other", write=True))
    access = tmp_path / "grants.json"
    access.write_text(json.dumps({"tokens": tokens}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    docs = "/api/documents"
    async with _client(KnowledgeBase(tmp_path / "store")) as client:
        paths = []
        bodies = [b"first manual", b"second manual"]
        for who, body in zip(("a", "b"), bodies, strict=True):
            client.headers["authorization"] = "Bearer " + who
            upload = await client.post(
                docs, data={"collection": "demo"}, files={"file": ("manual.txt", body)}
            )
            assert upload.status_code == 200
            paths.append(docs + "/" + upload.json()["id"])
        old, new = paths
        stale = old + "?if_current=true"
        for who, status in [("reader", 403), ("other", 404), ("a", 409)]:
            client.headers["authorization"] = "Bearer " + who
            response = await client.delete(stale)
            assert response.status_code == status
        assert response.json() == {"detail": "Document changed. Refresh before deleting."}
        assert (await client.delete(new + "?if_current=unknown")).status_code == 422
        for path, body in zip(paths, bodies, strict=True):
            assert (await client.get(path + "/content")).content == body
        assert len((await client.get(new + "/versions")).json()) == 2
        # An unconditional API call may still remove the lineage by any retained ID.
        delete = new + "?if_current=true" if conditional else old
        assert (await client.delete(delete)).status_code == 204
        for path in paths:
            assert (await client.get(path)).status_code == 404


@pytest.mark.parametrize("same_content", [False, True])
async def test_upload_reuses_each_source_metadata_and_supports_explicit_changes(
    tmp_path, monkeypatch, same_content
):
    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    docs = "/api/documents"
    async with _client(KnowledgeBase(tmp_path / "store")) as client:

        async def upload(name, text, **options):
            return await client.post(
                docs, data={"collection": "demo", **options}, files={"file": (name, text)}
            )

        keep = {"keep_title": "true", "keep_tags": "true"}
        code = b"ALD-77 instructions"
        first = await upload(
            "a.txt", code, title="Specific manual", tags="Model-X,v2", if_collection_empty=True
        )
        assert first.status_code == 200
        second = await upload("b.txt", code, title="Service", tags="Model-Y")
        assert second.status_code == 200
        for name in ("a.txt", "new.txt"):
            collision = await upload(name, code, if_collection_empty=True, **keep)
            assert collision.status_code == 409
            assert collision.json() == {"detail": "Collection already has documents"}
        assert (await upload("a.txt", code, keep_tags=True, tags="different")).status_code == 422
        assert (await upload("a.txt", code, keep_title=True, title="different")).status_code == 422
        assert (await upload("a.txt", code, keep_title="maybe")).status_code == 422
        assert (await upload("a.txt", code, if_collection_empty="maybe")).status_code == 422
        assert len((await client.get(docs)).json()) == 2

        body = code if same_content else code + b" revision"
        for name, before in (("a.txt", first.json()), ("b.txt", second.json())):
            response = await upload(name, body, **keep)
            assert response.status_code == 200
            result = response.json()
            assert result["title"] == before["title"]
            assert result["tags"] == before["tags"]
            assert result["version"] == (1 if same_content else 2)
            assert (result["id"] == before["id"]) == same_content
        filtered = await client.post(
            "/api/lookup", json={"code": "ALD-77", "required_tags": ["Model-X", "v2"]}
        )
        assert filtered.status_code == 200
        assert [hit["title"] for hit in filtered.json()["hits"]] == ["Specific manual"]

        new = (await upload("c.txt", body, **keep)).json()
        assert new["version"] == 1 and new["title"] == "c.txt" and new["tags"] == []
        tagged = (await upload("a.txt", body, keep_title=True, tags="new")).json()
        assert tagged["title"] == "Specific manual" and tagged["tags"] == ["new"]
        cleared = (await upload("a.txt", body, keep_title=True, tags="")).json()
        assert cleared["title"] == "Specific manual" and cleared["tags"] == []
        # Calls without the new flags retain their original replacement semantics.
        plain = (await upload("b.txt", body)).json()
        assert plain["title"] == "b.txt" and plain["tags"] == []


async def test_create_collection_checks_grants_before_testing_for_documents(tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase

    tokens = [grant("team", "writer", write=True), grant("team", "reader", write=False)]
    tokens.append(grant("other", "outside", write=True))
    access = tmp_path / "grants.json"
    access.write_text(json.dumps({"tokens": tokens}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    async with _client(KnowledgeBase(tmp_path / "store")) as client:
        for token, collection, expected in (
            ("writer", "demo", 200),
            ("reader", "demo", 403),
            ("writer", "private", 403),
            ("outside", "demo", 200),
            ("writer", "demo", 409),
        ):
            response = await client.post(
                "/api/documents",
                data={"collection": collection, "if_collection_empty": "true"},
                headers={"authorization": f"Bearer {token}"},
                files={"file": ("manual.txt", b"ALD-77 service manual")},
            )
            assert response.status_code == expected


@pytest.mark.parametrize(
    ("initial", "rival_name", "conditions"),
    [
        (False, "manual.txt", {"if_collection_empty": True}),
        (False, "other.txt", {"if_collection_empty": True}),
        (False, "manual.txt", {"keep_title": True}),
        (True, "manual.txt", {"keep_tags": True}),
        (True, "manual.txt", {"keep_title": True}),
        (True, None, {"keep_title": True, "keep_tags": True}),
    ],
)
async def test_conditional_upload_rechecks_at_publication(
    tmp_path, monkeypatch, initial, rival_name, conditions
):
    from contextlib import closing

    from omnimind.core import KnowledgeBase
    from omnimind.types import Principal

    monkeypatch.setenv("OMNIMIND_TENANT", "team")
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    root = tmp_path / "store"
    who = Principal("team", frozenset({"demo"}), True)
    path = tmp_path / "manual.txt"
    kb = KnowledgeBase(root)
    with closing(KnowledgeBase(root)) as other:
        if initial:
            path.write_bytes(b"initial")
            before = other.ingest(who, path, "demo", title="Original", tags=["v1"])
        stage = kb._stage

        def edit_during_upload(*args):
            count = stage(*args)
            if rival_name:
                path.write_bytes(b"concurrent update")
                other.ingest(who, path, "demo", source=rival_name, title="Latest", tags=["v2"])
            else:
                other.delete(who, before["id"])
            return count

        monkeypatch.setattr(kb, "_stage", edit_during_upload)
        async with _client(kb) as client:
            response = await client.post(
                "/api/documents",
                data={"collection": "demo", **conditions},
                files={"file": ("manual.txt", b"staged replacement")},
            )
            assert response.status_code == 409
            if "if_collection_empty" in conditions:
                assert response.json() == {"detail": "Collection already has documents"}
            else:
                assert response.json() == {"detail": "Document changed. Refresh before uploading."}
            rows = (await client.get("/api/documents")).json()
            if rival_name:
                assert len(rows) == 1
                assert rows[0]["source"] == rival_name
                assert rows[0]["title"] == "Latest" and rows[0]["tags"] == ["v2"]
                assert rows[0]["version"] == (2 if initial else 1)
            else:
                assert rows == []


async def test_authenticated_knowledge_roundtrip(tmp_path, monkeypatch):
    """Exercise the real index, authorization, previews, media queries, and revisions."""
    import io

    from PIL import Image

    from omnimind.core import KnowledgeBase

    tokens = [grant(tenant, tenant, write=True) for tenant in ("team", "other")]
    access = tmp_path / "grants.json"
    access.write_text(json.dumps({"tokens": tokens}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(access))
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.delenv("OMNIMIND_ASR_MODEL", raising=False)
    monkeypatch.delenv("OMNIMIND_VLM_URL", raising=False)
    monkeypatch.delenv("OMNIMIND_ANSWER_URL", raising=False)
    async with _client(KnowledgeBase(tmp_path / "store")) as client:
        client.headers["authorization"] = "Bearer team"
        docs = "/api/documents"
        form = {"collection": "demo"}
        original = b"Saturn has ice rings."
        upload = await client.post(docs, data=form, files={"file": ("note.txt", original)})
        assert upload.status_code == 200, upload.text
        path = docs + "/" + upload.json()["id"]
        assert (await client.get(path)).json() == upload.json()
        assert len((await client.get(path + "/versions")).json()) == 1
        segments = path + "/segments"
        assert (await client.get(segments, params={"limit": 1})).json()[0]["pos"] == 0
        assert (await client.get(segments, params={"offset": 1})).json() == []
        assert (await client.get(segments, params={"offset": -1})).status_code == 422
        assert (await client.head(path + "/content")).status_code == 200
        chunk = await client.get(path + "/content", headers={"Range": "bytes=2-5"})
        assert chunk.status_code == 206 and chunk.content == original[2:6]
        assert chunk.headers["content-range"] == f"bytes 2-5/{len(original)}"
        bad_range = await client.get(path + "/content", headers={"Range": "bytes=100-"})
        assert bad_range.status_code == 416
        assert (await client.get(docs, params={"collection": "elsewhere"})).status_code == 403
        query = {"query": "Saturn", "limit": 1}
        search = await client.post("/api/search", json=query)
        hit = search.json()[0]
        assert hit["document_id"] == upload.json()["id"]
        eid = "/api/evidence/" + hit["id"]
        assert (await client.get(eid)).json()["text"] == original.decode()
        assert (await client.get(eid + "/related")).status_code == 200
        answer = await client.post("/api/answer", json=query)
        assert answer.json()["citations"][0]["id"] == hit["id"]
        buf = io.BytesIO()
        Image.new("RGB", (128, 80), (200, 10, 12)).save(buf, format="PNG")
        png = {"file": ("picture.png", buf.getvalue(), "image/png")}
        picture = await client.post(docs, data=form, files=png)
        result = await client.post("/api/search/media", data={"modalities": "image"}, files=png)
        image_hit = result.json()[0]
        assert image_hit["document_id"] == picture.json()["id"]
        thumb = "/api/evidence/" + image_hit["id"] + "/preview"
        assert (await client.get(thumb)).content.startswith(b"\xff\xd8")
        assert (await client.get("/api/status")).json()["documents"] == 2
        by_ref = {"evidence_id": image_hit["id"], "query": "Saturn"}
        more = await client.post("/api/search", json=by_ref)
        assert more.status_code == 200
        assert all(h["id"] != image_hit["id"] for h in more.json())
        by_ref["mode"] = "lexical"
        assert (await client.post("/api/search", json=by_ref)).status_code == 422

        later = await client.post(docs, data=form, files={"file": ("note.txt", b"Saturn orbits.")})
        assert later.json()["version"] == 2
        assert len((await client.get(path + "/versions")).json()) == 2
        past = await client.post(
            "/api/search", json={**query, "as_of": upload.json()["created_at"]}
        )
        assert past.json()[0]["document_id"] == upload.json()["id"]
        assert (await client.get(path + "/content")).content == original

        client.headers["authorization"] = "Bearer other"
        for route in (
            path,
            path + "/versions",
            path + "/content",
            segments,
            eid,
            eid + "/related",
            thumb,
        ):
            assert (await client.get(route)).status_code == 404
        assert (await client.get("/api/collections")).json() == []
        assert (await client.post("/api/search", json=query)).json() == []
        assert (await client.delete(path)).status_code == 404

        client.headers["authorization"] = "Bearer team"
        assert (await client.delete(path)).status_code == 204
        assert (await client.get(docs + "/" + later.json()["id"])).status_code == 404
        assert (await client.get(path)).status_code == 404


async def test_perception_http_scope_upload_and_evidence(tmp_path, monkeypatch):
    """Use real storage, media extraction and search. Stub only the model transport."""
    import base64
    import io
    import os

    from PIL import Image

    from omnimind import perception
    from omnimind.core import KnowledgeBase

    for name in list(os.environ):
        if name.startswith(("OMNIMIND_PERCEPTION_", "OMNIMIND_ASR_", "OMNIMIND_VLM_")):
            monkeypatch.delenv(name)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.setenv("OMNIMIND_MAX_UPLOAD_MB", "1")
    grants = [
        grant("acme", "owner", write=True),
        grant("acme", "read", write=False),
        grant("other", "other", write=False),
    ]
    acl = tmp_path / "readers.json"
    acl.write_text(json.dumps({"tokens": grants}))
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(acl))
    received = []

    def reply(cfg, content, *, compare=False):
        assert compare is False
        received.append(content)
        return json.dumps({"claims": [{"refs": ["m1"], "text": "A blue panel."}]})

    monkeypatch.setattr(perception, "_post", reply)

    def picture(color):
        buf = io.BytesIO()
        Image.new("RGB", (180, 140), color).save(buf, format="PNG")
        return {"file": ("upload.png", buf.getvalue(), "image/png")}

    async with _client(KnowledgeBase(tmp_path / "reviews")) as client:
        review = "/api/perceive"
        probe = review + "/media"
        ask = {"query": "Blue panel?", "collection": "demo", "limit": 1}
        assert (await client.post(review, json=ask)).status_code == 401
        assert (await client.post(probe)).status_code == 401
        client.headers["authorization"] = "Bearer owner"
        doc = await client.post(
            "/api/documents", data={"collection": "demo"}, files=picture("blue")
        )
        segments = f"/api/documents/{doc.json()['id']}/segments"
        eid = (await client.get(segments)).json()[0]["id"]
        pin = {**ask, "evidence_id": eid}
        client.headers["authorization"] = "Bearer read"
        assert (await client.post(review, json=pin)).status_code == 503
        monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "http://127.0.0.1/v1/chat/completions")
        monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "fixture")
        monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
        assert (await client.post(review, json={**pin, "limit": 7})).status_code == 422
        assert (await client.post(review, json={**pin, "collection": "else"})).status_code == 403
        oversize = {"file": ("oversize.png", b"x" * ((1 << 20) + 1))}
        assert (await client.post(probe, data=ask, files=oversize)).status_code == 413
        assert (await client.post(probe, files=picture("red"))).status_code == 422
        client.headers["authorization"] = "Bearer other"
        assert (await client.post(review, json=pin)).status_code == 404
        absent = await client.post(probe, data=ask, files=picture("red"))
        assert absent.json()["grounded"] is False and not received
        client.headers["authorization"] = "Bearer read"
        for response in (
            await client.post(review, json=pin),
            await client.post(probe, data=ask, files=picture("red")),
        ):
            assert response.status_code == 200, response.text
            result = response.json()
            assert result["grounded"] and result["answer"] == "A blue panel. [1]"
            assert result["citations"][0]["id"] == eid
            [reviewed] = result["citations"][0]["meta"]["reviewed"]
            assert reviewed["kind"] == "image" and reviewed["page"] is None
        assert len(received) == 2
        for content in received:
            encoded = content[-1]["image_url"]["url"].split(",", 1)[1]
            with Image.open(io.BytesIO(base64.b64decode(encoded))) as frame:
                assert frame.getpixel((5, 5))[2] > 245
        assert (await client.get("/api/status")).json()["documents"] == 1


async def test_timed_evidence_and_media_query(tmp_path, monkeypatch):
    import io
    import wave

    import av
    import numpy as np
    from PIL import Image

    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.delenv("OMNIMIND_ASR_MODEL", raising=False)
    monkeypatch.delenv("OMNIMIND_VLM_URL", raising=False)
    audio = io.BytesIO()
    samples = np.sin(np.arange(16000) * 2 * np.pi * 440 / 16000) * 16000
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes(samples.astype("<i2").tobytes())
    video = io.BytesIO()
    with av.open(video, mode="w", format="mp4") as container:
        stream = container.add_stream("mpeg4", rate=10)
        codec = stream.codec_context
        codec.width, codec.height, codec.pix_fmt = 96, 64, "yuv420p"
        for t in range(10):
            frame = av.VideoFrame.from_image(Image.new("RGB", (96, 64), "red"))
            frame.pts = t
            container.mux(stream.encode(frame))
        container.mux(stream.encode())

    async with _client(KnowledgeBase(tmp_path / "media")) as client:
        for kind, name, content in (
            ("audio", "tone.wav", audio.getvalue()),
            ("video", "frame.mp4", video.getvalue()),
        ):
            file = {"file": (name, content)}
            uploaded = await client.post("/api/documents", data={"collection": "clips"}, files=file)
            assert uploaded.status_code == 200, uploaded.text
            search = await client.post("/api/search/media", data={"modalities": kind}, files=file)
            assert search.status_code == 200, search.text
            exact = search.json()[0]
            assert exact["document_id"] == uploaded.json()["id"]
            assert exact["start"] == 0 and exact["end"] == pytest.approx(1, abs=0.1)
            url = f"/api/documents/{exact['document_id']}/content"
            cut = await client.get(url, headers={"Range": "bytes=4-14"})
            assert cut.status_code == 206
            assert cut.headers["content-type"].startswith(f"{kind}/")
            assert cut.content == content[4:15]
            preview = await client.get(f"/api/evidence/{exact['id']}/preview")
            assert preview.status_code == (200 if kind == "video" else 404)
