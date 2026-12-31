"""Check explicit product and firmware declarations against the selected document tags."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from .record_fields import Span

_ModelOrVersion = Literal["model", "version"]
_Decision = Literal["match", "other", "unknown"]
_LABEL = re.compile(r"([^:：=]+)[:：=](.*)")
_VERSION = re.compile(r"v?\d+(?:[._-]\d+)*(?:-[a-z]+\d*)?", re.I | re.ASCII)
_SCOPE_HEADING = re.compile(
    r"((?:适用)?(?:固件版本号?|固件|版本号?|产品型号|型号|机型)|"
    r"(?:applicable[ \t]+)?(?:firmware(?:[ \t]+version)?|fw|version|(?:device[ \t]+)?model))"
    r"[ \t]+(.+)",
    re.ASCII | re.I,
)
_MODELS = {
    "model",
    "model name",
    "product",
    "product model",
    "device model",
    "applicable model",
    "applicable product",
    "product name",
    "型号",
    "机型",
    "产品",
    "产品型号",
    "设备型号",
    "适用机型",
    "适用型号",
    "适用产品",
    "适用产品型号",
}
_VERSIONS = {
    "version",
    "firmware",
    "firmware version",
    "fw",
    "fw version",
    "software version",
    "applicable version",
    "applicable firmware",
    "applicable firmware version",
    "firmware range",
    "版本",
    "版本号",
    "固件",
    "固件号",
    "适用版本",
    "适用版本号",
    "固件版本",
    "固件版本号",
    "适用固件",
    "适用固件版本",
    "适用固件版本号",
    "软件版本",
    "版本范围",
}


def _version(text: str) -> str:
    value = text.strip().lower()
    if not _VERSION.fullmatch(value) or re.search(r"-v[0-9]", value):
        return ""
    return "v" + value.removeprefix("v")


@dataclass(frozen=True)
class Declaration:
    kind: _ModelOrVersion
    line: Span
    value: str


class RecordScope:
    """Per-segment scope. A document filter alone cannot identify a row in a shared manual."""

    def __init__(self, document_tags, required_tags=None):
        self._versions, self._labels, self._models = self._tags(document_tags)
        requested_versions, requested_labels, requested_models = self._tags(required_tags or ())
        self._targets = requested_versions or self._versions
        self._wanted = requested_models or requested_labels or self._models or self._labels
        # A category such as "support" alone does not name a product. A ticket
        # can also select an untyped product label alongside its firmware.
        self._product_filter = (
            requested_models or self._models or (requested_labels if requested_versions else set())
        )
        self._declared = set()
        self._observed_models = set()
        self._observed_versions = set()
        self._citations = {}

    @staticmethod
    def classify(name: str) -> _ModelOrVersion | None:
        key = " ".join(name.casefold().replace("_", " ").replace("-", " ").split())
        if key in _MODELS:
            return "model"
        if key in _VERSIONS:
            return "version"
        return None

    @classmethod
    def tag_kind(cls, tag: str) -> tuple[_ModelOrVersion | None, str]:
        """Decode a typed tag while preserving the spelling of ordinary tag values."""
        pair = _LABEL.fullmatch(tag)
        if pair and (kind := cls.classify(pair[1])):
            return kind, pair[2].strip()
        return None, tag

    @classmethod
    def _tags(cls, tags):
        versions, labels, models = set(), set(), set()
        for tag in tags:
            tag = tag.strip().casefold()
            kind, value = cls.tag_kind(tag)
            if kind == "model" or re.fullmatch(r"model[-_][a-z0-9][a-z0-9._-]*", tag):
                models.add(value)
            elif kind == "version":
                versions.add(_version(value))
            elif tag.startswith("v") and _VERSION.fullmatch(tag):
                versions.add(_version(tag))
            else:
                # Ordinary tags only become relevant when named explicitly by the source.
                labels.add(tag)
        return versions, labels, models

    def observe_model(self, value: str) -> None:
        """Use explicit model declarations to disambiguate otherwise untyped tags."""
        self._observed_models.add(value.strip().casefold())
        self._declared.add("model")

    def select(self, *, model: str | None = None, version: str | None = None) -> _Decision:
        if len(self._targets) > 1 or "" in self._versions or not self._targets <= self._versions:
            return "unknown"
        if len((self._observed_models | self._models) & self._wanted) > 1:
            return "unknown"
        missing_model = (
            len(self._models) > 1
            or "model" in self._declared
            or bool(self._models and self._models.isdisjoint(self._wanted))
        )
        missing_version = len(self._versions) > 1 or "version" in self._declared
        if version is not None:
            actual = _version(version)
            if not actual or actual not in self._versions:
                return "unknown"
            if actual not in self._targets:
                return "other"
            missing_version = False
        if model is not None:
            actual = model.strip().casefold()
            if (
                not actual
                or re.search(r"[,，、/|;；~*至]", actual)
                or actual not in self._models | self._labels
            ):
                return "unknown"
            if actual not in self._wanted:
                return "other"
            missing_model = False
        if missing_version or missing_model:
            return "unknown"
        return "match"

    def accepts(self, *, model: str | None = None, version: str | None = None) -> bool:
        return self.select(model=model, version=version) == "match"

    def unbound_is_clear(self) -> bool:
        """An unbound value cannot distinguish multiple explicitly named variants."""
        for observed, target in (
            (self._observed_models, self._product_filter),
            (self._observed_versions, self._targets),
        ):
            if len(observed) > 1 or (target and not observed <= target):
                return False
        return True

    def declaration(self, line: Span, code: str | None) -> Declaration | None:
        text = line.text.strip()
        text = re.sub(r"^(?:#{1,6}|[-*+])\s+", "", text)
        if text[:2] in ("**", "__") and text.endswith(text[:2]):
            text = text[2:-2]
        pair = _LABEL.fullmatch(text) or _SCOPE_HEADING.fullmatch(text)
        if not pair:
            return None
        kind = self.classify(pair[1].strip(" \t*_"))
        if not kind:
            return None
        value = pair[2].strip(" \t")
        if (
            kind == "model"
            and code is not None
            and value.casefold() == code.casefold()
            and (not self._product_filter or value.casefold() in self._product_filter)
        ):
            # A model may itself be the requested identifier, but never stand
            # in for a fault code belonging to a different selected product.
            return None
        if kind == "model":
            self.observe_model(value)
        else:
            self._declared.add(kind)
            self._observed_versions.add(_version(value) or value.casefold())
        return Declaration(kind, line, value)

    def bind(self, anchor: Span, declarations: list[Declaration]) -> _Decision:
        explicit = {item.kind: item.value for item in declarations}
        if len(explicit) != len(declarations):
            return "unknown"
        decision = self.select(**explicit)
        if decision == "match" and explicit:
            self._citations[anchor.start] = {
                item.kind: {
                    "quote": item.line.text,
                    "quote_start": item.line.start,
                    "quote_end": item.line.end,
                    "value": item.value,
                }
                for item in declarations
            }
        return decision

    def citation_for(self, anchor: Span | None) -> dict:
        return self._citations.get(anchor.start, {}) if anchor else {}
