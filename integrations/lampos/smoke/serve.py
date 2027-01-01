"""Private loopback fixture launched by the LampOS Go smoke command."""

from __future__ import annotations

import asyncio
import json
import os
import socket
import sys
import tempfile
from pathlib import Path

import uvicorn
from PIL import Image

# The shared and Agent API checks use the installed package.
BRIDGE = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    if sys.argv[1:] == ["--shared"]:
        sys.path.insert(0, str(BRIDGE / "smoke"))
    elif not sys.argv[1:]:
        sys.path.insert(0, str(BRIDGE.parents[1] / "src"))
    elif sys.argv[1:] not in (["--agents"], ["--agent-quotes"]):
        raise SystemExit("Expected no arguments, --shared, --agents or --agent-quotes")


def configure(home: Path, port: int) -> None:
    fixture = json.loads(sys.stdin.buffer.readline())
    examples = BRIDGE / "agents" if sys.argv[1:] == ["--agents"] else BRIDGE
    cfg = json.loads((examples / "bridge.example.json").read_bytes())
    cfg["origin"] = f"http://127.0.0.1:{port}"
    cfg["jwks_file"] = "smoke.jwks.json"
    if sys.argv[1:] == ["--agent-quotes"]:
        # A separate application fixture installs the full extension. Grant its
        # Agent only the two tools needed to locate and reopen subtitle cues.
        (agent,) = cfg["grants"]
        agent.update(
            collections=["published-subtitles"], tools=["omnimind_quotes", "omnimind_evidence"]
        )
    elif examples == BRIDGE:
        # Keep the example's original, implicit tool grant for the first Agent.
        (legacy,) = cfg["grants"]
        cfg["grants"].append(
            {
                **legacy,
                "agent_id": "decision-expert",
                "collections": ["published-decisions"],
                "tools": ["omnimind_ticket", "omnimind_policy"],
            }
        )
        if not sys.argv[1:]:
            cfg["grants"].append(
                {
                    **legacy,
                    "agent_id": "subtitle-expert",
                    "collections": ["published-subtitles"],
                    "tools": ["omnimind_quotes", "omnimind_evidence"],
                }
            )
    elif len(cfg["grants"]) != 2 or any(
        set(rule["tools"]) != {"omnimind_lookup", "omnimind_evidence"} for rule in cfg["grants"]
    ):
        raise ValueError("Expected two grants for lookup and evidence only")
    (home / cfg["jwks_file"]).write_text(json.dumps(fixture["jwks"]), encoding="utf8")
    (home / "bridge.json").write_text(json.dumps(cfg), encoding="utf8")
    (home / "access.json").write_text('{"tokens":[]}', encoding="utf8")
    os.environ.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_LAMP_CONFIG=str(home / "bridge.json"),
        OMNIMIND_ACCESS_FILE=str(home / "access.json"),
        OMNIMIND_LAMP_HMAC=fixture["mac"],
    )


def add_movie(kb, who, home: Path) -> None:
    """Create two adjacent visual events without an external codec tool."""
    import av

    path = home / "events.avi"
    with av.open(str(path), "w", format="avi") as output:
        video = output.add_stream("mpeg4", rate=8)
        video.codec_context.width = 192
        video.codec_context.height = 144
        video.codec_context.pix_fmt = "yuv420p"
        for i in range(48):
            color = "red" if i < 24 else "blue"
            frame = av.VideoFrame.from_image(Image.new("RGB", (192, 144), color))
            frame.pts = i
            output.mux(video.encode(frame))
        output.mux(video.encode(None))
    for group in ("internal", "published-manuals"):
        kb.ingest(who, path, group)


def add_guide(kb, who, home: Path, image_id: str):
    """Match the opening paragraph while the image is cited further down."""
    path = home / "guide.txt"
    path.write_text("Quartz exhibition\n" + "Gallery. " * 128 + "📷 北厅", encoding="utf8")
    doc = kb.ingest(who, path, "published-manuals")
    first, last = kb.segments(who, doc["id"])
    start = last["text"].index("北厅")
    binding = kb.bind_media(who, last["id"], image_id, start=start, end=start + 2)
    return first["id"], binding


def add_floor_plan(kb, who, home: Path) -> None:
    """Generate searchable pages with the same PDF dependencies as the service."""
    from pypdf import PdfWriter
    from pypdf.generic import ContentStream, DictionaryObject, NameObject

    from omnimind.page_index import build_page_index

    path = home / "floor-plan.pdf"
    pdf = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    for wing in ("West", "North"):
        page = pdf.add_blank_page(width=240, height=120)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = ContentStream(None, pdf)
        stream.set_data(f"BT /F1 14 Tf 24 60 Td ({wing} pavilion) Tj ET".encode("ascii"))
        page.replace_contents(stream)
    pdf.write(path)
    for collection in ("internal", "published-manuals"):
        kb.ingest(who, path, collection, title=path.name)
    build_page_index(kb, who, collection="published-manuals")


def add_decisions(kb, who, home: Path) -> None:
    """Test scoped support answers on synthetic manuals and dated policies."""

    def publish(name, text, tags=None, collection="published-decisions"):
        path = home / f"{name}.txt"
        path.write_text(text, encoding="utf8")
        kb.ingest(who, path, collection, tags=tags)

    tags = ["model:Finch", "v3", "v4"]
    publish(
        "releases",
        "型号: Finch\n固件版本: v3\n故障码: XR9\n处理办法: 复位\n\n"
        "型号: Finch\n固件版本: v4\n故障码: XR9\n处理办法: 等待",
        tags,
    )
    single = ["model:Finch", "v4"]
    publish("conflict", "故障码: XR8\n处理办法: 复位\n处理办法: 等待", single)
    for i in range(7):
        publish(f"bulletin-{i}", f"故障码: XR7\n处理办法: 等待\n公告: {i}", single)

    def policy(start, end, value, dept="售后", code="P-14"):
        return f"制度编号: {code}\n适用部门: {dept}\n生效日期: {start}\n{end}\n时限: {value}"

    end = "有效期至: 2028-03-31"
    records = [
        policy("2028-01-01", "失效日期: 2028-02-29", "1 天"),
        policy("2028-02-29", end, "2 天"),
        policy("2028-03-31", end, "3 天"),
        policy("2028-01-01", end, "4 天", dept="销售"),
    ]
    publish("deadlines", "\n\n".join(records))
    publish("overlap", "\n\n".join([policy("2028-01-01", end, "7 天", code="P-15")] * 7))
    # A missing collection filter would turn both accepted answers into conflicts.
    publish("private-manual", "故障码: XR9\n处理办法: 内部", single, "internal")
    publish("private-deadline", policy("2028-01-01", end, "内部"), collection="internal")


def add_subtitles(kb, who, home: Path) -> None:
    """Only the current revision in the granted collection should supply quotes."""
    path = home / "drill.vtt"
    path.write_text(
        "WEBVTT\n\n00:00:01.250 --> 00:00:02.750\n<v 林老师>请打开南门。</v>\n",
        encoding="utf8",
    )
    kb.ingest(who, path, "published-subtitles")
    path.write_text(
        "WEBVTT\n\n"
        "00:00:01.250 --> 00:00:02.750\n<v 林老师>请打开北门。</v>\n\n"
        "00:00:03.500 --> 00:00:05.000\n<v 林老师助教>请打开北门。</v>\n\n"
        "00:00:06.000 --> 00:00:07.000\n请关闭北门。\n",
        encoding="utf8",
    )
    for group in ("private-subtitles", "published-subtitles"):
        kb.ingest(who, path, group)


def fixture_app(home: Path):
    from omnimind.core import KnowledgeBase
    from omnimind.server import create_app
    from omnimind.types import Principal

    kb = KnowledgeBase(home / "kb")
    who = Principal("helpdesk", frozenset({"*"}), True)
    if sys.argv[1:] == ["--agent-quotes"]:
        add_subtitles(kb, who, home)
        return create_app(kb)
    if sys.argv[1:] == ["--agents"]:
        for shelf, label in (
            ("published-manuals", "Public"),
            ("manuals-private", "Manuals"),
            ("service-private", "Service"),
        ):
            path = home / "guide.txt"
            path.write_bytes(f"ALD-77\nDesk: {label}".encode())
            kb.ingest(who, path, shelf)
        return create_app(kb)
    manuals = {}
    for group, sku in (("internal", "SKU-990"), ("published-manuals", "SKU-209")):
        path = home / (group + ".txt")
        path.write_text(f"Maple product version\nSKU: {sku}", encoding="utf8")
        doc = kb.ingest(who, path, group, title=path.name, tags=["model:Maple"])
        manuals[group] = kb.segments(who, doc["id"])[0]
    codes = home / "troubleshooting.txt"
    codes.write_text("故障码: E17\n现象: 黄灯\n\n故障码: E18\n处理办法: 复位", encoding="utf8")
    kb.ingest(who, codes, "published-manuals", tags=["model:Maple", "v2"])
    colors = {"Sunrise": (253, 10, 0), "Crimson": (245, 20, 0), "Marine": (8, 25, 246)}
    for name, color in colors.items():
        path = home / (name + ".png")
        Image.new("RGB", (80, 80), color).save(path)
        doc = kb.ingest(who, path, "published-manuals", title=path.name)
        if name == "Sunrise":
            manual = manuals["published-manuals"]
            image = kb.segments(who, doc["id"])[0]
            start = manual["text"].index("SKU-209")
            kb.bind_media(who, manual["id"], image["id"], start=start, end=start + len("SKU-209"))
        if name == "Marine":
            add_guide(kb, who, home, kb.segments(who, doc["id"])[0]["id"])
    add_decisions(kb, who, home)
    add_movie(kb, who, home)
    add_floor_plan(kb, who, home)
    if not sys.argv[1:]:
        add_subtitles(kb, who, home)
    return create_app(kb)


def publish_agent_revision(home: Path) -> dict:
    """A separate editor publishes one local test revision while the bridge stays live."""
    from omnimind.core import KnowledgeBase
    from omnimind.types import Principal

    shelf = "published-manuals"
    editor = Principal("helpdesk", frozenset({shelf}), True)
    kb = KnowledgeBase(home / "kb")
    try:
        path = home / "guide.txt"
        path.write_bytes(b"ALD-77\nDesk: Lobby")
        doc = kb.ingest(editor, path, shelf)
        (segment,) = kb.segments(editor, doc["id"])
        return {
            "evidence_id": segment["id"],
            "document_id": doc["id"],
            "version": doc["version"],
            "collection": shelf,
        }
    finally:
        kb.close()


async def main():
    with tempfile.TemporaryDirectory(prefix="omnimind-lamp-") as name, socket.socket() as sock:
        home = Path(name)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        configure(home, port)
        config = uvicorn.Config(
            fixture_app(home), host="127.0.0.1", port=port, access_log=False, log_level="error"
        )
        server = uvicorn.Server(config)
        operation = asyncio.create_task(server.serve(sockets=[sock]))
        while not operation.done() and not server.started:
            await asyncio.sleep(0.01)
        if operation.done():
            await operation
            raise RuntimeError("Fixture startup failed")
        try:
            if sys.argv[1:] == ["--shared"]:
                from shared import check_shared

                print(json.dumps(await check_shared(home, port)), flush=True)
            else:
                print(port, flush=True)
            command = await asyncio.to_thread(sys.stdin.buffer.readline)
            if sys.argv[1:] == ["--agents"] and command:
                if command.strip() != b"publish":
                    raise ValueError("Expected a single test revision")
                print(json.dumps(publish_agent_revision(home)), flush=True)
                await asyncio.to_thread(sys.stdin.buffer.readline)
        finally:
            server.should_exit = True
            await operation


if __name__ == "__main__":
    asyncio.run(main())
