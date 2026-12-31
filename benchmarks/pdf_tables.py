"""Compare text-only readers and layout-aware review on fixed native PDF tables."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import math
import os
import platform
import tempfile
import time
from collections import Counter
from contextlib import closing
from importlib.metadata import version
from pathlib import Path
from statistics import median
from unittest.mock import patch

from pypdf import PdfReader, PdfWriter
from reportlab.pdfbase import cidfonts, pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.evidence_review import ReviewRequest, review_evidence
from omnimind.record_fields import fields_for_record
from omnimind.types import Principal

PROTOCOL = "omnimind-pdf-tables-v1"
DIGEST = "dbc2f4ad3b859002e2dfbd8490da67d7910d5108c76182b6a74ea493f64a3996"
SIZE = (710, 318)
EDITOR = Principal("local", frozenset({"manuals"}), True)
READER = Principal("local", frozenset({"manuals"}))
_NEGATIVES = (
    "missing_field_header",
    "missing_key_header",
    "duplicate_header",
    "duplicate_code",
    "empty_cell",
    "wrong_baseline",
    "wrapped_cell",
    "rotated",
    "second_table",
    "similar_only",
    "code_in_notes",
    "two_keys",
)


EMBEDDED_FONT = "TableFixtureSC"
EMBEDDED_SHA256 = "11dc3673668ae8fbb05c3b2e98802d1197bef6ce3a271fdcf891b7942e15c61b"


def embedded_cjk(case):
    """Keep the printed labels independent from the host's fallback fonts."""
    if case["lang"] != "zh":
        return case
    font = Path(__file__).parent / "fixtures" / "cjk" / "TableFixtureSC.ttf"
    if hashlib.sha256(font.read_bytes()).hexdigest() != EMBEDDED_SHA256:
        raise ValueError("CJK fixture font checksum mismatch")
    if EMBEDDED_FONT not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(EMBEDDED_FONT, str(font)))
    return {**case, "font": EMBEDDED_FONT}


def _case(lang, order, columns, control=None):
    en = lang == "en"
    headings = (
        ["Code", "Remedy", "Priority", "Color"] if en else ["故障码", "处理办法", "级别", "颜色"]
    )
    grid = [
        headings.copy(),
        ["E17", "Reset" if en else "复位", "Low" if en else "低", "Blue" if en else "蓝色"],
        ["E170", "Restart" if en else "重启", "High" if en else "高", "Red" if en else "红色"],
        [
            "E17-2",
            "Check cable" if en else "检查线缆",
            "Low" if en else "低",
            "Green" if en else "绿色",
        ],
    ]
    if control == "missing_field_header":
        grid[0][1] = "Other" if en else "其他"
    elif control == "missing_key_header":
        grid[0][0] = "Group" if en else "组别"
    elif control == "duplicate_header":
        grid[0][2] = headings[1]
    elif control == "duplicate_code":
        grid[2][0] = "e17"
    elif control == "empty_cell":
        grid[1][1] = ""
    elif control == "second_table":
        grid.extend(
            [
                headings.copy(),
                ["E19", "Stop" if en else "停止", "High" if en else "高", "Red" if en else "红色"],
            ]
        )
    elif control in ("similar_only", "code_in_notes"):
        grid[1][0] = "X-E17"
        if control == "code_in_notes":
            grid[1][2] = "E17"
    elif control == "two_keys":
        grid[0][2] = "SKU"
    cells = []
    for i, row in enumerate(grid):
        for j, k in enumerate(columns):
            x, y = 22 + 170 * j, 255 - 33 * i
            if i == 1 and k == 1:
                if control == "wrong_baseline":
                    y += 10
                elif control == "wrapped_cell":
                    cells.append((x, y - 16, "now" if en else "立即"))
            if row[k]:
                cells.append((x, y, row[k]))
    if order == "column":
        cells.sort(key=lambda cell: cell[0])
    queries = [{"code": "E17", "value": None}]
    if not control:
        queries = [
            {
                "code": row[0],
                "value": row[1],
                "anchors": [
                    (22 + 170 * columns.index(0), 255 - 33 * i),
                    (22 + 170 * columns.index(1), 255 - 33 * i),
                    (22 + 170 * columns.index(1), 255),
                ],
            }
            for i, row in enumerate(grid[1:], 1)
        ]
    return {
        "lang": lang,
        "order": order,
        "control": control,
        "rotation": 90 if control == "rotated" else 0,
        "font": "Helvetica" if en else "STSong-Light",
        "size": 16,
        "cells": cells,
        "field": headings[1],
        "queries": queries,
    }


def _manifest():
    cases = []
    for lang in ("en", "zh"):
        for order in ("row", "column"):
            for columns in ((0, 1), (1, 0), (2, 0, 1), (3, 1, 2, 0)):
                cases.append(_case(lang, order, columns))
            cases.extend(_case(lang, order, (0, 1, 2), name) for name in _NEGATIVES)
    return {"protocol": PROTOCOL, "size": SIZE, "cases": cases}


def _digest(data):
    return hashlib.sha256(
        json.dumps(data, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _draw(path, case):
    source = io.BytesIO()
    canvas = Canvas(source, pagesize=SIZE, invariant=1)
    canvas.setFont(case["font"], case["size"])
    for x, y, text in case["cells"]:
        canvas.drawString(x, y, text)
    canvas.showPage()
    canvas.save()
    if case["rotation"]:
        page = PdfReader(source).pages[0]
        page.rotate(case["rotation"])
        writer = PdfWriter()
        writer.add_page(page)
        writer.write(path)
    else:
        path.write_bytes(source.getvalue())


def _tokens(text, code, field):
    """A stricter control than reading key-value lines alone. Require a rectangular token grid."""
    rows = [line.split() for line in text.splitlines() if line.strip()]
    if len(rows) < 2 or any(len(row) != len(rows[0]) for row in rows):
        return None
    heading = rows[0]
    cols = [j for j, k in enumerate(heading) if k in ("Code", "故障码", "SKU")]
    if len(cols) != 1 or heading.count(field) != 1:
        return None
    selected = [r[heading.index(field)] for r in rows[1:] if r[cols[0]].lower() == code.lower()]
    return selected[0] if len(selected) == 1 else None


def _lines(text, code, field):
    lines = []
    offset = 0
    for line in text.splitlines(keepends=True):
        lines.append((offset, line.rstrip("\r\n")))
        offset += len(line)
    matches, missing = fields_for_record(lines, field, code)
    return matches[0][1] if len(matches) == 1 and not missing else None


def _cited(hit, query, field, citation):
    """Compare exact offsets and the known drawing anchors, without using PDF character boxes."""
    table = citation.get("table")
    if not table or citation["evidence_id"] != hit["id"] or citation["page"] != 1:
        return False
    header = table["header"]
    slices = [
        (citation["code_start"], citation["code_end"], query["code"], table["code_quad"]),
        (citation["quote_start"], citation["quote_end"], query["value"], table["value_quad"]),
        (header["quote_start"], header["quote_end"], field, header["quad"]),
    ]
    if (
        citation["code"] != query["code"]
        or citation["quote"] != query["value"]
        or header["quote"] != field
    ):
        return False
    for (start, end, text, quad), (x, y) in zip(slices, query["anchors"], strict=True):
        if hit["text"][start:end] != text:
            return False
        if abs(quad[0][0] * SIZE[0] - x) > 6 or abs((1 - quad[2][1]) * SIZE[1] - y) > 6:
            return False
    return True


def _count(counter, target, value):
    if target is None:
        counter["rejected" if value is None else "false_answers"] += 1
    elif value is None:
        counter["missed"] += 1
    else:
        counter["correct" if value == target else "incorrect"] += 1


def _run(root, kb, data):
    results = {
        k: Counter({m: 0 for m in ("correct", "incorrect", "missed", "rejected", "false_answers")})
        for k in ("literal_lines", "whitespace_rows", "review")
    }
    cited = 0
    times = []
    for i, case in enumerate(data["cases"]):
        path = root / f"table-{i}.pdf"
        _draw(path, case)
        doc = kb.ingest(EDITOR, path, "manuals", tags=["Model-X", "v2"])
        [hit] = kb.segments(READER, doc["id"])
        for query in case["queries"]:
            code, field, value = query["code"], case["field"], query["value"]
            _count(results["literal_lines"], value, _lines(hit["text"], code, field))
            _count(results["whitespace_rows"], value, _tokens(hit["text"], code, field))
            req = ReviewRequest(
                evidence_ids=[hit["id"]], code=code, field=field, required_tags=["Model-X", "v2"]
            )
            start = time.perf_counter_ns()
            check = review_evidence(kb, READER, req)
            elapsed = time.perf_counter_ns() - start
            if value is not None:
                times.append(elapsed)
            result = None
            if check["status"] == "consistent":
                [citation] = check["citations"]
                result = citation["value"]
                if value is not None and result == value and _cited(hit, query, field, citation):
                    cited += 1
            _count(results["review"], value, result)
    return {
        "positive_queries": len(times),
        "controls": sum(1 for c in data["cases"] if c["control"]),
        "methods": results,
        "correct_with_source_offsets_and_geometry": cited,
        "positive_review_ms": {
            "p50": round(median(times) / 1e6, 4),
            "p95": round(sorted(times)[math.ceil(0.95 * len(times)) - 1] / 1e6, 4),
        },
    }


def evaluate(*, embed=False):
    data = _manifest()
    if _digest(data) != DIGEST:
        raise ValueError("PDF table fixture checksum mismatch")
    if embed:
        data["protocol"] = "omnimind-pdf-tables-v1-embedded"
        data["font_sha256"] = EMBEDDED_SHA256
        data["cases"] = [embedded_cjk(c) for c in data["cases"]]
    else:
        pdfmetrics.registerFont(cidfonts.UnicodeCIDFont("STSong-Light"))
    config = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    config.update(OMNIMIND_AUDIO_MODE="off", OMNIMIND_ENCODER="local", OMNIMIND_OCR="0")
    with patch.dict(os.environ, config, clear=True), tempfile.TemporaryDirectory() as td:
        root = Path(td)
        with closing(KnowledgeBase(root / "catalog")) as kb:
            return {
                "protocol": data["protocol"],
                **({"font_sha256": EMBEDDED_SHA256, "base_sha256": DIGEST} if embed else {}),
                "synthetic": True,
                "manifest_sha256": _digest(data),
                "omnimind": __version__,
                "platform": platform.system(),
                "python": platform.python_version(),
                "libraries": {
                    name: version(name) for name in ("reportlab", "pypdf", "pypdfium2", "pillow")
                },
                **_run(root, kb, data),
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--embedded-cjk", action="store_true", help="Embed the fixed Chinese font")
    args = parser.parse_args()
    data = json.dumps(evaluate(embed=args.embedded_cjk), sort_keys=True, allow_nan=False, indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(data + "\n", encoding="utf8", newline="\n")
    else:
        print(data)


if __name__ == "__main__":
    main()
