"""Bind literal fields to explicit record identifiers in one native text segment."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from .record_scope import Declaration, RecordScope

CODE_PATTERN = r"[a-zA-Z0-9]+(?:[._/-][a-zA-Z0-9]+)*"
_CHINESE = (
    r"(?:(?:故障|错误|报错|告警|警告|异常|报警|问题)(?:码|代码|编码|编号|号)|"
    r"(?:产品|商品|物料|设备|工单|条目|记录)?(?:编码|代码|编号)|"
    r"(?:产品|设备)?型号|料号|货号|序列号)"
)
_ENGLISH = (
    r"(?:(?:fault|error|alarm|warning|alert|exception|diagnostic|product|item|device|issue|ticket|part)[ _-]*)?"
    r"(?:code|id|number|no\.?)|sku|model|p/n|serial(?: number)?|s/n|dtc"
)
_LABEL = re.compile(
    rf"(?:(?:{_CHINESE}|{_ENGLISH})(?:[ \t]*[:：=][ \t]*|[ \t]+)|{_CHINESE}(?=[A-Za-z0-9]))",
    re.ASCII | re.IGNORECASE,
)
# Short labels may also introduce prose. Require a code-shaped value with a digit.
_SHORT_LABEL = re.compile(
    r"(?:故障|错误|报错|问题|报警|告警|异常|警告|条目|记录|"
    r"error|err|fault|alarm|warning|alert|exception|item|record)"
    r"[ \t]*[:：=][ \t]*(?=[a-zA-Z0-9._/-]*[0-9])",
    re.ASCII | re.IGNORECASE,
)
# A possible code under a descriptive or qualified heading closes the
# previous record, without assigning ownership to a guessed new code.
_UNCERTAIN_LABEL = re.compile(
    r"(?:故障|错误|告警|异常|警告|报警|报错|提示|显示|fault|error|alarm|warning|exception|alert)"
    r"[^:=：\t|]{0,24}[:：=][ \t]*(?:[a-z][a-z0-9._/-]*[0-9]|[Ａ-Ｚａ-ｚ０-９]+)",
    re.ASCII | re.I,
)
_CODE = re.compile(CODE_PATTERN)
_HEADING = re.compile(r"(?:#{1,6}[ \t]+|[-*+][ \t]+|[0-9]+[.)、][ \t]+)")
_SECTION = re.compile(
    r"(?:第.{1,10}[章节篇部]|附录|(?:section|chapter|appendix)\b|[\[【>*_~`])",
    re.ASCII | re.IGNORECASE,
)
_CELL = re.compile(r"[^|\t]+")
_PAIR = re.compile(r"([^:：=]+)[:：=](.*)")
_SINGLE_PAIR = re.compile(r"[^\t|:：=]+[ \t]*[:：=][ \t]*[^\t|]*")


@dataclass(frozen=True)
class Span:
    """An exact substring with offsets relative to the selected evidence."""

    start: int
    text: str

    @property
    def end(self) -> int:
        return self.start + len(self.text)


@dataclass
class _Record:
    anchor: Span | None = None
    values: list[tuple[Span, str]] = field(default_factory=list)
    declarations: list[Declaration] = field(default_factory=list)
    incomplete: bool = False


def _identifier(cell: Span, target: str | None = None) -> tuple[Span | None, bool]:
    """Identify the owner or flag an ambiguous line, retaining the target if present."""
    text = cell.text.strip()
    origin = cell.start + len(cell.text) - len(cell.text.lstrip())
    heading = _HEADING.match(text)
    left = heading.end() if heading else 0
    right = len(text)
    for opening, closing in (("[", "]"), ("【", "】"), ("**", "**"), ("__", "__"), ("`", "`")):
        if text.startswith(opening, left) and text.endswith(closing):
            left += len(opening)
            right -= len(closing)
            break
    label = _LABEL.match(text, left) or _SHORT_LABEL.match(text, left)
    if label:
        left = label.end()
    code = text[left:right]
    marked = label or any(c.isdigit() for c in code)
    if 2 <= len(code) <= 64 and _CODE.fullmatch(code) and marked:
        return Span(origin + left, code), False
    # In particular, a list such as "Code: E17, E18" has no single owner.
    first = _CODE.match(code)
    uncertain = bool(
        label
        or (first and any(c.isdigit() for c in first[0]))
        or _UNCERTAIN_LABEL.match(text, left)
    )
    if uncertain and target is not None:
        for item in _CODE.finditer(code):
            if item[0].lower() == target:
                return Span(origin + left + item.start(), item[0]), True
    return None, uncertain


def _cells(offset: int, text: str) -> tuple[list[Span], bool]:
    """A table row is independent. Keep the exact field cell for its citation."""
    if "|" not in text and ("\t" not in text.strip() or _SINGLE_PAIR.fullmatch(text.strip())):
        return [Span(offset, text)], False
    cells = []
    for match in _CELL.finditer(text):
        stripped = match[0].strip()
        if stripped:
            cells.append(Span(offset + match.start() + match[0].index(stripped), stripped))
    return cells, True


def fields_for_record(
    lines: Iterable[tuple[int, str]],
    key: str,
    code: str | None,
    *,
    scope: RecordScope | None = None,
) -> tuple[list[tuple[Span, str, Span | None]], bool]:
    """Return citable values and whether any selected record was incomplete."""
    records = []
    active = None
    pending = []
    identifiers = set()
    ambiguous = False
    target = code.lower() if code is not None else None
    for offset, text in lines:
        cells, table = _cells(offset, text)
        if table:
            if active:
                active.declarations.extend(pending)
            active = None
            pending = []
        anchors = []
        declarations = []
        uncertain = False
        for cell in cells:
            if scope is not None:
                declaration = scope.declaration(cell, code)
                if declaration and code is not None:
                    declarations.append(declaration)
                    continue
            anchor, invalid = _identifier(cell, target)
            if anchor:
                identifiers.add(anchor.text.lower())
                anchors.append(anchor)
            uncertain |= invalid
        if uncertain or len(anchors) > 1:
            ambiguous = True
            # An ambiguous row naming the selected code cannot silently
            # disappear beside a complete record. Its own scope still applies.
            for anchor in anchors:
                if anchor.text.lower() == target:
                    records.append(
                        _Record(anchor, declarations=pending + declarations, incomplete=True)
                    )
                    break
            active = None
            pending = []
            continue
        if anchors:
            # Labels immediately preceding the new code belong to the new record.
            active = _Record(anchors[0], declarations=pending + declarations)
            pending = []
            records.append(active)
        elif declarations and not table:
            # Defer attribution until the next code or field. Never carry old labels forward.
            pending.extend(declarations)
        elif (
            table
            or not _PAIR.fullmatch(text)
            or _HEADING.match(text.strip())
            or _SECTION.match(text.strip())
        ):
            # Never carry an identifier through a new section, gap or tabular row.
            if active:
                active.declarations.extend(pending)
            active = None
            pending = []
        if table and not anchors:
            continue
        for cell in cells:
            pair = _PAIR.fullmatch(cell.text)
            if not pair or pair[1].strip(" \t") != key:
                continue
            if active is None:
                if code is not None:
                    continue
                active = _Record()
                records.append(active)
            active.declarations.extend(pending)
            pending = []
            value = pair[2].strip()
            if (
                not value
                or value.startswith(("=", ":", "："))
                or not value.isprintable()
                or len(value) > 160
                or len(cell.text) > 320
            ):
                active.incomplete = True
            else:
                active.values.append((cell, value))
        if table:
            active = None

    if active:
        active.declarations.extend(pending)
    if code is None and (
        ambiguous or len(identifiers) > 1 or (scope is not None and not scope.unbound_is_clear())
    ):
        return [], True
    matches = []
    incomplete = False
    excluded = False
    for record in records:
        if target is not None and (not record.anchor or record.anchor.text.lower() != target):
            continue
        if scope is not None and code is not None:
            decision = scope.bind(record.anchor, record.declarations)
            if decision == "unknown":
                incomplete = True
                continue
            if decision == "other":
                excluded = True
                continue
        incomplete |= record.incomplete or (code is not None and not record.values)
        matches.extend((line, value, record.anchor) for line, value in record.values)
    return matches, incomplete or (not matches and not excluded)
