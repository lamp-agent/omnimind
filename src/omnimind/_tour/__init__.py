"""A temporary local workspace for exploring a small exhibition archive."""

from __future__ import annotations

import json
import signal
import subprocess
import sys
import threading
from contextlib import closing, contextmanager
from pathlib import Path

from ..support_demo import _workspace
from ..types import Principal

_FILES = {
    "tide.txt": "声音展览 · Sound exhibition",
    "guide.pdf": "参观导览 · Visitor guide",
    "poster.png": "潮汐 · Tide",
    "chime.wav": "入场双音 · Welcome tones",
    "tide.webm": "光与水 · Light on water",
}
_BINDINGS = {
    "poster.png": "展览海报 · Exhibition poster",
    "chime.wav": "入口提示音 · Entrance chime",
    "tide.webm": "展厅短片 · Gallery film",
}
_COLLECTION = "tide"
_READER = Principal("local", frozenset({_COLLECTION}))


def seed(kb):
    """Use normal ingestion and explicit links from the guide to bundled originals."""
    writer = Principal("local", _READER.collections, write=True)
    segments = {}
    for name, title in _FILES.items():
        path = Path(__file__).with_name("assets") / name
        record = kb.ingest(writer, path, _COLLECTION, title=title, source=name)
        segments[name] = kb.segments(writer, record["id"])
    (guide,) = segments["tide.txt"]
    for name, label in _BINDINGS.items():
        start = guide["text"].index(label)
        kb.bind_media(
            writer, guide["id"], segments[name][0]["id"], start=start, end=start + len(label)
        )


def check_exhibits(kb):
    """Confirm both languages resolve to the real guide, files, PDF page and subtitle cue."""
    from ..moment_quotes import MomentQuoteRequest, locate_quotes

    (page,) = kb.search_pages(_READER, "Last admission", limit=1)
    if page["page"] != 2 or "16:30" not in page["text"]:
        raise RuntimeError("Missing last admission time in the visitor guide")
    for query, question, location, phrase in (
        ("声音展览", "潮汐声音展在哪里？", "二层北厅", "青绿波纹"),
        ("Sound exhibition", "Where is the Tide sound exhibit?", "North Hall", "Teal ripples"),
    ):
        response = kb.search_with_attachments(_READER, query, limit=1, attachment_limit=3)
        (guide,) = response["hits"]
        attachments = response["attachments"]
        if (
            guide["source"] != "tide.txt"
            or [hit["source"] for hit in attachments] != list(_BINDINGS)
            or [hit["modality"] for hit in attachments] != ["image", "audio", "video"]
        ):
            raise RuntimeError("Expected all three exhibition attachments")
        reply = kb.answer(_READER, question)
        if not (
            reply["grounded"]
            and location in reply["answer"]
            and any(c["id"] == guide["id"] for c in reply["citations"])
        ):
            raise RuntimeError("Missing cited gallery location")
        request = MomentQuoteRequest(phrase=phrase, channel="subtitle")
        (cue,) = locate_quotes(kb, _READER, request)["hits"]
        if cue["modality"] != "video" or (
            cue["document_id"] != attachments[-1]["document_id"]
            or (cue["start"], cue["end"]) != (4.25, 7.75)
        ):
            raise RuntimeError("Unexpected film cue")
    return {
        "collection": _COLLECTION,
        "modalities": ["text", "pdf", "image", "audio", "video"],
        "attachments": 3,
        "page": 2,
        "subtitle_seconds": [4.25, 7.75],
        "languages": ["zh", "en"],
        "ok": True,
    }


def _run(port: int, check: bool):
    from ..core import KnowledgeBase

    with closing(KnowledgeBase(Path("library"))) as kb:
        seed(kb)
        if check:
            print(json.dumps(check_exhibits(kb)))
            return
        import uvicorn

        from ..server import create_app

        uvicorn.run(
            create_app(kb, tour=True),
            host="127.0.0.1",
            port=port,
            access_log=False,
            proxy_headers=False,
        )


@contextmanager
def _stop_on_termination():
    # A service manager may signal just the CLI, leaving the gallery running on its own.
    install = (
        threading.current_thread() is threading.main_thread()
        and signal.getsignal(signal.SIGTERM) == signal.SIG_DFL
    )
    if install:
        signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        yield
    finally:
        if install:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)


def launch(port: int, check: bool):
    # Run in a fresh interpreter. No ambient library, model, grant or provider settings.
    child = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "from omnimind._tour import _run; _run(int(sys.argv[2]), sys.argv[3] == 'check')"
    )
    root = str(Path(__file__).resolve().parents[2])
    with _stop_on_termination(), _workspace("omnimind-tour-") as (folder, env):
        with subprocess.Popen(
            [
                sys.executable,
                "-I",
                "-B",
                "-X",
                "utf8",
                "-c",
                child,
                root,
                str(port),
                "check" if check else "serve",
            ],
            env=env,
            cwd=folder,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE if check else None,
        ) as process:
            try:
                stdout, _ = process.communicate(timeout=120 if check else None)
            except KeyboardInterrupt:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                if check:
                    raise
                return None
            except subprocess.TimeoutExpired as exc:
                process.kill()
                raise RuntimeError("The gallery check timed out") from exc
            if process.returncode:
                raise RuntimeError("The temporary workspace did not complete")
            return json.loads(stdout) if check else None
