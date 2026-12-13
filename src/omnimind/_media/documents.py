"""Static, page-addressable document readers. No Office or browser runtime needed."""

from __future__ import annotations

import math
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path
from threading import Lock
from zipfile import ZipFile

from PIL import Image, UnidentifiedImageError

from ..types import Segment
from .common import Limits, MediaError, check_size, jpeg, preview, raster, rgb_bytes
from .text import chunks

# PDFium is process-global and not thread safe, even between independent pages.
_PDF_LOCK = Lock()
_RASTERS = ("JPEG", "PNG", "WEBP", "GIF", "BMP", "TIFF", "AVIF")


def read_image(path: Path, limits: Limits, *, rgb_images: bool = False) -> Iterator[Segment]:
    with Image.open(path, formats=_RASTERS) as image:
        check_size(*image.size, limits)
        pages = getattr(image, "n_frames", 1) if image.format == "TIFF" else 1
        if pages > limits.pages:
            raise MediaError("Image page budget exceeded")
        for i in range(pages):
            image.seek(i)
            meta = {"width": image.width, "height": image.height, "format": image.format}
            pixels = raster(image.copy() if pages > 1 else image, limits)
            yield Segment(
                modality="image",
                page=i + 1 if pages > 1 else None,
                image=preview(pixels),
                encoder_image=rgb_bytes(pixels) if rgb_images else None,
                meta=meta,
            )


def _pdf_page(doc, index: int, limits: Limits) -> tuple[bytes, str, dict]:
    """Use bounded page extraction for UTF-16 surrogate pairs and rotated glyphs."""
    page = doc[index]
    try:
        w, h = page.get_size()
        if not (0 < w < 1_000_000 and 0 < h < 1_000_000):
            raise MediaError("Invalid PDF page geometry")
        scale = min(limits.preview_edge / max(w, h), 3.0)
        check_size(math.ceil(w * scale), math.ceil(h * scale), limits)
        tp = page.get_textpage()
        try:
            if tp.count_chars() > min(limits.text_chars, 1_000_000):
                raise MediaError("PDF text layer too large")
            text = tp.get_text_bounded().replace("\r\n", "\n")
        finally:
            tp.close()
        bitmap = page.render(scale=scale)
        try:
            preview = jpeg(bitmap.to_pil(), limits)
        finally:
            bitmap.close()
        return preview, text, {"width_pt": w, "height_pt": h, "kind": "pdf_page"}
    finally:
        page.close()


def read_pdf(path: Path, limits: Limits) -> Iterator[Segment]:
    import pypdfium2 as pdfium

    with _PDF_LOCK:
        doc = pdfium.PdfDocument(path)
    try:
        with _PDF_LOCK:
            n = len(doc)
        if n > limits.pages:
            raise MediaError("PDF page budget exceeded")
        for i in range(n):
            with _PDF_LOCK:
                preview, body, info = _pdf_page(doc, i, limits)
            if not body.strip():
                yield Segment(modality="pdf", page=i + 1, image=preview, meta=info)
            else:
                for part in chunks(body, page=i + 1, meta=info, width=1800):
                    part.modality, part.image = "pdf", preview
                    yield part
    finally:
        with _PDF_LOCK:
            doc.close()


def _pictures(items: Iterator[bytes], *, limits: Limits, page: int | None, meta: dict):
    for i, blob in enumerate(items):
        try:
            with Image.open(BytesIO(blob), formats=_RASTERS) as im:
                yield Segment(
                    modality="image",
                    image=jpeg(im, limits),
                    page=page,
                    meta={**meta, "picture": i + 1},
                )
        except UnidentifiedImageError:
            # Office documents may also use unsupported vector formats such as WMF.
            continue


def _read_docx(path: Path, limits: Limits) -> Iterator[Segment]:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table

    doc = Document(path)
    section: list[str] = []
    section_at = 1

    def flush():
        yield from chunks("\n".join(section), meta={"kind": "docx", "block": section_at})
        section.clear()

    size = 0
    for index, block in enumerate(doc.iter_inner_content(), start=1):
        if index > limits.rows:
            raise MediaError("DOCX block budget exceeded")
        if isinstance(block, Table):
            # Iterate XML cells directly instead of rebuilding merged rows for every cell.
            lines = [
                "\t".join(
                    "".join(t.text or "" for t in cell.xpath(".//w:t")) for cell in row.tc_lst
                )
                for row in block._tbl.tr_lst
            ]
            body = "\n".join(lines)
        else:
            body = block.text
        ids = [ref.get(qn("r:embed")) for ref in block._element.xpath(".//a:blip")]
        if size and (size + len(body) > 1400 or ids):
            yield from flush()
            size = 0
        if not size:
            section_at = index
        if body.strip():
            section.append(body)
            size += len(body) + 1
        if ids:
            yield from _pictures(
                (doc.part.related_parts[key].blob for key in ids if key in doc.part.related_parts),
                limits=limits,
                page=None,
                meta={"kind": "docx", "block": index},
            )
    yield from flush()


def _read_pptx(path: Path, limits: Limits) -> Iterator[Segment]:
    from pptx import Presentation
    from pptx.enum.shapes import MSO_SHAPE_TYPE

    def shapes_in(shapes, depth=0):
        if depth > 32:
            raise MediaError("Presentation nested too deeply")
        for shape in shapes:
            if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
                yield from shapes_in(shape.shapes, depth + 1)
            else:
                yield shape

    deck = Presentation(path)
    if len(deck.slides) > limits.pages:
        raise MediaError("Slide budget exceeded")
    for i, slide in enumerate(deck.slides, start=1):
        parts, pictures = [], []
        for shape in shapes_in(slide.shapes):
            if shape.has_text_frame:
                parts.append(shape.text)
            if shape.has_table:
                parts.extend("\t".join(c.text for c in row.cells) for row in shape.table.rows)
            if shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
                pictures.append(shape.image.blob)
        yield from chunks("\n".join(parts), page=i, meta={"kind": "slide"})
        yield from _pictures(iter(pictures), limits=limits, page=i, meta={"kind": "slide"})


def _read_xlsx(path: Path, limits: Limits) -> Iterator[Segment]:
    from openpyxl import load_workbook

    book = load_workbook(path, read_only=True, data_only=True, keep_links=False)
    rows = 0
    try:
        for sheet in book.worksheets:
            if sheet.sheet_state != "visible":
                continue
            # Ignore inaccurate dimension hints, count actual row numbers and preserve gaps.
            sheet.reset_dimensions()
            batch: list[str] = []
            size = 0
            first = last = 0

            def flush(sheet=sheet, batch=batch, first_row=None, last_row=None):
                yield from chunks(
                    "\n".join(batch),
                    meta={
                        "kind": "sheet",
                        "sheet": sheet.title,
                        "row_start": first_row,
                        "row_end": last_row,
                    },
                )
                batch.clear()

            for row_num, row in enumerate(sheet.iter_rows(values_only=True), start=1):
                rows += 1
                if rows > limits.rows:
                    raise MediaError("Spreadsheet row budget exceeded")
                line = "\t".join("" if c is None else str(c) for c in row).rstrip()
                if not line:
                    continue
                if size and size + len(line) > 1000:
                    yield from flush(first_row=first, last_row=last)
                    size = 0
                if not batch:
                    first = row_num
                last = row_num
                batch.append(line)
                size += len(line) + 1
            yield from flush(first_row=first, last_row=last)
    finally:
        book.close()


def read_office(path: Path, limits: Limits) -> Iterator[Segment]:
    """Only support zipped OOXML. No legacy binaries, macros, formulas or external fetches."""
    if path.stat().st_size > limits.archive_bytes:
        raise MediaError("Office file exceeds byte budget")
    with ZipFile(path) as document:
        parts = document.infolist()
        if (
            len(parts) > limits.archive_entries
            or sum(p.file_size for p in parts) > limits.archive_bytes
            or any(p.flag_bits & 1 for p in parts)
        ):
            raise MediaError("Office document encrypted or outside archive budgets")
    handler = {".docx": _read_docx, ".xlsx": _read_xlsx, ".pptx": _read_pptx}
    yield from handler[path.suffix.lower()](path, limits)
