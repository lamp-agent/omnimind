"""Measure citation placement on generated tables, screenshots and scanned pages."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
import platform
import tempfile
from collections import Counter
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from unittest.mock import patch

import pypdfium2 as pdfium
from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import cidfonts, pdfmetrics
from reportlab.pdfgen.canvas import Canvas

from omnimind import __version__
from omnimind._media.documents import _PDF_LOCK
from omnimind.core import KnowledgeBase
from omnimind.enrich import Enricher
from omnimind.regions import RegionRequest, locate_regions
from omnimind.types import Principal

SCHEMA = "omnimind-regions-v1"
DIGEST = "e3c3341aa58f44913cf2fa32311836e1ba2a4b965ceb671f476b36a0aea58844"
SIZE = (400, 240)
WRITER = Principal("workshop", frozenset({"manuals"}), True)
READER = Principal("workshop", frozenset({"manuals"}))


def _manifest():
    cases = []
    for kind in ("native_pdf", "screenshot", "scanned_pdf"):
        for lang, labels, values, ocr in (
            (
                "en",
                ("Pump", "Motor", "Valve"),
                ("E17", "E17", "E170"),
                ("RESET", "MANUAL", "UPDATE"),
            ),
            (
                "zh",
                ("水泵", "电机", "阀门"),
                ("复位", "复位", "更新固件"),
                ("面板提示", "检查线路", "重启设备"),
            ),
        ):
            for reverse in (False, True):
                native = kind == "native_pdf"
                rows = []
                for i, y in enumerate((174, 112, 50)):
                    left = reverse if native else reverse ^ (i == 1)
                    rows.append(
                        {
                            "y": y,
                            "label": labels[i] if native else "",
                            "label_x": 230 if left else 32,
                            "value_x": 32 if left else 230,
                            "value": values[i] if native else ocr[i],
                        }
                    )
                for turn in (0, 90, 180, 270) if native else (0,):
                    cases.append(
                        {
                            "kind": kind,
                            "lang": lang,
                            "rotation": turn,
                            "rows": rows,
                            "font": "Helvetica" if lang == "en" else "STSong-Light",
                            "size": 20,
                        }
                    )
    return {
        "schema": SCHEMA,
        "size": SIZE,
        "ink_cutoff": 128,
        "iou_threshold": 0.50,
        "cases": cases,
    }


def _digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _draw(path, case):
    buf = io.BytesIO()
    canvas = Canvas(buf, pagesize=SIZE, invariant=1)
    canvas.setFont(case["font"], case["size"])
    for row in case["rows"]:
        if row["label"]:
            canvas.drawString(row["label_x"], row["y"], row["label"])
        canvas.drawString(row["value_x"], row["y"], row["value"])
    canvas.showPage()
    canvas.save()
    if case["kind"] == "native_pdf":
        page = PdfReader(buf).pages[0]
        page.rotate(case["rotation"])
        writer = PdfWriter()
        writer.add_page(page)
        writer.write(path)
        return
    with (
        _PDF_LOCK,
        closing(pdfium.PdfDocument(buf.getvalue())) as doc,
        closing(doc[0]) as page,
        closing(page.render(scale=3)) as bitmap,
    ):
        # Copy before the bitmap releases its storage.
        image = bitmap.to_pil().copy()
    if case["kind"] == "screenshot":
        image.save(path)
    else:
        scan = Canvas(str(path), pagesize=SIZE, invariant=1)
        scan.drawImage(ImageReader(image), 0, 0, *SIZE)
        scan.showPage()
        scan.save()


def _gold(ink, row, turn):
    # Only target ink falls in this known cell of the drawing. This oracle never
    # consults PDF characters, text offsets or detected OCR boxes.
    x, y = row["value_x"], SIZE[1] - row["y"]
    corners = [((x - 8) / SIZE[0], (y - 30) / SIZE[1]), ((x + 130) / SIZE[0], (y + 12) / SIZE[1])]
    for _ in range(turn // 90):
        corners = [(1 - b, a) for a, b in corners]
    left, right = sorted(round(a * ink.width) for a, _ in corners)
    top, bottom = sorted(round(b * ink.height) for _, b in corners)
    target = ink.crop((left, top, right, bottom)).getbbox()
    if target is None:
        raise RuntimeError("Target cell contains no visible ink")
    x0, y0, x1, y1 = target
    return (
        (left + x0) / ink.width,
        (top + y0) / ink.height,
        (left + x1) / ink.width,
        (top + y1) / ink.height,
    )


def _iou(first, second):
    x1, y1, x2, y2 = first
    a1, b1, a2, b2 = second
    overlap = max(0, min(x2, a2) - max(x1, a1)) * max(0, min(y2, b2) - max(y1, b1))
    return overlap / ((x2 - x1) * (y2 - y1) + (a2 - a1) * (b2 - b1) - overlap)


def _request(text, row):
    value = row["value"]
    if not row["label"]:
        return RegionRequest(quote=value)
    # A citation consumer has a segment offset. Select the appropriate table row
    # using the unique printed label, without inspecting any geometry.
    matches = [line for line in text.splitlines() if row["label"] in line and value in line]
    if len(matches) != 1:
        return None
    offset = text.index(matches[0]) + matches[0].index(value)
    return RegionRequest(quote=value, quote_start=offset, quote_end=offset + len(value))


def _score(kb, hit, case, manifest, counts):
    text = hit["text"]
    with Image.open(io.BytesIO(kb.preview(READER, hit["id"]))) as preview:
        ink = preview.convert("L").point(lambda v: int(v < manifest["ink_cutoff"]))
    source = "native" if case["kind"] == "native_pdf" else "ocr"

    def run(request):
        result = locate_regions(kb, READER, hit["id"], request)
        if (
            result["document_id"] != hit["document_id"]
            or result["page"] != hit["page"]
            or result["evidence_id"] != hit["id"]
            or result["version"] != hit["version"]
        ):
            raise RuntimeError("Misdirected citation")
        return result

    for row in case["rows"]:
        target = _gold(ink, row, case["rotation"])
        counts["targets"] += 1
        counts["whole_preview_iou"] += _iou(target, (0, 0, 1, 1))
        request = _request(text, row)
        if request is None or request.quote not in text:
            counts["missing_text"] += 1
            continue
        result = run(request)
        if result["status"] != "located":
            counts["no_location"] += 1
            continue
        regions = result["regions"]
        span_ok = all(
            r["source"] == source
            and r["quote"] == text[r["quote_start"] : r["quote_end"]]
            and (
                request.quote_start is None
                or request.quote_start <= r["quote_start"] < r["quote_end"] <= request.quote_end
            )
            for r in regions
        )
        if not regions or not span_ok or "".join(r["quote"] for r in regions) != request.quote:
            raise RuntimeError("Invalid citation range")
        corners = [point for r in regions for point in r["quad"]]
        x, y = zip(*corners, strict=True)
        score = _iou((min(x), min(y), max(x), max(y)), target)
        counts["iou"] += score
        counts["iou50_hits" if score >= manifest["iou_threshold"] else "misplaced"] += 1
    first = case["rows"][0]["value"]
    controls = [
        RegionRequest(quote="No such text"),
        RegionRequest(quote=first, quote_start=len(text), quote_end=len(text) + len(first)),
    ]
    if source == "native":
        controls.append(RegionRequest(quote=first))
    for request in controls:
        counts["controls"] += 1
        result = run(request)
        if result["regions"] or result["status"] == "located":
            counts["false_locations"] += 1


def evaluate(*, ocr=False):
    data = _manifest()
    if _digest(data) != DIGEST:
        raise ValueError("Region fixture checksum mismatch")
    pdfmetrics.registerFont(cidfonts.UnicodeCIDFont("STSong-Light"))
    report = {
        "protocol": SCHEMA,
        "synthetic": True,
        "manifest_sha256": DIGEST,
        "omnimind": __version__,
        "python": platform.python_version(),
        "platform": platform.system(),
        "libraries": {
            name: version(name) for name in ("reportlab", "pypdfium2", "pypdf", "pillow")
        },
        "ocr_enabled": ocr,
        "cases": {},
    }
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_OCR="0",
        OMNIMIND_AUDIO_MODE="off",
        CUDA_VISIBLE_DEVICES="-1",
    )
    with patch.dict(os.environ, config, clear=True), tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for kind in ("native_pdf", "screenshot", "scanned_pdf") if ocr else ("native_pdf",):
            os.environ["OMNIMIND_OCR"] = "0" if kind == "native_pdf" else "1"
            if kind != "native_pdf":
                report["libraries"]["rapidocr_onnxruntime"] = version("rapidocr_onnxruntime")
            counts = Counter()
            with closing(KnowledgeBase(root / kind, enricher=Enricher())) as kb:
                for index, case in enumerate(data["cases"]):
                    if case["kind"] != kind:
                        continue
                    path = root / f"file-{index}.{'png' if kind == 'screenshot' else 'pdf'}"
                    _draw(path, case)
                    doc = kb.ingest(WRITER, path, "manuals")
                    [hit] = kb.segments(READER, doc["id"])
                    _score(kb, hit, case, data, counts)
            report["cases"][kind] = {
                **{
                    name: counts[name]
                    for name in (
                        "targets",
                        "iou50_hits",
                        "misplaced",
                        "missing_text",
                        "no_location",
                        "controls",
                        "false_locations",
                    )
                },
                "mean_iou": round(counts["iou"] / counts["targets"], 5),
                "whole_preview_mean_iou": round(counts["whole_preview_iou"] / counts["targets"], 5),
            }
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--ocr", action="store_true", help="Include local RapidOCR on PNGs and scans"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    data = json.dumps(evaluate(ocr=args.ocr), sort_keys=True, indent=2, allow_nan=False)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data + "\n", encoding="utf8", newline="\n")
    else:
        print(data)


if __name__ == "__main__":
    main()
