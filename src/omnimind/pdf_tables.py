"""Read one literal field from an unambiguous, single-block native PDF table."""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass
from statistics import median
from typing import TYPE_CHECKING

from .record_fields import CODE_PATTERN
from .regions import _pdf_regions

if TYPE_CHECKING:
    from .storage import Catalog
    from .types import Principal

_MAX_BYTES = 16 * 1024**2
_MAX_CHARS = 1800
_IDENTIFIER = re.compile(CODE_PATTERN)
_HEADER = re.compile(
    r"(?:code|id|sku|dtc|(?:error|fault|alarm|product|item|device|part) (?:code|id)|"
    r"(?:故障|错误|告警|报警|异常)(?:码|代码|编号)|(?:产品|设备|物料|条目|商品)?(?:编号|编码)|货号|料号)",
    re.ASCII | re.IGNORECASE,
)
_EMPTY = {"-", "–", "—", "/", "n/a", "null", "暂无", "未知", "未填"}


@dataclass(frozen=True, slots=True)
class _Cell:
    region: dict
    left: float
    right: float
    center_y: float
    height: float

    @property
    def text(self):
        return self.region["quote"]


def _rows(regions, width, height):
    """Require a regular grid, with no guessing about missing or wrapped cells."""
    if not 4 <= len(regions) <= 128:
        return []
    cells = []
    for region in regions:
        (x, y), _, (x2, y2), _ = region["quad"]
        cell = _Cell(region, x * width, x2 * width, (y + y2) * height / 2, (y2 - y) * height)
        if len(cell.text) > 160 or not cell.text.isprintable() or cell.text.casefold() in _EMPTY:
            return []
        cells.append(cell)

    # Tolerances follow the printed glyph size, independent of the preview scale.
    unit = median(cell.height for cell in cells)
    if unit < 1 or any(not 0.5 * unit <= c.height <= 1.75 * unit for c in cells):
        return []
    rows = []
    for cell in sorted(cells, key=lambda c: c.center_y):
        if not rows or cell.center_y - rows[-1][0].center_y > 0.4 * unit:
            rows.append([])
        rows[-1].append(cell)
    if not 2 <= len(rows) <= 32 or not 2 <= len(rows[0]) <= 8:
        return []
    if any(len(row) != len(rows[0]) for row in rows):
        return []

    centers = [median(c.center_y for c in row) for row in rows]
    gaps = [b - a for a, b in zip(centers, centers[1:], strict=False)]
    if min(gaps) < 1.35 * unit or max(gaps) > 6 * unit or max(gaps) > 1.75 * min(gaps):
        return []
    for row in rows:
        row.sort(key=lambda c: c.left)
    previous = None
    for col in zip(*rows, strict=True):
        if previous is not None and min(c.left for c in col) - previous < 1.25 * unit:
            return []
        previous = max(c.right for c in col)
        # All cells in a column must align at one shared edge or center.
        anchors = (
            [c.left for c in col],
            [c.right for c in col],
            [(c.left + c.right) / 2 for c in col],
        )
        if min(max(a) - min(a) for a in anchors) > 0.5 * unit:
            return []
    return rows


def _bind(rows, code, field):
    if not rows:
        return None
    names = [cell.text for cell in rows[0]]
    headers = [" ".join(name.split()) for name in names]
    keys = {name.casefold() for name in headers}
    if len(keys) != len(names) or field not in names:
        return None
    code_cols = [i for i, k in enumerate(headers) if _HEADER.fullmatch(k)]
    target_col = names.index(field)
    if len(code_cols) != 1 or code_cols[0] == target_col:
        return None
    key_col = code_cols[0]
    records = {}
    for row in rows[1:]:
        raw = row[key_col].text
        key = raw.lower()
        if (
            not 2 <= len(raw) <= 64
            or not _IDENTIFIER.fullmatch(raw)
            or key in records
            or key in keys
        ):
            return None
        records[key] = row
    selected = records.get(code.lower())
    if selected is None:
        return None

    anchor = selected[key_col].region
    value = selected[target_col].region
    header = rows[0][target_col].region
    if value["quote"].startswith((":", "：", "=")):
        return None
    return {
        "value": value["quote"],
        "quote": value["quote"],
        "quote_start": value["quote_start"],
        "quote_end": value["quote_end"],
        "code": anchor["quote"],
        "code_start": anchor["quote_start"],
        "code_end": anchor["quote_end"],
        "table": {
            "header": {k: header[k] for k in ("quote", "quote_start", "quote_end", "quad")},
            "code_quad": anchor["quad"],
            "value_quad": value["quad"],
        },
    }


def _stamp(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def pdf_table_field(
    kb: Catalog, who: Principal, hit: dict, *, code: str, field: str
) -> dict | None:
    """Use only a current, readable PDF hit after the ordinary line check has failed."""
    if hit["modality"] != "pdf" or not code or not field:
        return None
    meta = hit["meta"]
    left, right = meta.get("char_start"), meta.get("char_end")
    if (
        type(left) is not int
        or type(right) is not int
        or not 0 <= left < right
        or not 0 < right - left <= min(_MAX_CHARS, len(hit["text"]))
    ):
        return None
    native = hit["text"][: right - left]
    if (
        field not in native
        or sum(m[0].lower() == code.lower() for m in _IDENTIFIER.finditer(native)) != 1
    ):
        return None
    checked = kb.evidence(who, hit["id"])
    if not checked["is_current"] or any(
        hit[k] != checked[k] for k in ("text", "document_id", "page", "meta")
    ):
        return None
    doc = kb.document(who, checked["document_id"])
    if doc["retired_at"] is not None or not 0 < doc["size"] <= _MAX_BYTES:
        return None
    # No writer lock. Verify a bounded in-memory snapshot and the corresponding
    # indexed preview; reject a replacement/deletion during the read.
    path = kb.content(who, doc["id"])
    try:
        with path.open("rb") as f:
            stamp = _stamp(os.fstat(f.fileno()))
            if stamp[2] != doc["size"]:
                return None
            data = f.read(doc["size"] + 1)
        if len(data) != doc["size"] or hashlib.sha256(data).hexdigest() != doc["sha256"]:
            return None
        regions = _pdf_regions(
            data, kb.preview(who, checked["id"]), checked, 0, right - left, table=True
        )
        if not regions or stamp != _stamp(path.stat()):
            return None
    except OSError:
        return None
    if kb.document(who, doc["id"])["retired_at"] is not None:
        return None
    return _bind(_rows(regions, meta["width_pt"], meta["height_pt"]), code, field)
