"""Cross-check a single named subtitle match against its reopened LampOS evidence."""

from __future__ import annotations

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ._media.common import Limits
from .moment_quotes import _phrase

_ID = Annotated[str, Field(pattern="^[a-f0-9]{32}$")]
_Seconds = Annotated[float, Field(ge=0, le=Limits().seconds, allow_inf_nan=False)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _Source(_Strict):
    document_id: _ID
    evidence_id: _ID
    title: str = Field(pattern=r"\S", max_length=256)
    collection: str = Field(pattern=r"\S", max_length=80)
    version: int = Field(ge=1)
    # For embedded tracks the reopened time belongs to the video window.
    # Only an independent subtitle segment can corroborate the cue interval.
    modality: Literal["text"]


class _Quote(_Source):
    channel: Literal["subtitle"]
    precision: Literal["cue"]
    clipped: bool
    voice: str = Field(min_length=1, max_length=80)
    quote: str = Field(min_length=2, max_length=320)
    start: _Seconds
    end: _Seconds


class _Located(_Strict):
    status: Literal["located"]
    truncated: bool
    hits: list[_Quote] = Field(min_length=1, max_length=1)


class _Evidence(_Source):
    is_current: bool
    retired_at: None
    page: None
    start_seconds: _Seconds
    end_seconds: _Seconds
    text: str = Field(min_length=1, max_length=6000)
    truncated: bool
    next_offset: None


def quote_card(args: dict, result: dict, read: dict, reopened: dict) -> dict:
    """The voice comes from the timed match. Keep the complete reopened wording beside it."""
    try:
        found = _Located.model_validate(result)
        [hit] = found.hits
        evidence = _Evidence.model_validate(reopened.get("evidence"))
    except ValidationError:
        raise ValueError("Invalid LampOS subtitle result") from None
    if (
        found.truncated
        or hit.clipped
        or hit.voice != re.sub(" +", " ", args["voice"])
        or ("collection" in args and hit.collection != args["collection"])
        or read != {"evidence_id": hit.evidence_id}
        or reopened.keys() != {"evidence"}
        or not evidence.is_current
        or evidence.truncated
        or any(getattr(hit, key) != getattr(evidence, key) for key in _Source.model_fields)
        or not hit.start < hit.end
        or (hit.start, hit.end) != (evidence.start_seconds, evidence.end_seconds)
    ):
        raise ValueError("Cannot verify this LampOS subtitle citation")
    # Apply the same literal boundaries as the locator and keep the source spelling.
    if not any(m[0] == hit.quote for m in _phrase(args["phrase"]).finditer(evidence.text)):
        raise ValueError("Cannot verify this LampOS subtitle wording")
    return {"status": "located", "citations": [dict(hit.model_dump(), text=evidence.text)]}
