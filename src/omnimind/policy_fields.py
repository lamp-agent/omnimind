"""Read literal policy entries and their date bounds from one authorized text segment."""

from __future__ import annotations

import re
from collections.abc import Iterator
from datetime import date
from typing import NamedTuple

from .record_fields import CODE_PATTERN

_DIMENSIONS = {
    "制度编号": "code",
    "policy id": "code",
    "适用部门": "department",
    "department": "department",
    "生效日期": "effective_from",
    "effective from": "effective_from",
    "有效期至": "effective_through",
    "effective through": "effective_through",
    "失效日期": "expires_on",
    "expires on": "expires_on",
}
_CODE = re.compile(CODE_PATTERN)
_DAY = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}")
_LINE = re.compile(r"([^\r\n]*)(?:\r\n?|\n|\Z)")
_SEPARATOR = re.compile(r"[:：]")
# A literal clock is the only embedded separator in this short record format.
_CLOCK = re.compile(r"(?<![0-9])(?:[01][0-9]|2[0-3])[:：][0-5][0-9](?![0-9])")
_ASSIGNMENT = re.compile(r"[:：=＝]")
# A Chinese conjunction alone can be part of a name. Require an organizational suffix.
_DEPT_SEPARATOR = (
    r"[,，、;；|｜/／&＆+＋]|\s+(?i:or|and)\s+"
    r"|(?:(?<=[部处室科组局院所办队])|(?<=中心))\s*(?:以及|[及和与或])(?=\s*\S)"
)
_OUTPUT = re.compile(r"^(?:字段|value)\.", re.IGNORECASE)
_OPEN = {"长期有效", "open-ended"}


class PolicyMatch(NamedTuple):
    found_code: bool
    applicable: list[dict]


def is_reserved_field(name: str) -> bool:
    """The applicability columns cannot be requested as custom fields."""
    return " ".join(name.lower().split()) in _DIMENSIONS


def _check_code(code: str) -> None:
    if not 2 <= len(code) <= 64 or not _CODE.fullmatch(code):
        raise ValueError("Invalid policy identifier")


def _check_name(name: str) -> None:
    if (
        not 1 <= len(name) <= 64
        or name != name.strip()
        or not name.isprintable()
        or _ASSIGNMENT.search(name)
    ):
        raise ValueError("Invalid policy field name")


def _day(value: str) -> date:
    # date.fromisoformat alone also accepts compact dates and ISO week dates.
    if not _DAY.fullmatch(value):
        raise ValueError("Expected a YYYY-MM-DD calendar date")
    try:
        return date.fromisoformat(value)
    except ValueError:
        raise ValueError("Invalid policy calendar date") from None


def _records(text: str) -> Iterator[tuple[dict, dict]]:
    scope, fields, seen = {}, {}, set()
    single_field = False
    # Preserve the stored Unicode offsets even for mixed CRLF and LF line endings.
    for match in _LINE.finditer(text):
        quote = match[1]
        if not quote.strip():
            if scope:
                yield scope, fields
                scope, fields, seen = {}, {}, set()
                single_field = False
            continue
        parts = _SEPARATOR.split(quote, maxsplit=1)
        if len(parts) != 2:
            raise ValueError("Expected a separate policy field on each line")
        name, value = (part.strip() for part in parts)
        _check_name(name)
        kind = _DIMENSIONS.get(name.lower())
        if not kind and is_reserved_field(name):
            raise ValueError("Ambiguous policy field label")
        if not scope and kind != "code":
            raise ValueError("Each policy entry must begin with a policy identifier")
        if (
            not value
            or not value.isprintable()
            or _ASSIGNMENT.search(_CLOCK.sub("", value))
            or len(value) > (80 if kind == "department" else 160)
        ):
            raise ValueError("Expected one explicit policy field value")
        if not kind and _OUTPUT.match(name):
            name = _OUTPUT.sub("", name, count=1)
            _check_name(name)
            if is_reserved_field(name) or _OUTPUT.match(name):
                raise ValueError("Invalid output field label")
        elif not kind:
            # An extra label could be an exception, location or other qualifier.
            # Multiple output values must each be explicitly marked as such.
            single_field = True
        if not kind and single_field and fields:
            raise ValueError("Mark every output field in multi-value records")
        if name.casefold() in seen or (kind and kind in scope):
            raise ValueError("Duplicate policy field or missing entry separator")
        seen.add(name.casefold())
        citation = dict(
            value=value, quote=quote, quote_start=match.start(1), quote_end=match.end(1)
        )
        if kind:
            scope[kind] = citation
        else:
            fields[name] = citation


def _in_effect(scope: dict, on: date) -> bool:
    inclusive = "effective_through" in scope
    if inclusive == ("expires_on" in scope):
        raise ValueError("Choose exactly one policy end condition")
    start = _day(scope["effective_from"]["value"])
    value = scope["effective_through" if inclusive else "expires_on"]["value"]
    if inclusive and value.lower() in _OPEN:
        return start <= on
    end = _day(value)
    if end < start or (end == start and not inclusive):
        raise ValueError("Empty or reversed policy interval")
    return start <= on <= end if inclusive else start <= on < end


def parse_policy(text: str, *, code: str, department: str, on: date, field: str) -> PolicyMatch:
    """Distinguish a full ID label match from a mention elsewhere in the text."""
    _check_code(code)
    _check_name(field)
    department = department.strip()
    if not department or not department.isprintable() or len(department) > 80:
        raise ValueError("Invalid policy department")
    if type(on) is not date or is_reserved_field(field) or not text.strip():
        raise ValueError("Expected a calendar date, a custom field and nonempty policy text")
    results = []
    found_code = False
    for scope, fields in _records(text):
        if not {"code", "department", "effective_from"} <= scope.keys() or not fields:
            raise ValueError("Incomplete policy entry")
        identifier = scope["code"]["value"]
        _check_code(identifier)
        # Validate before filtering. A malformed record cannot safely be ruled out.
        effective = _in_effect(scope, on)
        if identifier.lower() != code.lower():
            continue
        found_code = True
        if not effective:
            continue
        label = scope["department"]["value"]
        if label != department:
            # Check both boundaries without splitting names such as R&D.
            if re.search(
                rf"(?:^|{_DEPT_SEPARATOR})\s*{re.escape(department)}\s*(?:$|{_DEPT_SEPARATOR})",
                label,
            ):
                raise ValueError("Split a list of departments into separate policy records")
            continue
        if field not in fields:
            raise ValueError("An applicable policy entry is missing the requested field")
        results.append({**fields[field], "scope": scope})
    return PolicyMatch(found_code, results)
