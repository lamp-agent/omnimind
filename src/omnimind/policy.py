"""Check literal business dates against current, authorized text records."""

from __future__ import annotations

from datetime import date
from typing import TYPE_CHECKING

from pydantic import Field, field_validator

from .evidence_review import LookupRequest, _cite, _Code, _lookup_rows, _Selection, _where
from .policy_fields import is_reserved_field, parse_policy
from .storage import FIELDS, JOIN, hit_view

if TYPE_CHECKING:
    from .storage import Catalog
    from .types import Principal

_LIMIT = 6


class PolicyRequest(_Selection):
    code: _Code
    department: str = Field(min_length=1, max_length=80)
    on: str = Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$", description="Business date YYYY-MM-DD")
    field: str = Field(min_length=1, max_length=64)

    @field_validator("on")
    @classmethod
    def valid_day(cls, value):
        date.fromisoformat(value)
        return value

    @field_validator("field", "department")
    @classmethod
    def literal(cls, value):
        if not value.isprintable() or value != value.strip():
            raise ValueError("Use a single printable value without surrounding whitespace")
        return value

    @field_validator("field")
    @classmethod
    def custom_field(cls, value):
        if is_reserved_field(value) or any(c in value for c in ":：=＝"):
            raise ValueError("Choose a policy value field without its separator")
        return value


def resolve_policy(kb: Catalog, who: Principal, request: PolicyRequest) -> dict:
    """Require one applicable record. Never let the ingest order settle a disagreement."""
    answer = {
        "status": "insufficient",
        "answer": "",
        "citations": [],
        "candidates": [],
        **request.model_dump(exclude_none=True),
    }
    on = date.fromisoformat(request.on)
    lookup = LookupRequest(
        code=request.code,
        collection=request.collection,
        required_tags=request.required_tags,
        limit=_LIMIT,
    )
    with kb.connection() as db:
        result = _lookup_rows(db, who, lookup)
        candidates = result["hits"]
        if result["truncated"]:
            return {**answer, "reason": "truncated", "candidates": candidates}
        if not candidates:
            return {**answer, "reason": "not_found"}
        where, args = _where(who, request)
        quotes = []
        identified = []
        invalid = []
        for entry in candidates:
            row = db.execute(
                f"SELECT {FIELDS},d.suffix FROM {JOIN} WHERE {where} AND c.id=?",
                [*args, entry["evidence_id"]],
            ).fetchone()
            if row is None:
                raise KeyError("Evidence unavailable")
            hit = hit_view(row)
            meta = hit["meta"]
            # Accept only a complete text file. A split entry may have lost its end date,
            # department or a second value. A preview, transcript or caption is not a rule.
            if (
                entry["match_source"] != "native"
                or hit["modality"] != "text"
                or row["suffix"] != ".txt"
                or row["segments"] != 1
                or meta["char_end"] - meta["char_start"] != len(hit["text"])
            ):
                invalid.append(entry)
                continue
            try:
                matches = parse_policy(
                    hit["text"],
                    code=request.code,
                    department=request.department,
                    on=on,
                    field=request.field,
                )
            except ValueError:
                invalid.append(entry)
                continue
            if matches.found_code:
                identified.append(entry)
            for record in matches.applicable:
                quotes.append({**_cite(hit), "created_at": hit["created_at"], **record})
                if len(quotes) > _LIMIT:
                    return {**answer, "reason": "truncated", "candidates": candidates}
    if invalid:
        return {**answer, "reason": "invalid_record", "candidates": invalid}
    if not identified:
        return {**answer, "reason": "not_found"}
    if not quotes:
        return {**answer, "reason": "not_applicable", "candidates": identified}
    answer["citations"] = quotes
    if len(quotes) == 1:
        return {
            **answer,
            "status": "consistent",
            "reason": "consistent",
            "answer": quotes[0]["value"],
        }
    if len({q["value"] for q in quotes}) > 1:
        return {**answer, "status": "conflict", "reason": "conflict"}
    return {**answer, "reason": "ambiguous"}
