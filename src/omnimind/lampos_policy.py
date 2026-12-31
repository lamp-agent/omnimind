"""Validate the cited lines of a committed omnimind_policy response for display."""

from __future__ import annotations

from datetime import date, datetime
from itertools import pairwise
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .policy_fields import _OUTPUT, parse_policy

_ID = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
_TEXT = Annotated[str, Field(pattern=r"\S")]
_RESULT = {"status", "reason", "answer", "citations", "candidates"}


def _check(valid, part):
    if not valid:
        raise ValueError(f"Cannot display this LampOS policy ({part})")


class _Line(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    value: _TEXT
    quote: _TEXT
    quote_start: int = Field(ge=0)
    quote_end: int = Field(gt=0)

    def matches(self, parsed):
        return self.value == parsed["value"] and self.quote == parsed["quote"]


class _Citation(_Line):
    document_id: _ID
    evidence_id: _ID
    title: _TEXT
    collection: _TEXT
    created_at: _TEXT
    version: int = Field(ge=1)
    modality: Literal["text"]
    page: None
    start: None = Field(default=None, exclude=True)
    end: None = Field(default=None, exclude=True)
    scope: dict[str, _Line] = Field(min_length=4, max_length=4)

    def verify(self, args):
        try:
            created = datetime.fromisoformat(self.created_at)
        except ValueError:
            raise ValueError("Invalid policy source timestamp") from None
        _check(
            created.tzinfo is not None
            and ("collection" not in args or self.collection == args["collection"]),
            "source",
        )
        # Only explicit multi-field records can omit intervening output lines.
        # Single-value records have one LF, CR or CRLF between adjacent citations.
        lines = sorted([self, *self.scope.values()], key=lambda line: line.quote_start)
        multi = _OUTPUT.match(self.quote.lstrip())
        _check(
            all(
                line.quote_end - line.quote_start == len(line.quote)
                and "\n" not in line.quote
                and "\r" not in line.quote
                for line in lines
            )
            and all(
                a.quote_end < b.quote_start and (multi or b.quote_start - a.quote_end <= 2)
                for a, b in pairwise(lines)
            ),
            "line offsets",
        )
        # Re-parse in source order without changing the displayed offsets.
        match = parse_policy(
            "\n".join(line.quote for line in lines),
            code=args["code"],
            department=args["department"],
            on=date.fromisoformat(args["on"]),
            field=args["field"],
        )
        _check(len(match.applicable) == 1, "business date or department")
        record = match.applicable[0]
        _check(
            self.matches(record)
            and self.scope.keys() == record["scope"].keys()
            and all(line.matches(record["scope"][key]) for key, line in self.scope.items()),
            "quoted fields",
        )
        return lines[0].quote_start, lines[-1].quote_end


def _citations(rows, args):
    result, documents, passages = [], {}, {}
    for entry in rows:
        try:
            row = _Citation.model_validate(entry)
        except ValidationError:
            raise ValueError("Invalid policy citation") from None
        first, last = row.verify(args)
        # A policy document has one native segment, which may contain several rules.
        # Repeated evidence must refer to that same revision and distinct records.
        source = (row.document_id, row.title, row.collection, row.created_at, row.version)
        previous, end = passages.get(row.evidence_id, (source, -1))
        _check(
            documents.setdefault(row.document_id, row.evidence_id) == row.evidence_id
            and previous == source
            and end < first,
            "record source",
        )
        passages[row.evidence_id] = (source, last)
        result.append(row.model_dump())
    return result


def policy_card(tool: dict, args: dict) -> dict:
    """Match the server's echoed request exactly, including omitted optional filters."""
    _check(
        tool.keys() == args.keys() | _RESULT and all(tool[k] == v for k, v in args.items()),
        "query scope",
    )
    status, reason, answer = tool["status"], tool["reason"], tool["answer"]
    rows, candidates = tool["citations"], tool["candidates"]
    _check(
        isinstance(rows, list)
        and len(rows) <= 6
        and isinstance(candidates, list)
        and len(candidates) <= 6
        and all(
            item["code"].lower() == args["code"].lower()
            and ("collection" not in args or item["collection"] == args["collection"])
            for item in candidates
        ),
        "result shape",
    )
    if status == "insufficient" and reason != "ambiguous":
        _check(
            reason in {"not_found", "not_applicable", "invalid_record", "truncated"}
            and not rows
            and answer == ""
            and (reason == "truncated" or bool(candidates) == (reason != "not_found")),
            "insufficient result",
        )
        return dict(status=status, reason=reason, answer="", citations=[])

    citations = _citations(rows, args)
    values = {row["value"] for row in citations}
    _check(not candidates, "unexpected candidates")
    if status == "consistent":
        _check(reason == status and len(rows) == 1 and values == {answer}, "single rule")
    elif status == "conflict":
        _check(reason == status and len(values) > 1 and answer == "", "conflicting rules")
    else:
        _check(
            status == "insufficient"
            and reason == "ambiguous"
            and answer == ""
            and len(rows) > 1
            and len(values) == 1,
            "ambiguous rules",
        )
        citations = []
    return dict(status=status, reason=reason, answer=answer, citations=citations)
