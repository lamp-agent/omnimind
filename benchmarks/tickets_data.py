"""Local, versioned ticket panels. No user-supplied paths or model settings in a panel."""

from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

PROTOCOL = "omnimind-tickets-v1"
FIXTURE = Path(__file__).with_name("fixtures") / "tickets-v1.json"
SHA256 = "db0d744cd9083fad9c744d00285ec010830e37233c487e22d7bf15b2f55cc7a7"
FIELD = "处理办法"
_MAX_BYTES = 32 * 1024 * 1024
_ID = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,79}$")]
_Tag = Annotated[str, Field(min_length=1, max_length=80, pattern=r"\S")]
_Tags = Annotated[list[_Tag], Field(max_length=8)]
_Body = Annotated[str, Field(min_length=1, max_length=1_000_000, pattern=r"\S")]
_Code = Annotated[
    str, Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9]+(?:[._/-][a-zA-Z0-9]+)*$")
]
_Offset = Annotated[int, Field(ge=0)]
_HEADER = re.compile(
    r"^[ \t]*(?:故障码|错误码|(?:fault |error )?code)[ \t]*[:：=][ \t]*"
    r"([a-zA-Z0-9]+(?:[._/-][a-zA-Z0-9]+)*)[ \t]*\r?$",
    re.MULTILINE | re.IGNORECASE,
)
_LINE = re.compile(r"^[ \t]*处理办法[ \t]*[:：=][ \t]*(.*)$")


class _Input(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", hide_input_in_errors=True)


class Document(_Input):
    source: _ID
    tags: _Tags
    versions: list[_Body] = Field(min_length=1)
    access: Literal["visible", "restricted", "foreign"]


class Evidence(_Input):
    source: _ID
    version: int = Field(ge=1)
    code_start: _Offset
    quote_start: _Offset
    quote_end: _Offset


class Gold(_Input):
    code: _Code | None
    tags: _Tags
    status: Literal["consistent", "insufficient", "conflict"]
    answer: str | None = Field(max_length=160)
    evidence: list[Evidence] = Field(max_length=48)


class Ticket(_Input):
    question: str = Field(min_length=1, max_length=1024, pattern=r"\S")
    gold: Gold


class Group(_Input):
    group: _ID
    documents: list[Document] = Field(min_length=1)
    tickets: list[Ticket] = Field(min_length=1)


class Panel(_Input):
    protocol: Literal["omnimind-tickets-v1"]
    groups: list[Group] = Field(min_length=1)


def split_for(group: str) -> str:
    """Assign the whole product family, including all revisions, before trial selection."""
    digest = hashlib.sha256(f"{PROTOCOL}/{group}".encode()).digest()
    return "holdout" if int.from_bytes(digest, "big") % 5 == 0 else "dev"


def _normalized(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def _validate_tags(tags):
    if len(set(tags)) != len(tags) or any(t.strip() != t or not t.isprintable() for t in tags):
        raise ValueError("Invalid tags")


def field_value(quote):
    match = _LINE.fullmatch(quote)
    value = match[1].strip() if match else ""
    if not value or len(value) > 160 or not value.isprintable() or len(quote) > 320:
        raise ValueError("Invalid reference field line")
    return value


def _reference(doc, ref, code, tags):
    if (
        doc is None
        or not code
        or doc.access != "visible"
        or ref.version != len(doc.versions)
        or not set(tags) <= set(doc.tags)
    ):
        raise ValueError("Gold evidence is not current, visible and in scope")
    text = doc.versions[-1]
    a, b = ref.quote_start, ref.quote_end
    if not (
        0 <= ref.code_start < a < b <= len(text)
        and text[a - 1] == "\n"
        and (b == len(text) or text[b] in "\r\n")
        and "\n" not in text[a:b]
        and "\r" not in text[a:b]
    ):
        raise ValueError("Expected a complete document-relative field line")
    header = None
    for candidate in _HEADER.finditer(text, 0, a):
        header = candidate
    if not header or header.start(1) != ref.code_start or header[1].upper() != code.upper():
        raise ValueError("Field attribution does not match the annotated entry")
    return field_value(text[a:b])


def _validate_target(gold, docs):
    _validate_tags(gold.tags)
    keys = {(r.source, r.code_start, r.quote_start) for r in gold.evidence}
    if len(keys) != len(gold.evidence):
        raise ValueError("Duplicate reference")
    values = {_reference(docs.get(r.source), r, gold.code, gold.tags) for r in gold.evidence}
    if (
        (gold.status == "consistent" and values != {gold.answer})
        or (gold.status != "consistent" and gold.answer is not None)
        or (gold.status == "conflict" and len(values) < 2)
        or (gold.status == "insufficient" and len(values) > 1)
    ):
        raise ValueError("Answer and cited evidence disagree")


def _validate(panel):
    questions, sources, groups = set(), set(), set()
    owners = {}
    for group in panel.groups:
        if group.group in groups:
            raise ValueError("Duplicate family")
        groups.add(group.group)
        docs = {}
        for doc in group.documents:
            if doc.source in sources:
                raise ValueError("Duplicate source")
            sources.add(doc.source)
            docs[doc.source] = doc
            _validate_tags(doc.tags)
            last = None
            for body in doc.versions:
                if body == last or "\x00" in body:
                    raise ValueError("Empty revision change or invalid document")
                last = body
                key = hashlib.sha256(_normalized(body).encode()).digest()
                if owners.setdefault(key, group.group) != group.group:
                    raise ValueError("Document duplicated across families")
        if not any(d.access == "visible" for d in group.documents):
            raise ValueError("No visible manual")
        for ticket in group.tickets:
            q = _normalized(ticket.question)
            if q in questions:
                raise ValueError("Duplicate question")
            questions.add(q)
            _validate_target(ticket.gold, docs)


def _unique(items):
    data = dict(items)
    if len(data) != len(items):
        raise ValueError("Duplicate JSON field")
    return data


def load_panel(path: Path | None, split: str = "dev", *, sha256: str | None = None):
    """Load only local text. Return selected groups without leaking user inputs in errors."""
    if sha256 is not None:
        sha256 = sha256.lower()
    if split not in ("dev", "holdout"):
        raise ValueError("Expected dev or holdout")
    try:
        source = FIXTURE if path is None else Path(path)
        if not source.is_file() or source.stat().st_size > _MAX_BYTES:
            raise ValueError
        raw = source.read_bytes()
        digest = hashlib.sha256(raw).hexdigest()
        if (path is None and digest != SHA256) or (sha256 is not None and digest != sha256):
            raise ValueError
        panel = Panel.model_validate(json.loads(raw.decode("utf8"), object_pairs_hook=_unique))
        _validate(panel)
    except (OSError, ValueError, RecursionError):
        raise ValueError(
            "Check the ticket file, checksum, groups and reference coordinates"
        ) from None
    groups = sorted((g for g in panel.groups if split_for(g.group) == split), key=lambda g: g.group)
    if not groups:
        raise ValueError("No ticket groups in the requested split")
    return groups
