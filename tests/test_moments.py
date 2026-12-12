"""Short temporal paths retain exact source IDs and contiguous evidence bounds."""

import httpx
import pytest

from omnimind.core import KnowledgeBase
from omnimind.moments import align, split_events
from omnimind.server import create_app
from omnimind.types import Principal


@pytest.mark.parametrize(
    ("query", "events"),
    [
        ("red next to blue", ["red next to blue"]),
        ("red, then the view cuts to blue", ["red", "blue"]),
        ("red and blue", ["red and blue"]),
        ("After green, red and then blue.", ["green", "red", "blue"]),
        ("red, then blue, followed by green", ["red", "blue", "green"]),
        ("先看到闪电，然后听到雷声", ["看到闪电", "听到雷声"]),
        ("白色汽车经过之后，卡车停下，随后司机下车", ["白色汽车经过", "卡车停下", "司机下车"]),
        ("red then red", ["red then red"]),
    ],
)
def test_event_grammar(query, events):
    assert split_events(query) == events


def _window(i, score=0.8, doc="main"):
    return dict(document_id=doc, id=f"{doc}-{i}", start=i, end=i + 1, pos=i, score=score)


def test_time_paths_are_distinct_and_do_not_cross_revisions():
    first = [_window(0), _window(0, 1, "old")]
    second = [_window(1)]
    last = [_window(3), _window(4)]
    assert not align([first, second, last], 10, 0.99)
    matches = align([first, second, last], 10, 1)
    assert len(matches) == 1
    entry = matches[0]
    assert (entry["start"], entry["end"]) == (0, 4)
    assert [s["id"] for s in entry["segments"]] == ["main-0", "main-1", "main-3"]
    assert not align([last, second, first], 10, 6)
    assert not align([[first[0], second[0]], [first[0], second[0]]], 5, 3)
    assert not align([first, [_window(4)]], 10, 10)


@pytest.mark.asyncio
async def test_moment_http_and_scope(tmp_path, monkeypatch):
    from benchmarks.synthetic import _video

    for name in ("TENANT", "ACCESS_FILE", "AUDIO_MODE"):
        monkeypatch.delenv("OMNIMIND_" + name, raising=False)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    kb = KnowledgeBase(tmp_path / "lib")
    owner = Principal("local", frozenset({"open"}), True)
    path = tmp_path / "red.avi"
    _video(path, 0)
    kb.ingest(owner, path, "open")
    query = "red circle"
    expected = kb.search(owner, query, modalities=["audio", "video"], mode="dense", limit=5)
    assert expected
    matches = kb.moments(owner, query)
    assert [r["segments"][0]["id"] for r in matches] == [h["id"] for h in expected]
    assert not kb.moments(Principal("elsewhere", owner.collections), query)
    with pytest.raises(PermissionError):
        kb.moments(owner, query, collection="other")
    with pytest.raises(ValueError):
        kb.moments(owner, query, max_gap=float("nan"))
    transport = httpx.ASGITransport(app=create_app(kb), client=("127.0.0.1", 431))
    async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1/api/") as api:
        result = await api.post("search/moments", json={"query": query})
        assert result.raise_for_status().json() == matches
        assert (
            await api.post("search/moments", json={"query": query, "max_gap": -1})
        ).status_code == 422
