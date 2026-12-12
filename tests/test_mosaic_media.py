"""Verify native-media preparation with synthetic fixtures and no network."""

import hashlib
import io
import json
from pathlib import Path
from urllib.parse import quote

import httpx
import pytest
from PIL import Image

from benchmarks import mosaic_media as mm

IMAGE = "dataset/media/image/evidence/test-file.png"
META = mm._LABELS + "stage2_with_media_deadbeef.json"


def _fixture(monkeypatch, image=None):
    if image is None:
        handle = io.BytesIO()
        Image.new("RGB", (24, 32), "teal").save(handle, "PNG")
        image = handle.getvalue()
    attachment = {
        "media_path": "test/clean_output/media/image/evidence/test-file.png",
        "modality": "image",
    }
    item = {
        "question_id": "synthetic",
        "haystack_sessions": [{"messages": [{"multimodal_content": attachment}]}],
    }
    annotation = json.dumps({"items": [item]}).encode()
    oid = hashlib.sha1(b"blob %d\0" % len(annotation) + annotation).hexdigest()
    content = {META: annotation, IMAGE: image}
    digests = {k: hashlib.sha256(v).hexdigest() for k, v in content.items()}
    spec = mm.Scope(
        people=1,
        questions=1,
        media=1,
        size=sum(map(len, content.values())),
        ids=mm._hash(["synthetic"]),
        git_inventory=mm._hash([f"{META}\t{len(annotation)}\t{oid}"]),
        labels=mm._fingerprint({META: digests[META]}),
        content=mm._fingerprint(digests),
    )
    monkeypatch.setattr(mm, "PILOT_PERSONAS", {"deadbeef"})
    monkeypatch.setitem(mm.SCOPES, "pilot", spec)
    return content, oid, digests


def _save(root, content):
    for name, payload in content.items():
        path = root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(payload)


def test_preparation_is_offline_and_checks_labels_before_parsing(tmp_path, monkeypatch):
    content, _, _ = _fixture(monkeypatch)
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: pytest.fail("Unexpected network"))
    with pytest.raises(ValueError, match="persona"):
        mm.verify(tmp_path)
    _save(tmp_path, content)
    report = mm.verify(tmp_path, decode=True)
    assert report["media"] == report["questions"] == 1 and report["decoded"]
    assert report["by_modality"]["image"]["with_image"] == 1
    assert META not in json.dumps(report) and IMAGE not in json.dumps(report)
    (tmp_path / META).write_bytes(b"invalid JSON")
    with pytest.raises(ValueError, match="annotation checksum"):
        mm.verify(tmp_path)


def test_offline_altered_media_prevents_decode(tmp_path, monkeypatch):
    content, _, _ = _fixture(monkeypatch)
    _save(tmp_path, content)
    (tmp_path / IMAGE).write_bytes(b"wrong")
    monkeypatch.setattr(mm, "_decode", lambda *a: pytest.fail("Unverified bytes decoded"))
    with pytest.raises(ValueError, match="Unexpected MOSAIC content"):
        mm.verify(tmp_path, decode=True)


def test_decode_failures_leave_only_local_diagnostics(tmp_path, monkeypatch):
    content, _, _ = _fixture(monkeypatch, image=b"invalid png")
    _save(tmp_path, content)
    assert mm.verify(tmp_path)["decoded"] is False
    with pytest.raises(RuntimeError, match="1 decode failures"):
        mm.verify(tmp_path, decode=True)
    (diagnostic,) = tmp_path.glob("mosaic-errors-*.json")
    rows = json.loads(diagnostic.read_text())
    assert len(rows) == 1 and rows[0]["path"] == IMAGE and rows[0]["error"]


def test_download_pinned_listing_pagination_and_local_reuse(tmp_path, monkeypatch):
    content, oid, digests = _fixture(monkeypatch)
    file_requests = []
    folder = IMAGE.rsplit("/", 1)[0]
    nxt = mm._TREE + quote(folder, safe="") + "?cursor=abc"

    def reply(req):
        assert req.method == "GET" and not req.headers.get("Authorization")
        url = str(req.url)
        if url == mm._TREE + mm._LABELS.rstrip("/"):
            return httpx.Response(
                200, json=[{"path": META, "type": "file", "size": len(content[META]), "oid": oid}]
            )
        if url == mm._TREE + folder:
            return httpx.Response(200, json=[], headers={"Link": f'<{nxt}>; rel="next"'})
        if url == nxt:
            return httpx.Response(
                200,
                json=[
                    {
                        "path": IMAGE,
                        "type": "file",
                        "size": len(content[IMAGE]),
                        "lfs": {"oid": digests[IMAGE]},
                    }
                ],
            )
        assert url.startswith(mm._FILES)
        name = url.removeprefix(mm._FILES)
        file_requests.append(name)
        return httpx.Response(200, content=content[name])

    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **k: original(transport=httpx.MockTransport(reply), **k)
    )
    report = mm.verify(tmp_path, download=True, workers=1)
    assert mm.verify(tmp_path, download=True, workers=2) == report
    assert file_requests == [META, IMAGE]
    assert mm.verify(tmp_path) == report
    assert not list(tmp_path.rglob("*.part"))


@pytest.mark.parametrize("status", [200, 206])
def test_resume_with_and_without_range_support(tmp_path, monkeypatch, status):
    content, _, digests = _fixture(monkeypatch)
    payload = content[IMAGE]
    _save(tmp_path, {IMAGE + ".part": payload[:11]})

    def reply(req):
        assert req.headers["Range"] == "bytes=11-"
        if status == 206:
            return httpx.Response(
                status,
                content=payload[11:],
                headers={"Content-Range": f"bytes 11-{len(payload) - 1}/{len(payload)}"},
            )
        return httpx.Response(status, content=payload)

    with httpx.Client(transport=httpx.MockTransport(reply)) as client:
        assert mm._fetch(client, tmp_path, IMAGE, (len(payload), digests[IMAGE])) == digests[IMAGE]
    assert (tmp_path / IMAGE).read_bytes() == payload


def test_abort_invalid_range_and_size_or_hash(tmp_path, monkeypatch):
    content, _, digests = _fixture(monkeypatch)
    payload = content[IMAGE]
    info = (len(payload), digests[IMAGE])
    cases = [
        (206, payload[2:], "byte range"),
        (200, payload + b"extra", "Oversized"),
        (200, b"x" * len(payload), "hash"),
    ]
    for ix, (status, body, reason) in enumerate(cases):
        root = tmp_path / str(ix)
        _save(root, {IMAGE + ".part": payload[:2]})
        with httpx.Client(
            transport=httpx.MockTransport(
                lambda req, status=status, body=body: httpx.Response(status, content=body)
            )
        ) as client:
            with pytest.raises(ValueError, match=reason):
                mm._fetch(client, root, IMAGE, info)
        assert not (root / IMAGE).exists()


def test_fixed_endpoints_and_retry_after(monkeypatch):
    gate = mm._Throttle()
    for bad in (
        "http://huggingface.co/a",
        "https://hf.co.invalid/a",
        "https://localhost/a",
        "https://huggingface.co:1234/a",
    ):
        with pytest.raises(ValueError, match="destination"):
            gate.before(httpx.Request("GET", bad))
    with pytest.raises(ValueError):
        gate.before(httpx.Request("POST", mm._FILES))
    gate.before(httpx.Request("GET", "https://cdn.hf.co/file"))
    monkeypatch.setattr(mm.time, "monotonic", lambda: 500)
    gate.after(httpx.Response(429, headers={"Retry-After": "45"}))
    assert gate.until >= 545
    gate.after(httpx.Response(200, headers={"RateLimit": '"resolvers";r=5;t=100'}))
    assert gate.until >= 600


def test_strict_paths_and_symlinks(tmp_path, monkeypatch):
    for value in (
        "/elsewhere",
        IMAGE + "/extra",
        IMAGE.replace("test-file", "../file"),
        IMAGE.replace("file", "file:alt"),
        IMAGE.replace("test", "a\\b"),
    ):
        with pytest.raises(ValueError):
            mm._path(tmp_path, value)
    root = tmp_path / "data"
    root.mkdir()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    try:
        (root / "dataset").symlink_to(elsewhere, target_is_directory=True)
    except OSError:
        # Windows may disallow symlink creation without developer mode.
        # Simulate the resolved destination in that environment.
        from pathlib import Path

        original = Path.resolve

        def resolve(path, *a, **kw):
            if path == root / IMAGE:
                return elsewhere / "outside.png"
            return original(path, *a, **kw)

        monkeypatch.setattr(Path, "resolve", resolve)
    with pytest.raises(ValueError, match="Unsafe"):
        mm._path(root, IMAGE)
    assert not list(elsewhere.iterdir())


def test_fails_closed_when_listing_points_elsewhere():
    def redirect(req):
        return httpx.Response(
            200, json=[], headers={"Link": '<https://example.org/page>; rel="next"'}
        )

    with httpx.Client(transport=httpx.MockTransport(redirect)) as client:
        with pytest.raises(ValueError, match="pagination"):
            list(mm._listing(client, "dataset/media"))


def test_refuse_temporary_hard_link(tmp_path):
    target = tmp_path / "outside.bin"
    target.write_bytes(b"do not change")
    incoming = tmp_path / (IMAGE + ".part")
    incoming.parent.mkdir(parents=True)
    incoming.hardlink_to(target)
    with pytest.raises(ValueError, match="Unsafe temporary file"):
        mm._fetch(None, tmp_path, IMAGE, (64, "unused"))
    assert target.read_bytes() == b"do not change"


def test_transient_disconnect_then_success(tmp_path, monkeypatch):
    data, _, digests = _fixture(monkeypatch)
    n = 0

    def flaky(request):
        nonlocal n
        n += 1
        if n == 1:
            raise httpx.RemoteProtocolError("closed")
        return httpx.Response(200, content=data[IMAGE])

    monkeypatch.setattr(mm.time, "sleep", lambda _: None)
    with httpx.Client(transport=httpx.MockTransport(flaky)) as client:
        mm._fetch(client, tmp_path, IMAGE, (len(data[IMAGE]), digests[IMAGE]))
    assert n == 2 and (tmp_path / IMAGE).read_bytes() == data[IMAGE]


def test_public_report_matches_pinned_scopes():
    path = Path(mm.__file__).parent / "results" / "mosaic-media.json"
    report = json.loads(path.read_bytes())
    assert report["repo"] == mm.DATASET
    assert report["revision"] == mm.REVISION
    for scope, spec in mm.SCOPES.items():
        row = report[scope]
        assert row["personas"] == spec.people
        assert row["questions"] == spec.questions
        assert row["files"] == spec.media + spec.people
        assert row["bytes"] == spec.size
        assert row["content_sha256"] == spec.content
        assert row["ids_sha256"] == spec.ids
        assert row["media"] == spec.media == sum(row["media_files"].values())
        assert row["decoded"] == row["distinct_media_digests"] == spec.media
        assert row["failed"] == 0
    assert "diagnostics" not in report["all"]
    pilot = report["pilot"]
    for metrics in pilot["diagnostics"].values():
        assert (
            metrics["answerable"]["count"] + metrics["unanswerable"]["count"] == pilot["questions"]
        )
    assert (
        sum(pilot["retrieved_chunks"].values())
        == pilot["questions"] * pilot["diagnostics"]["native"]["k"]
    )
