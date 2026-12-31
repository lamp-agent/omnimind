"""Locate an exact citation on an authorized PDF or OCR preview."""

from __future__ import annotations

import ctypes
import math
from collections import defaultdict
from contextlib import closing
from io import BytesIO
from typing import TYPE_CHECKING, Self

import pypdfium2 as pdfium
import pypdfium2.raw as raw
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ._media.common import Limits
from ._media.documents import _PDF_LOCK, _pdf_page
from .enrich import _key, _merged

if TYPE_CHECKING:
    from .storage import Catalog
    from .types import Principal


# Bound per-request work while holding the process-wide PDFium lock.
_MAX_PAGE_CHARS = 100_000
_MAX_REGIONS = 128
_DEVICE = 1_000_000


class RegionRequest(BaseModel):
    """An exact slice of one evidence segment. Offsets count Unicode code points."""

    model_config = ConfigDict(extra="forbid", strict=True)
    quote: str = Field(min_length=1, max_length=512, pattern=r"\S")
    quote_start: int | None = Field(None, ge=0)
    quote_end: int | None = Field(None, gt=0)

    @model_validator(mode="after")
    def check_offsets(self) -> Self:
        if (self.quote_start is None) != (self.quote_end is None):
            raise ValueError("Supply both offsets or neither")
        if self.quote_start is not None and self.quote_start + len(self.quote) != self.quote_end:
            raise ValueError("Offsets must span the quoted text")
        return self


class _Ambiguous(Exception):
    """A literal or an OCR line corresponds to more than one location."""


def _slice(text: str, request: RegionRequest) -> tuple[int, int] | None:
    if request.quote_start is not None:
        start, end = request.quote_start, request.quote_end
        return (start, end) if text[start:end] == request.quote else None
    start = text.find(request.quote)
    if start == -1:
        return None
    if text.find(request.quote, start + 1) != -1:
        raise _Ambiguous
    return start, start + len(request.quote)


def _region(source, text, start, end, quad):
    return {
        "source": source,
        "quote": text[start:end],
        "quote_start": start,
        "quote_end": end,
        "quad": quad,
    }


def _valid_quad(quad) -> bool:
    if not isinstance(quad, list) or len(quad) != 4:
        return False
    for point in quad:
        if (
            not isinstance(point, list)
            or len(point) != 2
            or any(type(v) not in (float, int) or not 0 <= v <= 1 for v in point)
        ):
            return False
    for i, (x, y) in enumerate(quad):
        a, b = quad[i - 1]
        c, d = quad[(i + 1) % 4]
        # OCR provides four clockwise corners in the top-left coordinate system.
        if (x - a) * (d - y) <= (y - b) * (c - x):
            return False
    return True


def _ocr_regions(hit, start, end, native_length, *, anchored):
    text, meta = hit["text"], hit["meta"]
    ocr, rows = meta.get("ocr"), meta.get("ocr_regions")
    if (
        not isinstance(ocr, str)
        or not 0 < len(ocr) <= _MAX_PAGE_CHARS
        or not isinstance(rows, list)
        or len(rows) > 8192
    ):
        return []
    # Rebuild the indexed OCR prefix with the ingestion deduplicator. A generated
    # caption may contain the same phrase but cannot establish a location.
    prefix = _merged(text[:native_length], ocr.splitlines())
    offset = native_length + int(native_length > 0)
    if (
        start < offset
        or end > len(prefix)
        or not (text == prefix or text.startswith(prefix + "\n"))
    ):
        return []
    by_line = defaultdict(list)
    # Ingestion folds case and whitespace and may omit an OCR line already
    # present inside a longer one. Its quadrilateral can still be distinct.
    seen_quote = False
    for row in rows:
        if isinstance(row, dict) and isinstance(row.get("text"), str):
            by_line[_key(row["text"])].append(row)
            if not anchored and text[start:end] in row["text"]:
                if seen_quote:
                    raise _Ambiguous
                seen_quote = True
    located = []
    for line in prefix[offset:].split("\n"):
        left, right = max(start, offset), min(end, offset + len(line))
        offset += len(line) + 1
        if left >= right:
            continue
        snippet = text[left:right]
        left += len(snippet) - len(snippet.lstrip())
        right -= len(snippet) - len(snippet.rstrip())
        if left >= right:
            continue
        matches = by_line[_key(line)]
        if not matches:
            return []
        if len(matches) > 1:
            raise _Ambiguous
        row = matches[0]
        if (
            row["text"] != line
            or type(row.get("score")) not in (float, int)
            or not 0.60 <= row["score"] <= 1
            or not _valid_quad(row.get("quad"))
        ):
            return []
        located.append(_region("ocr", text, left, right, row["quad"]))
    return located


def _point(page, x, y):
    # Use the same additional rotation (zero) and uncropped canvas as page.render().
    # PDFium applies the PDF's own rotation and CropBox in this transform.
    dx, dy = ctypes.c_int(), ctypes.c_int()
    if not raw.FPDF_PageToDevice(page, 0, 0, _DEVICE, _DEVICE, 0, x, y, dx, dy):
        raise ValueError("Invalid PDF transform")
    return [max(0, min(1, v.value / _DEVICE)) for v in (dx, dy)]


def _native_quad(page, bounds):
    a, b, c, d = bounds
    x, y = _point(page, a, b)
    x2, y2 = _point(page, c, d)
    x, x2 = sorted((x, x2))
    y, y2 = sorted((y, y2))
    if x >= x2 or y >= y2:
        raise ValueError("Empty PDF bounds")
    return [[x, y], [x2, y], [x2, y2], [x, y2]]


def _glyph_indices(tp, body, start, end):
    """Align bounded Unicode text with PDFium's unbounded internal character list."""
    n = tp.count_chars()
    if not 0 < n <= _MAX_PAGE_CHARS:
        return []
    chars = "".join(chr(raw.FPDFText_GetUnicode(tp, i)) for i in range(n))
    plain = chars.replace("\r\n", "\n")
    left = plain.find(body)
    if left < 0:
        # PDFium can insert breaks between adjacent CJK cells in the character
        # list while omitting them in bounded text. Only accept an exact match of
        # the *entire* ordered non-whitespace sequence. No fuzzy span alignment.
        if "".join(plain.split()) != "".join(body.split()):
            return []
        indexes = iter(i for i, char in enumerate(chars) if not char.isspace())
        return [next(indexes) if not char.isspace() else -1 for char in body][start:end]
    if plain.find(body, left + 1) >= 0:
        return []
    # A cropped page can exclude text before or after the visible portion.
    # Never assume normalized Python string indexes are PDFium char indexes.
    indexes = [i for i in range(n) if not chars.startswith("\r\n", i)]
    return indexes[left + start : left + end]


def _adjacent(previous, current, axis):
    # Work in page coordinates. A wide gap in a table stays unmarked.
    cross = 1 - axis
    height = max(b[cross + 2] - b[cross] for b in (previous, current))
    overlap = min(previous[cross + 2], current[cross + 2]) - max(previous[cross], current[cross])
    gap = max(previous[axis], current[axis]) - min(previous[axis + 2], current[axis + 2])
    return overlap >= -0.1 * height and gap <= 1.5 * height


def _glyph_regions(page, tp, body, hit, start, end, *, table=False):
    if table and page.get_rotation() != 0:
        return []
    text = hit["text"]
    offset = hit["meta"]["char_start"]
    indices = _glyph_indices(tp, body, offset + start, offset + end)
    if len(indices) != end - start:
        return []
    runs = []
    previous = previous_axis = None
    for pos, idx in enumerate(indices, start):
        if text[pos].isspace():
            if text[pos] in "\r\n":
                previous = None
            continue
        # Invisible text and glyphs used only for clipping need not be printed.
        if hasattr(raw, "FPDFText_GetTextObject"):
            obj = raw.FPDFText_GetTextObject(tp, idx)
            if not obj or raw.FPDFTextObj_GetTextRenderMode(obj) not in (0, 1, 2, 4, 5, 6):
                return []
        box = tp.get_charbox(idx)
        if not all(map(math.isfinite, box)) or box[0] >= box[2] or box[1] >= box[3]:
            return []
        angle = raw.FPDFText_GetCharAngle(tp, idx)
        if table and not math.cos(angle) > 0.9999999:
            return []
        axis = 0 if abs(math.cos(angle)) > 0.99 else 1 if abs(math.sin(angle)) > 0.99 else None
        if (
            previous is not None
            and axis is not None
            and previous_axis == axis
            and _adjacent(previous, box, axis)
        ):
            left, _, (x, y, x2, y2) = runs[-1]
            runs[-1] = (
                left,
                pos + 1,
                (min(x, box[0]), min(y, box[1]), max(x2, box[2]), max(y2, box[3])),
            )
        else:
            if len(runs) >= _MAX_REGIONS:
                return []
            runs.append((pos, pos + 1, box))
        previous, previous_axis = box, axis
    return [_region("native", text, a, b, _native_quad(page, box)) for a, b, box in runs]


def _pdf_regions(path, preview, hit, start, end, *, table=False):
    meta = hit["meta"]
    page_number = hit["page"]
    if type(page_number) is not int or page_number <= 0:
        return []
    try:
        with _PDF_LOCK, closing(pdfium.PdfDocument(path)) as doc:
            if page_number > len(doc):
                return []
            # Reuse the exact ingestion renderer. A changed PDF, preview or index
            # must not cause a precise-looking highlight over the wrong pixels.
            limits = Limits(text_chars=4096 if table else _MAX_PAGE_CHARS)
            jpeg, body, source = _pdf_page(doc, page_number - 1, limits)
            left, right = meta["char_start"], meta["char_end"]
            if preview != jpeg or body[left:right] != hit["text"][: right - left]:
                return []
            if table and (
                body.strip() != hit["text"][start:end]
                or any(source[k] != meta.get(k) for k in ("width_pt", "height_pt"))
            ):
                return []
            with closing(doc[page_number - 1]) as page, closing(page.get_textpage()) as tp:
                regions = _glyph_regions(page, tp, body, hit, start, end, table=table)
        # Blank or completely occluded glyphs may have valid text coordinates.
        # Require some contrast at the stored preview's actual display resolution.
        with Image.open(BytesIO(jpeg)) as image:
            for region in regions:
                (x, y), _, (x2, y2), _ = region["quad"]
                bounds = (
                    max(0, math.floor(x * image.width) - 1),
                    max(0, math.floor(y * image.height) - 1),
                    min(image.width, math.ceil(x2 * image.width) + 1),
                    min(image.height, math.ceil(y2 * image.height) + 1),
                )
                if all(a == b for a, b in image.crop(bounds).getextrema()):
                    return []
        return regions
    except (OSError, pdfium.PdfiumError, ValueError, OverflowError):
        return []


def _locate(kb, who, hit, request):
    if hit["modality"] not in ("pdf", "image"):
        return []
    positions = _slice(hit["text"], request)
    if positions is None:
        return []
    start, end = positions
    meta = hit["meta"]
    a, b = meta.get("char_start"), meta.get("char_end")
    native_length = 0
    if a is not None or b is not None:
        if (
            hit["modality"] != "pdf"
            or type(a) is not int
            or type(b) is not int
            or not 0 <= a < b
            or b - a > len(hit["text"])
        ):
            return []
        native_length = b - a
    if end <= native_length:
        return _pdf_regions(
            kb.content(who, hit["document_id"]), kb.preview(who, hit["id"]), hit, start, end
        )
    return _ocr_regions(hit, start, end, native_length, anchored=request.quote_start is not None)


def locate_regions(kb: Catalog, who: Principal, evidence_id: str, request: RegionRequest) -> dict:
    """Locate only the caller's exact citation. Never fall back to a different revision."""
    hit = kb.evidence(who, evidence_id)
    try:
        regions = _locate(kb, who, hit, request)
        if len(regions) > _MAX_REGIONS:
            regions = []
        status = "located" if regions else "unavailable"
    except _Ambiguous:
        status, regions = "ambiguous", []
    return {
        "evidence_id": hit["id"],
        "document_id": hit["document_id"],
        "version": hit["version"],
        "page": hit["page"],
        "is_current": hit["is_current"],
        "status": status,
        "regions": regions,
    }
