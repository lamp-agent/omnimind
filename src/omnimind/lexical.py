"""Shared sparse analysis, phrase matching and interpretable evidence links."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from functools import lru_cache

from opencc import OpenCC

_HAN = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]+|[^\W_]+", re.UNICODE)
_CHAR = re.compile(r"[\u3400-\u9fff\u3040-\u30ff\uac00-\ud7af]")

_COMMON = set(
    "the a an to are were of from and or by is at about this in for on was can how what do "
    "i it my which when where with me does would find show please why that there have has as be "
    "的 和 了 是 在 我 有 你 这 那 谁 与 要 哪 什么 哪个 请问 哪里 怎么 能否 如何 哪些 多少 一个 和我 时候".split()
)
_PHRASE = re.compile(
    r"\[\[([^\]\n]{2,80})\]\]|[《「“【]([^》」”】\n]{2,60})[》」”】]"
    r"|(?<![a-zA-Z0-9])([A-Z][A-Za-z0-9]{1,20}(?:[-_.][A-Za-z0-9]{1,24})+"
    r"|[A-Z]{2,}[0-9]{0,10}|[A-Z][a-z]{2,}[A-Z][a-zA-Z0-9]+)"
    r"(?![a-zA-Z0-9])|#([^\s#,.，。;；]{2,36})"
)


@lru_cache(maxsize=1)
def _converter():
    return OpenCC("t2s")


def norm(value: str) -> str:
    value = unicodedata.normalize("NFKC", value).casefold()
    if not value.isascii() and _CHAR.search(value):
        return _converter().convert(value)
    return value


def tokens(value: str) -> list[str]:
    """Keep both unigrams and adjacent pairs for scripts without word separators."""
    value = norm(value)
    result = []
    for group in _HAN.findall(re.sub(r"([^\W_])(?=[\u3400-\u9fff])", _boundary, value)):
        if _CHAR.match(group):
            result.extend(group)
            result.extend(group[i : i + 2] for i in range(len(group) - 1))
        else:
            result.append(group[:96])
    return result


def _boundary(match: re.Match) -> str:
    value = match[1]
    return value if _CHAR.match(value) else value + " "


def terms(query: str) -> list[str]:
    words = list(dict.fromkeys(tokens(query)))
    strong = [w for w in words if w not in _COMMON and (len(w) > 1 or not _CHAR.match(w))]
    return (strong or [w for w in words if w not in _COMMON] or words)[:96]


def entities(value: str, tags: Iterable[str]) -> list[str]:
    keys = {norm(t).strip() for t in tags}
    for match in _PHRASE.finditer(value[:24000]):
        keys.add(norm(next(x for x in match.groups() if x)).strip())
        if len(keys) >= 64:
            break
    return sorted(keys - _COMMON - {""})[:64]
