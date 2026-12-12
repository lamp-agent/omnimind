"""Synthetic fixtures for the video adapter. CI uses no third-party media or network."""

from __future__ import annotations

import hashlib
import io
import json
import re
import tarfile

import av
import httpx
import numpy as np
import pytest

from benchmarks import video


def _mp4(rgb: tuple[int, int, int]) -> bytes:
    with io.BytesIO() as out:
        with av.open(out, mode="w", format="mp4") as container:
            stream = container.add_stream("mpeg4", rate=8)
            stream.codec_context.width = 64
            stream.codec_context.height = 48
            stream.codec_context.pix_fmt = "yuv420p"
            pixels = np.full((48, 64, 3), rgb, dtype=np.uint8)
            for _ in range(16):
                frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                for packet in stream.encode(frame):
                    container.mux(packet)
            for packet in stream.encode():
                container.mux(packet)
        return out.getvalue()


def _prefix(monkeypatch, entries: list[tuple[str, bytes]], n: int) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        for name, blob in entries:
            member = tarfile.TarInfo(name)
            member.size = len(blob)
            archive.addfile(member, io.BytesIO(blob))
        end = archive.offset
    prefix = buf.getvalue()[:end]
    monkeypatch.setattr(video, "COUNT", n)
    monkeypatch.setattr(video, "PREFIX_BYTES", len(prefix))
    monkeypatch.setattr(video, "PREFIX_SHA256", hashlib.sha256(prefix).hexdigest())
    return prefix


def _caption(key, value):
    return json.dumps(
        {"video_id": key, "human_caption": value, "model_caption": "ignore generated description"}
    ).encode()


def test_actual_kb_queries_and_ingestion_are_separate(tmp_path, monkeypatch):
    prefix = _prefix(
        monkeypatch,
        [
            ("49117732.json", _caption(49117732, "red backdrop")),
            ("49117732.mp4", _mp4((255, 0, 0))),
            ("30754772.json", _caption(30754772, "blue background")),
            ("30754772.mp4", _mp4((0, 0, 255))),
        ],
        2,
    )
    source = tmp_path / "sample.tar"
    source.write_bytes(prefix)
    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    for k in ("OCR", "ASR_MODEL", "VLM_URL", "RERANK_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + k, raising=False)
    ingest = video.KnowledgeBase.ingest
    search = video.KnowledgeBase.search
    events = []

    def record_ingest(self, principal, path, collection, **kwargs):
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        assert path.name == digest + ".mp4"
        assert kwargs == {"title": digest, "source": path.name}
        events.append("index")
        return ingest(self, principal, path, collection, **kwargs)

    def record_query(self, principal, text, **kwargs):
        assert kwargs == {"collection": "clips", "mode": "dense", "limit": 100}
        events.append(text)
        return search(self, principal, text, **kwargs)

    monkeypatch.setattr(video.KnowledgeBase, "ingest", record_ingest)
    monkeypatch.setattr(video.KnowledgeBase, "search", record_query)
    report = video.evaluate(source)
    assert events[:2] == ["index", "index"]
    assert sorted(events[2:]) == ["blue background", "red backdrop"]
    assert report["queries"] == report["documents"] == 2
    assert report["retrieval"]["recall@1"] == 1.0
    text = json.dumps(report)
    assert not re.search(
        r"49117732|30754772|red backdrop|blue background|ignore generated|\.mp4", text
    )


def test_bad_archive_rejected_before_processing(tmp_path):
    with pytest.raises(ValueError, match="SHA-256"):
        video.read_pairs(b"truncated", tmp_path)
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("label", "raw", "name"),
    [
        ("../1.json", _caption(1, "trial"), "1.mp4"),
        ("1.json", _caption(1, ""), "1.mp4"),
        ("1.json", _caption(2, "unrelated"), "1.mp4"),
        ("1.json", _caption(1, "trial"), "2.mp4"),
        ("1.json", _caption(1, "trial"), "../1.mp4"),
        ("1.json", b'{"video_id":1, "model_caption":"synthetic"}', "1.mp4"),
    ],
)
def test_unaligned_or_unreviewed_pair_rejected(monkeypatch, tmp_path, label, raw, name):
    payload = _prefix(monkeypatch, [(label, raw), (name, b"never decode")], 1)
    with pytest.raises(ValueError):
        video.read_pairs(payload, tmp_path)
    assert not list(tmp_path.iterdir())


def test_opaque_per_clip_ranking_preserves_first_hit_only():
    rows = [{"document_id": f"file-{i}"} for i in range(5) for _ in range(4)]
    scores = video._rank(rows, "file-4")
    assert scores["recall@1"] == 0
    assert scores["recall@5"] == 1
    assert scores["mrr@10"] == 0.2
    misses = video._rank([], "file-4")
    assert misses["empty"] == 1
    assert misses["recall@10"] == 0


def test_range_rejects_full_download():
    def serve(request):
        assert request.headers["Range"] == "bytes=0-15"
        return httpx.Response(200, content=b"unexpected full response")

    with httpx.Client(transport=httpx.MockTransport(serve)) as client:
        with pytest.raises(ValueError, match="byte range"):
            video._range(client, 0, 15)


def test_fetch_is_explicit_verified_and_never_overwrites(monkeypatch, tmp_path):
    target = tmp_path / "prefix"
    payload = _prefix(monkeypatch, [("42.json", b"test bytes")], 1)
    monkeypatch.setattr(video, "_range", lambda *args: b"x" * len(payload))
    with pytest.raises(ValueError, match="SHA-256"):
        video.fetch(target)
    assert not target.exists()
    monkeypatch.setattr(video, "_range", lambda *args: payload)
    video.fetch(target)
    assert target.read_bytes() == payload
    with pytest.raises(FileExistsError):
        video.fetch(target)
