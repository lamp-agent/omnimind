"""Exercise the client-side MCP protocol against a fresh server process."""

import base64
import hashlib
import io
import json
import socket
import sys
import threading
import time
import wave
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock, patch

import av
import numpy as np
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image
from pydantic import ValidationError

from omnimind.config import Access
from omnimind.evidence_review import LookupRequest, ReviewRequest
from omnimind.mcp_remote import Remote, _endpoint
from omnimind.mcp_server import (
    _citation,
    _current_grant,
    _invoke,
    _Moments,
    _Related,
    _Search,
    _Sequence,
    configured_principal,
    create_server,
)
from omnimind.types import Principal


@pytest.mark.parametrize(
    ("tenant", "collections"),
    [("", "manuals"), ("team", ""), ("team", "*"), ("team", "manuals,*"), ("team", ",")],
)
def test_explicit_grant_required(monkeypatch, tenant, collections):
    monkeypatch.setenv("OMNIMIND_MCP_TENANT", tenant)
    monkeypatch.setenv("OMNIMIND_MCP_COLLECTIONS", collections)
    with pytest.raises(ValueError, match="OMNIMIND_MCP_TENANT"):
        configured_principal()


def test_reject_writable_principal():
    with pytest.raises(ValueError):
        create_server(None, Principal("team", frozenset({"manuals"}), True))


def _grant_file(path, *, tenant="team"):
    record = {
        "sha256": hashlib.sha256(b"test-only").hexdigest(),
        "tenant": tenant,
        "subject": "client",
        "collections": ["manuals", "training"],
        "write": True,
    }
    path.write_text(json.dumps({"tokens": [record]}), encoding="utf-8")


def test_current_grant_checks_scope(monkeypatch, tmp_path):
    path = tmp_path / "access.json"
    _grant_file(path)
    monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(path))
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "test-only")
    access = Access()
    scope = Principal("team", frozenset({"manuals", "private"}))
    grant = _current_grant(scope, access)
    assert grant == Principal("team", frozenset({"manuals"}), write=False, subject="client")
    _grant_file(path, tenant="different")
    with pytest.raises(PermissionError):
        _current_grant(scope, access)
    monkeypatch.delenv("OMNIMIND_ACCESS_FILE")
    with pytest.raises(PermissionError):
        _current_grant(scope, Access())


def test_bounded_citations():
    hit = {
        "id": "abc",
        "title": "A guide",
        "text": "甲" * 4000 + "乙",
        "meta": {"full_path": "private"},
        "source": "private",
    }
    page = _citation(hit, 4000)
    assert page["next_offset"] == 4000
    assert len(page["text"]) == 4000 and "private" not in json.dumps(page)
    page = _citation(hit, 4000, page["next_offset"])
    assert page["text"] == "乙" and page["next_offset"] is None


def test_related_projects_only_attachment_coordinates():
    kb = Mock()
    scope = Principal("team", frozenset({"manuals"}))
    binding = {"text_id": "note", "media_id": "clip", "start": 625, "end": 630}
    kb.related.return_value = [
        {
            "id": "clip",
            "title": "Video",
            "start": 2.75,
            "end": 5.0,
            "scores": {
                "links": ["attachment"],
                "binding": dict(binding, private="internal-only"),
                "other": "internal-only",
            },
        },
        {"id": "tag", "title": "Legacy", "scores": {"links": ["attachment"]}},
        {"id": "neighbor", "title": "Adjacent"},
    ]
    blocks, result = _invoke(kb, scope, _Related(evidence_id="note"))
    assert not blocks and "internal-only" not in json.dumps(result)
    clip, tag, neighbor = result["hits"]
    assert clip["binding"] == binding and clip["links"] == ["attachment"]
    assert (clip["start"], clip["end"]) == (2.75, 5.0)
    assert "binding" not in tag and tag["links"] == ["attachment"]
    assert "binding" not in neighbor and neighbor["links"] == []


@pytest.mark.parametrize("options", [{}, {"group_by": "evidence"}, {"group_by": "document"}])
def test_search_grouping_preserves_legacy_arguments(monkeypatch, options):
    scope = Principal("team", frozenset({"manuals"}))
    args = _Search(query="red", **options)
    expected = {"collection": None, "modalities": None, "limit": 5}
    if options.get("group_by") == "document":
        expected["group_by"] = "document"

    kb = Mock()
    kb.search.return_value = []
    _invoke(kb, scope, args)
    kb.search.assert_called_once_with(scope, "red", **expected)

    assert _bridge_arguments(monkeypatch, scope, "kb_search", args) == {"query": "red", **expected}


def test_attachment_search_arguments(monkeypatch):
    scope = Principal("team", frozenset({"manuals"}))
    params = {"query": "lantern", "collection": "manuals", "limit": 20, "attachment_limit": 10}
    for options in ({}, {"group_by": "document"}):
        args = _Search(**params, **options)
        assert _bridge_arguments(monkeypatch, scope, "kb_search", args) == {**params, **options}
        kb = Mock()
        kb.search_with_attachments.return_value = {"hits": [], "attachments": []}
        assert _invoke(kb, scope, args) == ([], {"hits": [], "attachments": []})
        kb.search_with_attachments.assert_called_once_with(
            scope, "lantern", collection="manuals", limit=20, attachment_limit=10
        )
        kb.search.assert_not_called()

    for bad in (
        {"query": "  "},
        {"limit": 21},
        {"group_by": "evidence"},
        {"modalities": ["text"]},
        {"modalities": None},
        {"evidence_id": "note"},
        {"as_of": "2025-12-12"},
        {"media": "photo.png"},
        *({"attachment_limit": v} for v in (None, 0, -1, 11, "1", 1.0, True, False)),
    ):
        with pytest.raises(ValidationError):
            _Search(**{**params, "limit": 5, **bad})


def test_prior_questions_normalize_before_bridge_and_keep_ranked_evidence(monkeypatch):
    params = {"query": "  Where? ", "prior_questions": [" first? ", " 中间 ", " Last? "]}
    args = _Search(**params)
    scope = Principal("team", frozenset({"manuals"}))
    options = {"collection": None, "limit": 5, "prior_questions": ["first?", "中间", "Last?"]}
    payload = _bridge_arguments(monkeypatch, scope, "kb_search", args)
    assert payload == {"query": "Where?", **options}
    assert _Search.model_validate(payload) == args
    kb = Mock()
    hit = {
        "id": "clip",
        "title": "A film",
        "start": 3.2,
        "end": 5.8,
        "score": 0.8,
        "text": "甲" * 800,
        "source": "private",
        "meta": {"path": "private"},
        "scores": {"question_rank": None, "history_rank": 1, "debug": "private"},
    }
    kb.search_history.return_value = [hit] * 8
    blocks, result = _invoke(kb, scope, args)
    kb.search_history.assert_called_once_with(scope, "Where?", **options)
    expected = dict(_citation(hit), score=0.8, question_rank=None, history_rank=1)
    assert not blocks and result == {"hits": [expected] * 5}
    assert "private" not in json.dumps(result) and "first?" not in json.dumps(result)
    kb.search.assert_not_called()


def test_prior_questions_strict_limits_and_exclusive_mode():
    params = {"query": "北门", "prior_questions": [" 🏮" + "甲" * 2044 + " "]}
    assert len(_Search(**params).prior_questions[0]) == 2045
    for bad in (
        {"query": "北门口"},
        {"query": " "},
        {"limit": 0},
        {"limit": 11},
        {"limit": True},
        {"modalities": None},
        {"modalities": ["pdf"]},
        {"group_by": "evidence"},
        {"group_by": "page"},
        {"attachment_limit": None},
        {"attachment_limit": 1},
        {"context_ids": ["guide"]},
        {"context_ids": None},
        {"include_other_sources": False},
        {"evidence_id": "a"},
        {"media": "clip.wav"},
        {"as_of": "2025-01-01"},
        *(
            {"prior_questions": v}
            for v in (
                None,
                [],
                "first",
                [None],
                [False],
                [1],
                [""],
                ["a", "  "],
                ["a"] * 4,
                ["a", "b" * 2044],
            )
        ),
    ):
        with pytest.raises(ValidationError):
            _Search(**{**params, **bad})


def test_source_search_arguments_and_bridge(monkeypatch):
    scope = Principal("team", frozenset({"manuals"}))
    ids = ["x" * 128, "a", "b", "c", "d", "e"]
    params = {"query": "West pavilion", "context_ids": ids, "collection": "manuals", "limit": 10}
    args = _Search(**params)
    assert _bridge_arguments(monkeypatch, scope, "kb_search", args) == params
    kb = Mock()
    kb.search_sources.return_value = []
    assert _invoke(kb, scope, args) == ([], {"hits": []})
    kb.search_sources.assert_called_once_with(
        scope, params["query"], context_ids=ids, collection="manuals", limit=10
    )
    kb.search_sources.side_effect = KeyError
    with pytest.raises(KeyError):
        _invoke(kb, scope, args)
    kb.search.assert_not_called()
    for bad in (
        {"query": " "},
        {"limit": 11},
        {"limit": 0},
        {"limit": True},
        {"modalities": None},
        {"modalities": ["text"]},
        {"group_by": "evidence"},
        {"group_by": "document"},
        {"group_by": "page"},
        {"attachment_limit": 1},
        {"evidence_id": "a"},
        {"as_of": "2025-12-12"},
        {"media": "clip.wav"},
        *(
            {"context_ids": value}
            for value in (None, [], [""], [" "], ["x" * 129], [1], ["a", "a"], "a", ids + ["f"])
        ),
    ):
        with pytest.raises(ValidationError):
            _Search(**{**params, **bad})


def test_expanded_sources_require_explicit_boolean_and_valid_context(monkeypatch):
    scope = Principal("team", frozenset({"manuals"}))
    params = {"query": "museum", "collection": "manuals", "context_ids": ["guide"], "limit": 5}
    for value in (None, "true", "false", 0, 1, 1.0, {}, []):
        with pytest.raises(ValidationError):
            _Search(**params, include_other_sources=value)
    for value in (True, False):
        with pytest.raises(ValidationError):
            _Search(query="museum", include_other_sources=value)

    kb = Mock()
    hit = {
        "id": "tickets",
        "title": "Admission",
        "score": 0.8,
        "scores": {"context_rank": None, "global_rank": 1, "debug": "internal"},
    }
    kb.search_sources.return_value = [hit]
    for expand in (False, True):
        args = _Search(**params, include_other_sources=expand)
        added = {"include_other_sources": True} if expand else {}
        assert _bridge_arguments(monkeypatch, scope, "kb_search", args) == {**params, **added}
        blocks, result = _invoke(kb, scope, args)
        kb.search_sources.assert_called_once_with(
            scope, "museum", collection="manuals", context_ids=["guide"], limit=5, **added
        )
        expected = dict(_citation(hit), score=0.8)
        if expand:
            expected.update(context_rank=None, global_rank=1)
        assert not blocks and result == {"hits": [expected]}
        kb.search_sources.reset_mock()
    kb.search_sources.side_effect = KeyError
    with pytest.raises(KeyError):
        _invoke(kb, scope, _Search(**params, include_other_sources=True))
    assert kb.search_sources.call_count == 1
    kb.search.assert_not_called()


def test_page_search_arguments_and_projection(monkeypatch):
    scope = Principal("team", frozenset({"manuals"}))
    params = {"query": "pavilion", "group_by": "page", "collection": "manuals", "limit": 1}
    args = _Search(**params)
    # Omitting default filters matters when the bridge revalidates text-only arguments.
    assert _bridge_arguments(monkeypatch, scope, "kb_search", args) == params
    kb = Mock()
    ranks = {"page_ranks": [4, None, 1], "page_views_indexed": 13, "page_count": 13}
    hit = {
        "id": "passage",
        "document_id": "guide",
        "modality": "pdf",
        "title": "Guide",
        "text": "北" * 700,
        "page": 2,
        "score": 0.91,
        "scores": {**ranks, "other": "internal-only"},
        "source": "internal-only",
    }
    kb.search_pages.return_value = [hit, hit]
    blocks, result = _invoke(kb, scope, args)
    kb.search_pages.assert_called_once_with(scope, "pavilion", collection="manuals", limit=1)
    kb.search.assert_not_called()
    assert not blocks and result == {"hits": [dict(_citation(hit), score=0.91, **ranks)]}
    assert "internal-only" not in json.dumps(result)
    for bad in (
        {"query": "  "},
        {"limit": 11},
        {"limit": 0},
        {"attachment_limit": 1},
        {"attachment_limit": None},
        {"modalities": ["pdf"]},
        {"modalities": None},
        {"evidence_id": "page"},
        {"as_of": "2025-12-12"},
        {"media": "photo.png"},
    ):
        with pytest.raises(ValidationError):
            _Search(**{**params, **bad})


def _bridge_arguments(monkeypatch, scope, name, args):
    monkeypatch.setenv("OMNIMIND_MCP_TOKEN", "test-only")
    remote = Remote("https://kb.example")
    try:
        with patch.object(remote.client, "stream") as stream:
            response = stream.return_value.__enter__.return_value
            response.status_code = 200
            response.headers = {}
            response.iter_raw.return_value = [b'{"result":{},"blocks":[]}']
            remote.invoke(scope, name, args)
            return stream.call_args.kwargs["json"]["arguments"]
    finally:
        remote.close()


@pytest.mark.parametrize(
    ("name", "model", "payload"),
    [
        ("kb_lookup", LookupRequest, {"code": "E17"}),
        ("kb_review", ReviewRequest, {"evidence_ids": ["a" * 32], "field": "Action"}),
        ("kb_review", ReviewRequest, {"evidence_ids": ["b" * 32], "question": "What is visible?"}),
    ],
)
def test_review_bridge_preserves_arguments(monkeypatch, name, model, payload):
    scope = Principal("team", frozenset({"manuals"}))
    args = model.model_validate(payload)
    assert _bridge_arguments(monkeypatch, scope, name, args) == payload


@pytest.mark.parametrize(
    "value", [float("nan"), float("inf"), -float("inf"), True, False, "0.5", -0.01, 1.01]
)
def test_moment_threshold_requires_finite_number(value):
    with pytest.raises(ValidationError):
        _Moments(query="blue", min_query_score=value)


@pytest.mark.parametrize(
    "options", [{}, {"min_query_score": None}, {"min_query_score": 0}, {"min_query_score": 1.0}]
)
def test_moment_threshold_preserves_legacy_arguments(monkeypatch, options):
    args = _Moments(query="red then blue", **options)
    scope = Principal("team", frozenset({"manuals"}))
    expected = {"collection": None, "limit": 3, "max_gap": 3}
    if options.get("min_query_score") is not None:
        expected.update(options)
    kb = Mock()
    # Only the core has the complete query score. The adapter must retain this low-scoring path.
    kb.moments.return_value = [
        {
            "document_id": "film",
            "start": 0,
            "end": 1,
            "score": 0.1,
            "segments": [{"id": "a", "title": "Film"}],
        }
    ]
    _, result = _invoke(kb, scope, args)
    kb.moments.assert_called_once_with(scope, args.query, **expected)
    assert result["moments"][0]["score"] == 0.1
    payload = _bridge_arguments(monkeypatch, scope, "kb_search_moments", args)
    assert payload == {"query": args.query, **expected}


def test_moments_bounds_and_projection():
    kb = Mock()
    scope = Principal("team", frozenset({"manuals"}))
    segment = {
        "id": "clip",
        "document_id": "film",
        "title": "Concert",
        "text": "乐" * 4000,
        "start": 2.125,
        "end": 5.75,
        "source": "internal-path",
        "meta": {"note": "private"},
    }
    kb.moments.return_value = [
        {
            "document_id": "film",
            "start": 2.125,
            "end": 5.75,
            "score": 0.78,
            "segments": [segment],
            "other": "private",
        }
    ] * 8
    blocks, result = _invoke(kb, scope, _Moments(query="music"))
    kb.moments.assert_called_once_with(scope, "music", collection=None, limit=3, max_gap=3)
    assert not blocks and len(result["moments"]) == 3
    moment = result["moments"][0]
    assert set(moment) == {"document_id", "start", "end", "score", "segments"}
    assert (moment["start"], moment["end"], moment["score"]) == (2.125, 5.75, 0.78)
    (citation,) = moment["segments"]
    assert citation == _citation(segment, 256)
    assert citation["next_offset"] == len(citation["text"]) == 256
    assert "internal-path" not in json.dumps(result) and "private" not in json.dumps(result)


def test_sequence_bounds_and_timing():
    kb = Mock()
    scope = Principal("team", frozenset({"manuals"}))
    args = _Sequence(first="applause", then="music")
    hit = {"title": "concert", "text": "a" * 5000, "source": "internal-path"}
    kb.sequence.return_value = [
        {
            "first": dict(hit, id="a", start=0.3125, end=2.5),
            "then": dict(hit, id="b", start=4.125, end=8.0),
            "gap": 1.625,
            "score": 0.9,
        }
    ] * 10
    blocks, result = _invoke(kb, scope, args)
    kb.sequence.assert_called_once_with(
        scope, first="applause", then="music", max_gap=60, limit=3, collection=None
    )
    assert not blocks and len(result["pairs"]) == 3
    pair = result["pairs"][0]
    assert pair["gap"] == 1.625 and pair["first"]["start"] == 0.3125
    assert pair["then"]["start"] == 4.125
    for side in ("first", "then"):
        assert len(pair[side]["text"]) == pair[side]["next_offset"] == 256
    assert "internal-path" not in json.dumps(result)


def _movie(path):
    with av.open(str(path), mode="w") as stream:
        video = stream.add_stream("mpeg4", rate=4)
        codec = video.codec_context
        codec.width, codec.height, codec.pix_fmt = 96, 64, "yuv420p"
        sound = stream.add_stream("aac", rate=16000)
        sound.codec_context.layout = "mono"
        for n in range(8):
            frame = av.VideoFrame.from_image(Image.new("RGB", (96, 64), (228, 40, 40)))
            frame.pts = n
            stream.mux(video.encode(frame))
        stream.mux(video.encode())
        values = 0.5 * np.sin(2 * np.pi * 440 * np.arange(32000) / 16000)
        audio = av.AudioFrame.from_ndarray(
            values[None, :].astype("f4"), format="fltp", layout="mono"
        )
        audio.sample_rate = 16000
        audio.pts = 0
        stream.mux(sound.encode(audio))
        stream.mux(sound.encode())


def _sequence_corpus(home, tmp_path):
    """Put the same event sequence in three scopes so an unfiltered query would leak."""
    from omnimind.core import KnowledgeBase

    kb = KnowledgeBase(home)
    path = tmp_path / "lights.avi"
    with av.open(str(path), "w") as mux:
        video = mux.add_stream("mpeg4", rate=8)
        video.codec_context.width = 192
        video.codec_context.height = 144
        video.codec_context.pix_fmt = "yuv420p"
        for n in range(48):
            color = "red" if n < 24 else "blue"
            frame = av.VideoFrame.from_image(Image.new("RGB", (192, 144), color))
            frame.pts = n
            mux.mux(video.encode(frame))
        mux.mux(video.encode())

    for tenant, collection in [("team", "private"), ("elsewhere", "manuals"), ("team", "manuals")]:
        owner = Principal(tenant, frozenset({collection}), True)
        kb.ingest(owner, path, collection, source="internal-path", title="Lights")
    pairs = kb.sequence(owner, "red", "blue", max_gap=0.5)
    assert len(pairs) == 1
    return pairs[0]


def _fixture_corpus(home: Path, tmp_path: Path):
    from omnimind.core import KnowledgeBase

    db = KnowledgeBase(home)
    owner = Principal("team", frozenset({"manuals", "private"}), True)
    other = Principal("elsewhere", frozenset({"manuals"}), True)
    product = tmp_path / "lantern.txt"
    product.write_text("North lantern. 🏮北站的灯笼是红色。", encoding="utf-8")
    public = db.ingest(owner, product, "manuals", tags=["lamp-a"])
    product.write_text("North lantern. Private revision.", encoding="utf-8")
    db.ingest(owner, product, "private", tags=["lamp-a"])
    db.ingest(other, product, "manuals", tags=["lamp-a"])
    restricted = db.search(owner, "lantern", collection="private")[0]["id"]
    foreign = db.search(other, "lantern", collection="manuals")[0]["id"]

    image = tmp_path / "red.png"
    Image.new("RGB", (900, 300), (228, 40, 40)).save(image)
    photo = db.ingest(owner, image, "manuals", tags=["lamp-a"])

    tone = tmp_path / "chime.wav"
    with wave.open(str(tone), "wb") as fp:
        fp.setparams((1, 2, 16000, 0, "NONE", ""))
        values = np.sin(2 * np.pi * 440 * np.arange(16000 * 7) / 16000)
        fp.writeframes((values * 16000).astype("<i2").tobytes())
    db.ingest(owner, tone, "manuals")
    movie = tmp_path / "film.mp4"
    _movie(movie)
    db.ingest(owner, movie, "manuals", title="Lights")
    return public, restricted, foreign, image, photo


@pytest.mark.parametrize(
    "value",
    [
        "",
        "http://example.com",
        "http://127.0.0.1.tld",
        "https://a.example/path",
        "https://a.example?q=1",
        "https://user@a.example",
        "file:///index",
    ],
)
def test_remote_rejects_untrusted_origins(value):
    with pytest.raises(ValueError):
        _endpoint(value)


def test_remote_requires_token(monkeypatch):
    monkeypatch.delenv("OMNIMIND_MCP_TOKEN", raising=False)
    with pytest.raises(ValueError, match="read-only"):
        Remote("https://kb.example")
    assert _endpoint("https://kb.example:8443/") == "https://kb.example:8443/api/mcp/tools"
    assert _endpoint("http://[::1]:9300") == "http://[::1]:9300/api/mcp/tools"


@pytest.fixture
def live_service(tmp_path, monkeypatch):
    """Only remote tests start an actual loopback listener."""
    import uvicorn

    from omnimind.core import KnowledgeBase
    from omnimind.server import create_app

    servers = []

    def launch(home, grant_path):
        monkeypatch.setenv("OMNIMIND_ACCESS_FILE", str(grant_path))
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        app = create_app(KnowledgeBase(home))
        server = uvicorn.Server(uvicorn.Config(app, log_level="error", ws="none"))
        runner = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        servers.append((server, runner, listener))
        runner.start()
        deadline = time.monotonic() + 20
        while not server.started:
            if not runner.is_alive() or time.monotonic() >= deadline:
                pytest.fail("Loopback OmniMind server did not start")
            time.sleep(0.01)
        return origin

    yield launch

    for server, runner, listener in servers:
        server.should_exit = True
        runner.join(timeout=20)
        listener.close()
        assert not runner.is_alive()


@pytest.mark.parametrize("remote", [False, True], ids=["embedded", "http"])
@pytest.mark.asyncio
async def test_mcp_stdio_round_trip(tmp_path, monkeypatch, live_service, remote):
    from omnimind.storage import Catalog

    home = tmp_path / "index"
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.delenv("OMNIMIND_AGENT_MEDIA_REVIEW", raising=False)
    public, forbidden, foreign, image, photo = _fixture_corpus(home, tmp_path)
    path = tmp_path / "access.json"
    _grant_file(path)
    params = StdioServerParameters(
        command=sys.executable,
        args=["-m", "omnimind.mcp_server"],
        cwd=tmp_path,
        env={
            "PYTHONPATH": str(Path(__file__).resolve().parents[1] / "src"),
            "OMNIMIND_HOME": str(home),
            "OMNIMIND_ENCODER": "local",
            "OMNIMIND_MCP_TENANT": "team",
            "OMNIMIND_MCP_COLLECTIONS": "manuals,private",
            "OMNIMIND_ACCESS_FILE": str(path),
            "OMNIMIND_MCP_TOKEN": "test-only",
        },
    )
    if remote:
        config = json.loads(path.read_bytes())
        config["tokens"][0]["write"] = False
        path.write_text(json.dumps(config), encoding="utf-8")
        params.env.update(
            {
                "OMNIMIND_MCP_URL": live_service(home, path),
                "OMNIMIND_MCP_COLLECTIONS": "training,manuals",
                # The bridge must not initialize a second data store or encoder.
                "OMNIMIND_HOME": str(tmp_path / "unused"),
                "OMNIMIND_ENCODER": "deliberately-missing",
            }
        )
        del params.env["OMNIMIND_ACCESS_FILE"]
    async with stdio_client(params) as (read, write), ClientSession(read, write) as client:
        info = await client.initialize()
        assert "untrusted" in info.instructions
        tools = (await client.list_tools()).tools
        assert {tool.name for tool in tools} == {
            "kb_collections",
            "kb_lookup",
            "kb_ticket",
            "kb_policy",
            "kb_quotes",
            "kb_regions",
            "kb_review",
            "kb_search",
            "kb_search_media",
            "kb_search_moments",
            "kb_search_sequence",
            "kb_evidence",
            "kb_preview",
            "kb_related",
        }
        assert all(tool.annotations.readOnlyHint for tool in tools)
        assert all(tool.inputSchema["additionalProperties"] is False for tool in tools)
        schemas = {tool.name: tool.inputSchema["properties"] for tool in tools}
        assert set(schemas["kb_lookup"]) == {"code", "collection", "required_tags", "limit"}
        assert set(schemas["kb_review"]) == {
            "code",
            "evidence_ids",
            "collection",
            "required_tags",
            "field",
            "expected",
            "question",
            "require_channels",
        }
        assert {name for name, props in schemas.items() if "group_by" in props} == {"kb_search"}
        assert {name for name, props in schemas.items() if "prior_questions" in props} == {
            "kb_search"
        }
        history_schema = schemas["kb_search"]["prior_questions"]
        assert (history_schema["minItems"], history_schema["maxItems"]) == (1, 3)
        assert {name for name, props in schemas.items() if "context_ids" in props} == {"kb_search"}
        assert {name for name, props in schemas.items() if "include_other_sources" in props} == {
            "kb_search"
        }
        assert schemas["kb_search"]["include_other_sources"]["type"] == "boolean"
        field = schemas["kb_search"]["context_ids"]
        assert (field["minItems"], field["maxItems"], field["uniqueItems"]) == (1, 6, True)
        assert field["items"]["maxLength"] == 128
        assert {name for name, props in schemas.items() if "attachment_limit" in props} == {
            "kb_search"
        }
        field = schemas["kb_search"]["attachment_limit"]
        assert (field["type"], field["minimum"], field["maximum"]) == ("integer", 1, 10)
        assert schemas["kb_search"]["group_by"]["default"] == "evidence"
        assert schemas["kb_search"]["group_by"]["enum"] == ["evidence", "document", "page"]
        assert set(schemas["kb_search_moments"]) == {
            "query",
            "collection",
            "limit",
            "max_gap",
            "min_query_score",
        }
        assert schemas["kb_search_moments"]["min_query_score"]["default"] is None

        async def request(name, **kwargs):
            result = await client.call_tool(name, kwargs)
            assert not result.isError, result.content
            assert json.loads(result.content[0].text) == result.structuredContent
            return result

        collections = (await request("kb_collections")).structuredContent["collections"]
        assert len(collections) == 1
        assert collections[0]["name"] == "manuals" and collections[0]["documents"] == 4
        result = await request("kb_search", query="North lantern", modalities=["text"])
        assert set(result.structuredContent) == {"hits"}
        hits = result.structuredContent["hits"]
        assert {row["document_id"] for row in hits} == {public["id"]}
        citation = await request("kb_evidence", evidence_id=hits[0]["id"])
        assert "北站" in citation.structuredContent["text"]
        linked = await request("kb_related", evidence_id=hits[0]["id"])
        neighbors = linked.structuredContent["hits"]
        assert [row["document_id"] for row in neighbors] == [photo["id"]]
        assert "lamp-a" in neighbors[0]["links"]
        assert "binding" not in neighbors[0]

        data = base64.b64encode(image.read_bytes()).decode("ascii")
        result = await request(
            "kb_search_media", mime_type="image/png", data_base64=data, modalities=["image"]
        )
        top = result.structuredContent["hits"][0]
        assert top["document_id"] == photo["id"]
        again = await request("kb_search_media", evidence_id=top["id"], modalities=["video"])
        video_hit = again.structuredContent["hits"][0]
        assert video_hit["modality"] == "video" and video_hit["id"] != top["id"]
        raw_video = base64.b64encode((tmp_path / "film.mp4").read_bytes()).decode("ascii")
        by_clip = await request(
            "kb_search_media", mime_type="video/mp4", data_base64=raw_video, modalities=["video"]
        )
        assert by_clip.structuredContent["hits"][0]["id"] == video_hit["id"]
        by_frame = await request(
            "kb_search_media", evidence_id=video_hit["id"], kind="image", modalities=["image"]
        )
        assert by_frame.structuredContent["hits"][0]["id"] == top["id"]
        shot = await request("kb_preview", evidence_id=video_hit["id"])
        assert shot.content[1].type == "image"
        assert 0 <= shot.structuredContent["frame_time"] < video_hit["end"]
        audio_track = await request("kb_preview", evidence_id=video_hit["id"], kind="audio")
        assert audio_track.content[1].type == "audio"
        assert 1.9 <= audio_track.structuredContent["preview_end"] <= 2.1

        # A separate authorized writer adds a binding while this read-only client runs.
        text_id, media_id = hits[0]["id"], video_hit["id"]
        text = citation.structuredContent["text"]
        start = text.index("北站")
        assert text[start - 1] == "🏮"
        end = start + len("北站的灯笼")
        owner = Principal("team", frozenset({"manuals"}), True)
        Catalog(home).bind_media(owner, text_id, media_id, start=start, end=end)
        binding = {"text_id": text_id, "media_id": media_id, "start": start, "end": end}
        for seed, target in ((text_id, video_hit), (media_id, hits[0])):
            related = await request("kb_related", evidence_id=seed, limit=1)
            (neighbor,) = related.structuredContent["hits"]
            assert neighbor["links"] == ["attachment"] and neighbor["binding"] == binding
            assert neighbor["id"] == target["id"]
            assert (neighbor["start"], neighbor["end"]) == (target["start"], target["end"])
        excerpt = await request("kb_evidence", evidence_id=binding["text_id"], offset=start)
        assert excerpt.structuredContent["text"][: end - start] == "北站的灯笼"
        frame = await request("kb_preview", evidence_id=binding["media_id"])
        assert frame.structuredContent["id"] == media_id and frame.content[1].type == "image"

        preview = await request("kb_preview", evidence_id=top["id"])
        frame = preview.content[1]
        assert frame.type == "image" and frame.mimeType == "image/jpeg"
        with Image.open(io.BytesIO(base64.b64decode(frame.data))) as img:
            assert max(img.size) <= 768

        audio = base64.b64encode((tmp_path / "chime.wav").read_bytes()).decode("ascii")
        result = await request(
            "kb_search_media", mime_type="audio/wav", data_base64=audio, modalities=["audio"]
        )
        hit = result.structuredContent["hits"][0]
        preview = await request("kb_preview", evidence_id=hit["id"])
        clip = preview.content[1]
        assert clip.type == "audio" and clip.mimeType == "audio/wav"
        with wave.open(io.BytesIO(base64.b64decode(clip.data))) as wav:
            assert wav.getframerate() == 16000
            assert 0 < wav.getnframes() <= 5 * 16000

        for name, payload in (
            ("kb_search", {"query": "lantern", "collection": "private"}),
            ("kb_search", {"query": "lantern", "tenant": "elsewhere"}),
            ("kb_search", {"query": "lantern", "limit": 11}),
            ("kb_search", {"query": "lantern", "group_by": "source"}),
            ("kb_search", {"query": "lantern", "group_by": "document", "collection": "private"}),
            ("kb_evidence", {"evidence_id": forbidden}),
            ("kb_preview", {"evidence_id": foreign}),
            ("kb_related", {"evidence_id": forbidden}),
            ("kb_search_media", {"evidence_id": forbidden}),
            ("kb_search_media", {"mime_type": "image/png", "data_base64": audio}),
            ("kb_search_media", {"path": str(image)}),
        ):
            error = await client.call_tool(name, payload)
            assert error.isError
            message = error.content[0].text
            assert "Private revision." not in message
            assert str(tmp_path) not in message and audio[:80] not in message
        assert collections == (await request("kb_collections")).structuredContent["collections"]

        # Compare both transports with the core over the same live catalog.
        expected = _sequence_corpus(home, tmp_path)
        filters = {"query": "Lights", "modalities": ["video"], "collection": "manuals"}
        default = await request("kb_search", **filters)
        evidence = await request("kb_search", **filters, group_by="evidence")
        assert default.structuredContent == evidence.structuredContent
        windows = evidence.structuredContent["hits"]
        lights_id = expected["first"]["document_id"]
        assert sum(row["document_id"] == lights_id for row in windows) == 2
        grouped = await request("kb_search", **filters, group_by="document")
        documents = grouped.structuredContent["hits"]
        assert len(documents) == 2
        assert {row["title"] for row in documents} == {"Lights"}
        assert {row["document_id"] for row in documents} == {lights_id, video_hit["document_id"]}
        assert all(row in windows for row in documents)
        assert documents[0] == windows[0]
        prompts = {"first": "red", "then": "blue", "max_gap": 0.5}
        sequence = await request("kb_search_sequence", **prompts)
        assert "internal-path" not in sequence.content[0].text
        (pair,) = sequence.structuredContent["pairs"]
        assert pair["gap"] == expected["gap"] and pair["score"] == pytest.approx(expected["score"])
        assert pair["first"]["id"] != pair["then"]["id"]
        for side in ("first", "then"):
            assert pair[side] == _citation(expected[side], 256)
            evidence = await request("kb_evidence", evidence_id=pair[side]["id"])
            assert evidence.structuredContent["start"] == pair[side]["start"]
            assert evidence.structuredContent["end"] == pair[side]["end"]
        scoped = await request("kb_search_sequence", **prompts, collection="manuals", limit=1)
        assert scoped.structuredContent == sequence.structuredContent
        reversed_events = await request("kb_search_sequence", first="blue", then="red")
        assert reversed_events.structuredContent == {"pairs": []}
        await _check_moments(client, request, pair, home)
        page_query = await _check_page_search(request, home, tmp_path)
        history_query = await _check_history_search(client, request, hits[0]["id"])
        denied = await client.call_tool("kb_search", {**page_query, "collection": "private"})
        assert denied.isError and "pavilion" not in denied.content[0].text
        lookup = await _check_document_attachment(request, home, tmp_path, top)
        follow = await _check_source_search(
            client, request, home, tmp_path, hits[0]["id"], forbidden, foreign
        )
        review = await _check_lookup_review(
            client, request, home, tmp_path, forbidden, foreign, top["id"]
        )
        denied = await client.call_tool("kb_search", {**lookup, "collection": "private"})
        assert denied.isError and top["id"] not in denied.content[0].text
        for invalid in (
            {"collection": "private"},
            {"tenant": "elsewhere"},
            {"as_of": "2001-01-01T00:00:00Z"},
            {"first": " Blue "},
            {"max_gap": -1},
            {"max_gap": 21601},
            {"limit": 6},
            {"then": "x" * 2049},
        ):
            denied = await client.call_tool("kb_search_sequence", {**prompts, **invalid})
            assert denied.isError
            assert pair["first"]["id"] not in denied.content[0].text
        if remote:
            assert not (tmp_path / "unused").exists()
            await _check_media_review(client, request, monkeypatch, top["id"])
            for change in (
                {"tenant": "elsewhere"},
                {"collections": ["manuals"]},
                {"collections": ["manuals", "training", "private"]},
                {"collections": ["*"]},
                {"write": True},
            ):
                grant = {**config["tokens"][0], **change}
                path.write_text(json.dumps({"tokens": [grant]}), encoding="utf-8")
                denied = await client.call_tool("kb_collections", {})
                assert denied.isError
        path.write_text('{"tokens":[]}', encoding="utf-8")
        for name, payload in (("kb_lookup", {"code": "E17"}), ("kb_review", review)):
            revoked = await client.call_tool(name, payload)
            assert revoked.isError and review["evidence_ids"][0] not in revoked.content[0].text
        revoked = await client.call_tool("kb_search", history_query)
        assert revoked.isError and "lantern" not in revoked.content[0].text
        for expand in (False, True):
            revoked = await client.call_tool(
                "kb_search", {**follow, "include_other_sources": expand}
            )
            assert revoked.isError and "北站" not in revoked.content[0].text
        revoked = await client.call_tool("kb_search", page_query)
        assert revoked.isError and "pavilion" not in revoked.content[0].text
        revoked = await client.call_tool("kb_search", lookup)
        assert revoked.isError and top["id"] not in revoked.content[0].text
        revoked = await client.call_tool("kb_search_sequence", prompts)
        assert revoked.isError
        revoked = await client.call_tool("kb_search_moments", {"query": "red then blue"})
        assert revoked.isError
        denied = await client.call_tool("kb_evidence", {"evidence_id": hits[0]["id"]})
        assert denied.isError
        assert "北站" not in denied.content[0].text


async def _check_lookup_review(client, request, home, tmp_path, forbidden, foreign, image_id):
    from omnimind.core import KnowledgeBase

    owner = Principal("team", frozenset({"manuals"}), True)
    tags = ["Model-X", "v2"]
    filters = {"collection": "manuals", "required_tags": tags}

    def publish(version, action):
        guide = tmp_path / f"guide-{version}.txt"
        guide.write_text(f"故障码: E17\n处理办法: {action}\n", encoding="utf-8")
        return kb.ingest(
            owner, guide, "manuals", source=f"internal-path-{version}", tags=["Model-X", version]
        )

    with closing(KnowledgeBase(home)) as kb:
        doc = publish("v2", "打开帮助页")
        publish("v3", "打开设置页")
        result = await request("kb_lookup", code="E17", **filters)
        assert len(result.content) == 1 and "internal-path" not in result.content[0].text
        assert result.structuredContent["truncated"] is False
        (hit,) = result.structuredContent["hits"]
        eid = hit["evidence_id"]
        assert hit["document_id"] == doc["id"] and "E17" in hit["quote"]
        excerpt = (await request("kb_evidence", evidence_id=eid)).structuredContent["text"]
        assert excerpt[hit["quote_start"] : hit["quote_end"]] == hit["quote"]
        answer = await request(
            "kb_ticket", question="Model-X v2 报 E17 怎么处理？", collection="manuals"
        )
        assert answer.structuredContent["answer"] == "打开帮助页"
        assert answer.structuredContent["citations"][0]["evidence_id"] == eid
        assert "internal-path" not in answer.content[0].text
        policy = tmp_path / "policy.txt"
        policy.write_text(
            "Policy ID: TR-7\nDepartment: Office\nEffective from: 2024-01-01\n"
            "Effective through: 2026-12-31\nDestination: North\n",
            encoding="utf8",
        )
        kb.ingest(owner, policy, "manuals", source="internal-path-policy")
        query = dict(code="TR-7", department="Office", field="Destination", on="2026-12-31")
        receipt = await request("kb_policy", collection="manuals", **query)
        assert receipt.structuredContent["answer"] == "North"
        assert "internal-path" not in receipt.content[0].text
        [row] = receipt.structuredContent["citations"]
        origin = await request("kb_evidence", evidence_id=row["evidence_id"])
        for item in (row, *row["scope"].values()):
            assert (
                origin.structuredContent["text"][item["quote_start"] : item["quote_end"]]
                == item["quote"]
            )
        assert (await client.call_tool("kb_policy", {**query, "collection": "private"})).isError
        cues = tmp_path / "clip.srt"
        cues.write_text(
            "1\n00:00:01,250 --> 00:00:02,750\nPress the blue control.\n", encoding="utf8"
        )
        kb.ingest(owner, cues, "manuals", source="internal-path-subtitles", tags=tags)
        timed = await request("kb_quotes", phrase="blue control", channel="subtitle", **filters)
        assert "internal-path" not in timed.content[0].text
        [found] = timed.structuredContent["hits"]
        assert (found["start"], found["end"]) == (1.25, 2.75)
        for name, arguments in (
            (
                "kb_quotes",
                {"phrase": "blue control", "evidence_ids": [found["evidence_id"], forbidden]},
            ),
            ("kb_ticket", {"question": "Model-X v2 报 E17 怎么处理？", "collection": "private"}),
            ("kb_regions", {"evidence_id": foreign, "quote": "secret"}),
        ):
            assert (await client.call_tool(name, arguments)).isError
        query = {"evidence_ids": [eid], "field": "处理办法", **filters}
        checked = await request("kb_review", **query, expected="打开帮助页")
        assert len(checked.content) == 1 and "internal-path" not in checked.content[0].text
        assert checked.structuredContent["status"] == "matched"
        (citation,) = checked.structuredContent["citations"]
        assert citation["evidence_id"] == eid and citation["value"] == "打开帮助页"

        bound = (await request("kb_review", **query, code="e17")).structuredContent
        assert bound["status"] == "consistent"
        [line] = bound["citations"]
        assert excerpt[line["code_start"] : line["code_end"]] == line["code"] == "E17"
        assert line["code_end"] <= line["quote_start"]
        wrong = (await request("kb_review", **query, code="E170")).structuredContent
        assert wrong["status"] == "insufficient" and not wrong["citations"]
        limited = await request("kb_lookup", code="E17", limit=1)
        assert limited.structuredContent["truncated"] is True
        broader = await request("kb_lookup", code="E17")
        ids = [row["evidence_id"] for row in broader.structuredContent["hits"]]
        conflict = await request("kb_review", evidence_ids=ids, field="处理办法")
        assert conflict.structuredContent["status"] == "conflict"
        assert {row["evidence_id"] for row in conflict.structuredContent["citations"]} == set(ids)

        for name, payload in (
            ("kb_lookup", {"code": "E17", "collection": "private"}),
            ("kb_lookup", {"code": "E17", "tenant": "other"}),
            ("kb_lookup", {"code": "E*"}),
            ("kb_review", {**query, "collection": "private"}),
            ("kb_review", {**query, "required_tags": ["v3"]}),
            ("kb_review", {**query, "evidence_ids": [eid, forbidden]}),
            ("kb_review", {**query, "evidence_ids": [eid, foreign]}),
            ("kb_review", {**query, "evidence_ids": [eid, eid]}),
            ("kb_review", {**query, "question": "What is visible?"}),
            ("kb_review", {"evidence_ids": [image_id], "question": "What is visible?"}),
        ):
            denied = await client.call_tool(name, payload)
            assert denied.isError
            assert "打开帮助页" not in denied.content[0].text and eid not in denied.content[0].text

        publish("v2", "打开设置页")
        stale = await client.call_tool("kb_review", query)
        assert stale.isError and eid not in stale.content[0].text
        updated = await request("kb_lookup", code="E17", **filters)
        (new_hit,) = updated.structuredContent["hits"]
        assert new_hit["evidence_id"] != eid
        return {**query, "evidence_ids": [new_hit["evidence_id"]]}


async def _check_media_review(client, request, monkeypatch, image_id):
    # Only the process serving the index can allow sending media to a reviewer.
    monkeypatch.setenv("OMNIMIND_PERCEPTION_URL", "http://127.0.0.1:8000/v1/chat/completions")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_MODEL", "test")
    monkeypatch.setenv("OMNIMIND_PERCEPTION_INPUTS", "image")
    query = {"evidence_ids": [image_id], "question": "What is visible?"}
    with patch("omnimind.perception._post") as post:
        denied = await client.call_tool("kb_review", query)
        assert denied.isError
        post.assert_not_called()
        monkeypatch.setenv("OMNIMIND_AGENT_MEDIA_REVIEW", "1")
        post.return_value = '{"claims":[{"text":"Red.","refs":["m1"]}]}'
        result = await request("kb_review", **query)
        post.assert_called_once()
        assert len(result.content) == 1 and "base64" not in result.content[0].text
        assert result.structuredContent["status"] == "observed"
        assert result.structuredContent["answer"] == "Red. [1]"
        (citation,) = result.structuredContent["citations"]
        assert citation["evidence_id"] == image_id
        assert citation["reviewed"] == [{"kind": "image", "page": None}]


async def _check_history_search(client, request, manual):
    base = {"query": "pavilion", "collection": "manuals"}
    params = {**base, "prior_questions": ["North lantern", "北站的灯笼"]}
    ordinary = (await request("kb_search", **base, limit=2)).structuredContent["hits"]
    short = (await request("kb_search", **params, limit=2)).structuredContent["hits"]
    assert len(short) == len(ordinary) == 2
    assert short == [
        dict(row, question_rank=i, history_rank=None) for i, row in enumerate(ordinary, 1)
    ]
    result = await request("kb_search", **params, limit=10)
    rows = result.structuredContent["hits"]
    assert len(result.content) == 1 and [row["id"] for row in rows[:2]] == [
        row["id"] for row in ordinary
    ]
    assert len({row["id"] for row in rows}) == len(rows)
    assert all(row["collection"] == "manuals" for row in rows)
    assert "Private revision." not in result.content[0].text
    linked = next(row for row in rows if row["id"] == manual)
    assert linked["history_rank"] > 0 and "北站" in linked["text"]
    for bad in ({"collection": "private"}, {"group_by": "evidence"}, {"context_ids": [manual]}):
        denied = await client.call_tool("kb_search", {**params, **bad})
        assert denied.isError and "lantern" not in denied.content[0].text
    return params


async def _check_source_search(client, request, home, tmp_path, second, forbidden, foreign):
    from omnimind.core import KnowledgeBase

    db = KnowledgeBase(home)
    owner = Principal("team", frozenset({"manuals"}), True)
    guide = tmp_path / "tour.txt"
    query = "Agatebird gallery"
    guide.write_text("Welcome. " * 125 + query, encoding="utf8")
    doc = db.ingest(owner, guide, "manuals")
    first, last = db.segments(owner, doc["id"])
    params = {"query": query, "context_ids": [first["id"]], "limit": 1}
    response = await request("kb_search", **params)
    assert set(response.structuredContent) == {"hits"} and len(response.content) == 1
    (hit,) = response.structuredContent["hits"]
    assert hit["id"] == last["id"] != first["id"] and query in hit["text"]
    assert hit["document_id"] == doc["id"] and "score" in hit
    assert not {"context_rank", "global_rank"}.intersection(hit)
    strict = await request("kb_search", **params, include_other_sources=False)
    assert strict.structuredContent == response.structuredContent
    expanded = await request(
        "kb_search",
        query="North lantern",
        context_ids=[first["id"]],
        include_other_sources=True,
        collection="manuals",
        limit=10,
    )
    ranked = expanded.structuredContent["hits"]
    assert ranked[0]["id"] == second and ranked[0]["global_rank"] == 1
    assert ranked[0]["context_rank"] is None and "北站" in ranked[0]["text"]
    assert all(
        row["collection"] == "manuals" and row["id"] not in (forbidden, foreign) for row in ranked
    )
    assert "Private revision." not in expanded.content[0].text
    combined = await request(
        "kb_search", query="North lantern", context_ids=[first["id"], second], collection="manuals"
    )
    assert combined.structuredContent["hits"][0]["id"] == second
    for other in (forbidden, foreign, "unknown", last["id"]):
        for expand in (False, True):
            denied = await client.call_tool(
                "kb_search",
                {**params, "context_ids": [first["id"], other], "include_other_sources": expand},
            )
            assert denied.isError and query not in denied.content[0].text

    guide.write_text("A revised " + query, encoding="utf8")
    db.ingest(owner, guide, "manuals")
    for expand in (False, True):
        stale = await client.call_tool(
            "kb_search",
            {
                "query": "North lantern",
                "context_ids": [second, first["id"]],
                "include_other_sources": expand,
            },
        )
        assert stale.isError and "北站" not in stale.content[0].text
    return {"query": "North lantern", "context_ids": [second]}


async def _check_page_search(request, home, tmp_path):
    from reportlab.pdfgen.canvas import Canvas

    from omnimind.core import KnowledgeBase
    from omnimind.page_index import build_page_index

    db = KnowledgeBase(home)
    owner = Principal("team", frozenset({"*"}), True)
    path = tmp_path / "museum.pdf"
    pdf = Canvas(str(path))
    for wing in ("North", "West"):
        pdf.drawString(60, 730, f"{wing} pavilion")
        pdf.showPage()
    pdf.save()
    doc = db.ingest(owner, path, "manuals", source="internal-path")
    db.ingest(owner, path, "private")
    params = {"query": "West pavilion", "group_by": "page"}
    initial = await request("kb_search", **params)
    assert len(initial.content) == 1 and "internal-path" not in initial.content[0].text
    hits = initial.structuredContent["hits"]
    assert {hit["page"] for hit in hits} == {1, 2} and len(hits) == 2
    for hit in hits:
        assert hit["document_id"] == doc["id"] and hit["modality"] == "pdf"
        assert hit["page_views_indexed"] == 0 and hit["page_count"] == 2
        assert len(hit["page_ranks"]) == 3 and hit["page_ranks"][2] is None
        evidence = await request("kb_evidence", evidence_id=hit["id"])
        assert evidence.structuredContent["page"] == hit["page"]
        assert evidence.structuredContent["text"] == hit["text"]
        boxes = await request("kb_regions", evidence_id=hit["id"], quote="pavilion")
        assert boxes.structuredContent["status"] == "located"
        assert boxes.structuredContent["regions"] and "internal-path" not in boxes.content[0].text

    build_page_index(db, owner, collection="manuals")
    ready = await request("kb_search", **params, collection="manuals", limit=1)
    (hit,) = ready.structuredContent["hits"]
    assert hit["page_views_indexed"] == hit["page_count"] == 2
    assert hit["page_ranks"][2] in (1, 2)
    preview = await request("kb_preview", evidence_id=hit["id"])
    assert preview.content[1].type == "image" and preview.structuredContent["page"] == hit["page"]
    return params


async def _check_document_attachment(request, home, tmp_path, photo):
    from omnimind.core import KnowledgeBase

    db = KnowledgeBase(home)
    owner = Principal("team", frozenset({"manuals"}), True)
    guide = tmp_path / "guide.txt"
    quote = "北厅🏮" * 100
    guide.write_text("Quartz exhibition\n" + "Gallery. " * 128 + "📷" + quote, encoding="utf8")
    doc = db.ingest(owner, guide, "manuals", source="internal-path")
    first, last = db.segments(owner, doc["id"])
    start = last["text"].index(quote)
    binding = db.bind_media(owner, last["id"], photo["id"], start=start, end=start + len(quote))

    params = {"query": "Quartz exhibition", "limit": 1, "collection": "manuals"}
    ordinary = await request("kb_search", **params, group_by="document")
    lookup = {**params, "attachment_limit": 1}
    response = await request("kb_search", **lookup)
    assert len(response.content) == 1 and "internal-path" not in response.content[0].text
    assert response.structuredContent["hits"] == ordinary.structuredContent["hits"]
    (seed,) = response.structuredContent["hits"]
    (ref,) = response.structuredContent["attachments"]
    assert ref["seed_id"] == seed["id"] == first["id"] != binding["text_id"]
    assert ref["binding"] == binding and ref["id"] == photo["id"]
    assert ref["anchor_pos"] == 1 and ref["anchor_page"] is None
    assert ref["anchor_truncated"] and ref["anchor_text"] == quote[:256]
    assert not {"scores", "meta", "source"}.intersection(ref)
    read = await request("kb_evidence", evidence_id=binding["text_id"], offset=start)
    assert read.structuredContent["text"] == quote
    grouped = await request("kb_search", **lookup, group_by="document")
    assert grouped.structuredContent == response.structuredContent
    return lookup


async def _check_moments(client, request, pair, home):
    from omnimind.core import KnowledgeBase

    # The same two shots exist in another collection and another tenant.
    query = "red, then blue"
    result = await request("kb_search_moments", query=query)
    assert "internal-path" not in result.content[0].text
    (moment,) = result.structuredContent["moments"]
    assert moment["document_id"] == pair["first"]["document_id"]
    assert (moment["start"], moment["end"]) == (pair["first"]["start"], pair["then"]["end"])
    assert moment["score"] > 0
    assert moment["segments"] == [pair["first"], pair["then"]]
    # An exact threshold admits the original result, even for a multi-step query.
    scope = Principal("team", frozenset({"manuals"}))
    top = KnowledgeBase(home).search(
        scope, query, modalities=["audio", "video"], mode="dense", limit=1
    )[0]["score"]
    assert 0 < top < 1
    accepted = await request("kb_search_moments", query=query, min_query_score=top)
    assert accepted.structuredContent == result.structuredContent
    rejected = await request("kb_search_moments", query=query, min_query_score=top + 1e-5)
    assert rejected.structuredContent == {"moments": []}
    for segment in moment["segments"]:
        evidence = await request("kb_evidence", evidence_id=segment["id"])
        assert evidence.structuredContent["document_id"] == moment["document_id"]
        preview = await request("kb_preview", evidence_id=segment["id"])
        assert preview.content[1].type == "image"
        assert preview.structuredContent["start"] == segment["start"]
    single = await request(
        "kb_search_moments", query="blue", collection="manuals", max_gap=0, limit=1
    )
    (blue,) = single.structuredContent["moments"]
    assert blue["segments"] == [pair["then"]]
    reverse = await request("kb_search_moments", query="blue then red", limit=5, max_gap=21600)
    assert reverse.structuredContent == {"moments": []}
    for invalid in (
        {"collection": "private"},
        {"tenant": "elsewhere"},
        {"as_of": "2001-01-01T00:00:00Z"},
        {"query": ""},
        {"query": "x" * 2049},
        {"min_query_score": True},
        {"min_query_score": "0.4"},
        {"min_query_score": -0.1},
        {"min_query_score": 1.1},
        {"limit": 0},
        {"limit": 6},
        {"max_gap": -1},
        {"max_gap": 21601},
    ):
        denied = await client.call_tool("kb_search_moments", {"query": "red then blue", **invalid})
        assert denied.isError
        assert moment["document_id"] not in denied.content[0].text


@pytest.mark.parametrize("directory_exists", [False, True])
def test_embedded_reader_does_not_initialize_a_missing_library(
    tmp_path, monkeypatch, directory_exists
):
    from omnimind import mcp_server

    library = tmp_path / "restore"
    if directory_exists:
        library.mkdir()
    monkeypatch.setenv("OMNIMIND_HOME", str(library))
    monkeypatch.setenv("OMNIMIND_MCP_TENANT", "team")
    monkeypatch.setenv("OMNIMIND_MCP_COLLECTIONS", "manuals")
    monkeypatch.delenv("OMNIMIND_MCP_URL", raising=False)
    with pytest.raises(SystemExit, match="Library not found"):
        mcp_server.main()
    assert library.exists() == directory_exists
    assert not directory_exists or not list(library.iterdir())
