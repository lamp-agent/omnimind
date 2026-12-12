"""Direct text-to-media links on immutable, authorized evidence windows."""

from __future__ import annotations

import wave
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager

import av
import numpy as np
import pytest
from PIL import Image
from reportlab.pdfgen.canvas import Canvas

from omnimind.core import KnowledgeBase
from omnimind.storage import Catalog
from omnimind.types import Principal

OWNER = Principal("museum", frozenset({"*"}), True)
READER = Principal("museum", frozenset({"hall"}))
OTHER = Principal("archive", frozenset({"hall"}), True)
BODY = "A📷 北厅 blue"


@pytest.fixture
def kb(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    return KnowledgeBase(tmp_path / "library")


def _ingest(kb, path, who=OWNER, collection="hall", **kwargs):
    doc = kb.ingest(who, path, collection, **kwargs)
    return kb.segments(who, doc["id"])


def _pair(kb, root, who=OWNER, collection="hall", **kwargs):
    text = root / "label.txt"
    text.write_text(BODY, encoding="utf8")
    photo = root / "photo.png"
    Image.new("RGB", (64, 64), "blue").save(photo)
    (a,) = _ingest(kb, text, who, collection, **kwargs)
    (b,) = _ingest(kb, photo, who, collection, **kwargs)
    return a["id"], b["id"]


def _snapshot(kb):
    with kb.connection() as db:
        return [
            [tuple(row) for row in db.execute(query)]
            for query in (
                "SELECT * FROM chunks ORDER BY seq",
                "SELECT * FROM vectors ORDER BY seq",
                "SELECT rowid,* FROM words ORDER BY rowid",
                "SELECT * FROM links ORDER BY entity,seq",
            )
        ]


def _count(kb):
    with kb.connection() as db:
        return db.execute("SELECT count(*) FROM media_bindings").fetchone()[0]


def test_bind_update_reverse_and_remove_preserve_indexes(kb, tmp_path):
    # Ordinary candidates can outrank the photo by seq and can duplicate its edge.
    path = tmp_path / "guide.txt"
    path.write_text("An earlier guide.")
    (guide,) = _ingest(kb, path, tags=["atlas"])
    text, photo = _pair(kb, tmp_path, tags=["atlas"])
    original = _snapshot(kb)
    assert kb.related(READER, text, limit=1)[0]["id"] == guide["id"]
    assert kb.evidence(READER, text)["text"][3:5] == "北厅"

    for start, end in [(3, 5), (3, 5), (1, 2), (0, len(BODY))]:
        binding = {"text_id": text, "media_id": photo, "start": start, "end": end}
        assert kb.bind_media(OWNER, text, photo, start=start, end=end) == binding
        assert _count(kb) == 1
        for seed, target in [(text, photo), (photo, text)]:
            (first,) = kb.related(READER, seed, limit=1)
            assert first["id"] == target
            assert first["scores"] == {"links": ["attachment"], "binding": binding}
            assert [h["id"] for h in kb.related(READER, seed)] == [target, guide["id"]]

    assert kb.unbind_media(OWNER, text, photo) == {"removed": True}
    assert kb.unbind_media(OWNER, text, photo) == {"removed": False}
    assert _count(kb) == 0
    assert all("binding" not in h["scores"] for h in kb.related(READER, text))
    assert original == _snapshot(kb)


def test_invalid_ranges_and_roles_do_not_replace_a_good_binding(kb, tmp_path):
    text, photo = _pair(kb, tmp_path)
    good = kb.bind_media(OWNER, text, photo, start=0, end=1)
    for lo, hi in [
        (-1, 1),
        (2, 2),
        (4, 3),
        (0, len(BODY) + 1),
        (2, 3),
        (False, 1),
        (0, True),
        (1.0, 2),
        (0, "2"),
        (0, 10**100),
    ]:
        with pytest.raises(ValueError):
            kb.bind_media(OWNER, text, photo, start=lo, end=hi)
    for x, y in [(photo, text), (text, text), (photo, photo)]:
        with pytest.raises(ValueError):
            kb.bind_media(OWNER, x, y, start=0, end=1)
        with pytest.raises(ValueError):
            kb.unbind_media(OWNER, x, y)
    assert kb.related(READER, text)[0]["scores"]["binding"] == good


def test_both_ends_require_matching_scope_and_writes(kb, tmp_path):
    text, photo = _pair(kb, tmp_path)
    restricted = Principal("museum", frozenset({"hall"}), True)
    private, hidden = _pair(kb, tmp_path, collection="restricted")
    foreign, alien = _pair(kb, tmp_path, who=OTHER)
    kb.bind_media(OWNER, text, photo, start=1, end=2)
    for who, left, right, error in (
        (READER, text, photo, PermissionError),
        (OWNER, private, photo, ValueError),
        (OWNER, text, hidden, ValueError),
        (restricted, private, photo, KeyError),
        (restricted, text, hidden, KeyError),
        (OWNER, foreign, photo, KeyError),
        (OWNER, text, alien, KeyError),
        (OTHER, text, photo, KeyError),
        (restricted, "missing", photo, KeyError),
    ):
        with pytest.raises(error):
            kb.bind_media(who, left, right, start=0, end=1)
        with pytest.raises(error):
            kb.unbind_media(who, left, right)
    for who, seed in [(READER, hidden), (OWNER, alien), (OTHER, text)]:
        with pytest.raises(KeyError):
            kb.related(who, seed)
    assert _count(kb) == 1
    assert kb.related(READER, text)[0]["id"] == photo


@pytest.mark.parametrize("replace_text", [True, False])
def test_retirement_does_not_reassign_a_range_and_delete_cascades(kb, tmp_path, replace_text):
    text, image = _pair(kb, tmp_path)
    kb.bind_media(OWNER, text, image, start=0, end=1)
    if replace_text:
        path = tmp_path / "label.txt"
        path.write_text("Revised label")
    else:
        path = tmp_path / "photo.png"
        Image.new("RGB", (64, 64), "orange").save(path)
    (new,) = _ingest(kb, path)
    for seed in (text, image, new["id"]):
        assert not any("binding" in h["scores"] for h in kb.related(READER, seed))
    with pytest.raises(KeyError):
        kb.bind_media(OWNER, text, image, start=0, end=1)
    assert kb.unbind_media(OWNER, text, image) == {"removed": True}
    left, right = (new["id"], image) if replace_text else (text, new["id"])
    kb.bind_media(OWNER, left, right, start=0, end=1)
    kb.delete(OWNER, new["document_id"])
    assert _count(kb) == 0
    assert not kb.related(READER, image if replace_text else text)


def test_pdf_range_links_only_the_selected_audio_and_video_windows(kb, tmp_path):
    path = tmp_path / "guide.pdf"
    canvas = Canvas(str(path))
    canvas.drawString(50, 740, "Listen to the hall recording.")
    canvas.save()
    (page,) = _ingest(kb, path)
    start = page["text"].index("hall")

    path = tmp_path / "recording.wav"
    with wave.open(str(path), "wb") as f:
        f.setparams((1, 2, 16000, 0, "NONE", ""))
        samples = np.sin(np.arange(16000 * 12) * (2 * np.pi * 233 / 16000))
        f.writeframes((samples * 9000).astype("<i2").tobytes())
    audio = _ingest(kb, path)

    path = tmp_path / "demo.avi"
    with av.open(str(path), mode="w", format="avi") as output:
        track = output.add_stream("mpeg4", rate=8)
        track.codec_context.width = track.codec_context.height = 64
        track.codec_context.pix_fmt = "yuv420p"
        for i in range(48):
            frame = av.VideoFrame.from_image(
                Image.new("RGB", (64, 64), "red" if i < 24 else "blue")
            )
            frame.pts = i
            output.mux(track.encode(frame))
        output.mux(track.encode(None))
    video = _ingest(kb, path)
    for windows in [audio, video]:
        assert len(windows) >= 2
        kb.bind_media(OWNER, page["id"], windows[1]["id"], start=start, end=start + 4)
        (reverse,) = kb.related(READER, windows[1]["id"], limit=1)
        assert reverse["page"] == page["page"] and reverse["text"][start : start + 4] == "hall"
        assert not any("binding" in h["scores"] for h in kb.related(READER, windows[0]["id"]))
    related = kb.related(READER, page["id"])
    assert [(h["id"], h["start"], h["end"]) for h in related] == [
        (h["id"], h["start"], h["end"]) for h in (audio[1], video[1])
    ]


def test_old_catalog_can_open_and_serialize_concurrent_updates(kb, tmp_path):
    text, image = _pair(kb, tmp_path)
    original = _snapshot(kb)
    with kb.connection(write=True) as db:
        db.execute("DROP TABLE media_bindings")
    another = Catalog(kb.root)
    assert not another.related(READER, text)
    ranges = [(i, i + 1) for i in (0, 1, 3, 4)] * 3

    def bind(i):
        start, end = ranges[i]
        return (another if i % 2 else kb).bind_media(OWNER, text, image, start=start, end=end)

    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(bind, range(len(ranges))))
    assert _count(kb) == 1
    assert another.related(READER, image)[0]["scores"]["binding"] in results
    assert _snapshot(kb) == original


def test_related_uses_one_read_snapshot(kb, tmp_path, monkeypatch):
    text, image = _pair(kb, tmp_path)
    kb.bind_media(OWNER, text, image, start=1, end=2)
    another = Catalog(kb.root)
    connection = kb.connection
    removals = []

    @contextmanager
    def during_read():
        with connection() as db:

            def trace(sql):
                if "JOIN media_bindings" in sql and not removals:
                    removals.append(another.unbind_media(OWNER, text, image))

            db.set_trace_callback(trace)
            yield db

    monkeypatch.setattr(kb, "connection", during_read)
    (first,) = kb.related(READER, text, limit=1)
    assert removals == [{"removed": True}] and first["id"] == image
    assert not another.related(READER, text)
