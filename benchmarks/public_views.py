"""Exercise the four TeX search result layouts through the local ASGI app."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter_ns
from unittest.mock import patch

import httpx

from omnimind.server import Search, create_app

# Rotate positions and first-order carryover once per block of four queries.
VIEWS = ("document_10", "evidence_10", "evidence_20", "document_20")
_ORDER = ((0, 1, 3, 2), (1, 2, 0, 3), (2, 3, 1, 0), (3, 0, 2, 1))


@dataclass(frozen=True)
class Page:
    posts: list[str]
    positions: list[int]
    size: int
    ns: int


def _request(view, question):
    # Leave the API defaults implicit. The desk explicitly selects hybrid and 20.
    body = {"query": question, "collection": "tex"}
    if view.endswith("_20"):
        body.update(limit=20, mode="hybrid")
    if view.startswith("document_"):
        body.update(group_by="document")
    model = Search.model_validate(body)
    if f"{model.group_by}_{model.limit}" != view or model.mode != "hybrid":
        raise RuntimeError("API defaults changed. Check the view protocol")
    return body, model


def _validate(hits, allowed, model):
    if len(hits) > model.limit or len({h["id"] for h in hits}) != len(hits):
        raise RuntimeError("Unexpected number of results or repeated evidence")
    posts = []
    for hit in hits:
        key = allowed.get(hit["document_id"])
        if (
            key is None
            or hit["source"] != key
            or hit["version"] != 1
            or hit["collection"] != "tex"
            or not hit["is_current"]
            or "cross_encoder" in hit["scores"]
        ):
            raise RuntimeError("Unexpected catalog entry or ranking configuration")
        posts.append(key)
    if model.group_by == "document" and len(posts) != len(set(posts)):
        raise RuntimeError("Repeated post in a grouped view")
    return posts


async def _page(client, view, allowed, question):
    body, model = _request(view, question)
    start = perf_counter_ns()
    response = await client.post("/api/search", json=body)
    hits = response.raise_for_status().json()
    ns = perf_counter_ns() - start
    posts = _validate(hits, allowed, model)
    if hits:
        first = hits[0]
        ref = await client.get(f"/api/evidence/{first['id']}")
        actual = ref.raise_for_status().json()
        fields = ("id", "document_id", "source", "text", "version", "is_current", "pos")
        if any(first[k] != actual[k] for k in fields):
            raise RuntimeError("Inconsistent first citation in a search view")
    return Page(posts, [hit["pos"] for hit in hits], len(response.content), ns)


async def _run(app, token, reader, questions, allowed):
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://127.0.0.1",
        headers={"Authorization": f"Bearer {token}"},
        trust_env=False,
    ) as client:
        status = (await client.get("/api/status")).raise_for_status().json()
        if (
            status["tenant"] != reader.tenant
            or status["allowed_collections"] != ["tex"]
            or status["write"] is not False
        ):
            raise RuntimeError("Expected only the read-only TeX grant")
        pages = {view: [] for view in VIEWS}
        for view in VIEWS:
            await _page(client, view, allowed, next(iter(questions.values())))
        for i, question in enumerate(questions.values()):
            for idx in _ORDER[i % len(_ORDER)]:
                view = VIEWS[idx]
                pages[view].append(await _page(client, view, allowed, question))
            if (i + 1) % 50 == 0:
                print(f"Views {i + 1}/{len(questions)} queries", file=sys.stderr, flush=True)
        return pages


def search_views(kb, reader, questions, allowed):
    token = secrets.token_hex(24)
    grant = {
        "sha256": hashlib.sha256(token.encode()).hexdigest(),
        "collections": sorted(reader.collections),
        "tenant": reader.tenant,
        "subject": reader.subject,
        "write": reader.write,
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "grants.json"
        path.write_text(json.dumps({"tokens": [grant]}), encoding="utf8")
        with patch.dict(os.environ, OMNIMIND_ACCESS_FILE=str(path)):
            app = create_app(kb)
            return asyncio.run(_run(app, token, reader, questions, allowed))
