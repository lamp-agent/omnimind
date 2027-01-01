"""Identify explicit branches and campuses in ordinary extractive questions."""

from __future__ import annotations

import re
from itertools import chain

from .lexical import norm

_EN_SITE = re.compile(
    r"\b(?:branch office|branch|campus|depot|warehouse|clinic|office|outlet|store|"
    r"station|hub|kiosk|plant|terminal|facility|site)\b",
    re.I,
)
_EN_BOUNDARY = frozenset(
    "a an the our their this that which what your each any every another nearest at in on of "
    "to for from by with and or versus is are can do does did its when where how my".split()
)
_EN_NAME = re.compile(r"[a-z0-9]+(?:[-'’][a-z0-9]+)*", re.I)
# A preposition or article can introduce lowercase names such as "at red river branch".
_EN_LEAD = re.compile(r"\b(?:at|in|of|from|near|for|the)\s+", re.I)
_TECH_BRANCH = re.compile(r"\b(?:git|repository|checkout|commit|rebase|pull request)\b", re.I)
_ZH_SITE = re.compile(
    r"分公司|办事处|营业部|营业厅|服务站|服务点|维修点|自提点|分行|支行|分店|分部|分校|"
    r"校区|园区|厂区|分馆|分院|门店|网点|仓库"
)
# Keep 和 in place names such as 和平路. Match whole names rather than endings.
_ZH_BREAK = re.compile(
    r"请告诉我|请问|(?:帮我|请|麻烦)?查(?:询|一下|下|查)?|想知道|关于|分别|哪一个|哪个|什么|每个|"
    r"[的在去到从给是]|[^\u3400-\u9fff0-9a-z-]"
)
_SEPARATOR = re.compile(r"(?:\r\n?|\n)(?:[ \t]*(?:\r\n?|\n))*|(?<=[;；。！？!?])|(?<=\.)(?=\s)")


def _english_name(prefix: str) -> str:
    words = []
    for word in reversed(prefix.rsplit(maxsplit=4)[-4:]):
        if not _EN_NAME.fullmatch(word) or word.casefold() in _EN_BOUNDARY or word.islower():
            break
        words.append(word)
    if not words:
        tail = _EN_LEAD.split(prefix)[-1].strip().split()
        if 1 <= len(tail) <= 3 and all(
            _EN_NAME.fullmatch(w) and w.casefold() not in _EN_BOUNDARY for w in tail
        ):
            words = tail[::-1]
    return " ".join(reversed(words)).casefold()


def _sites(value: str) -> set[str]:
    """A bare site noun is not a name. Bound the prefix examined for each label."""
    sites = set()
    text = norm(value)
    for label in _ZH_SITE.finditer(text):
        prefix = text[max(0, label.start() - 40) : label.start()]
        head = _ZH_BREAK.split(prefix.rstrip())[-1]
        if 1 <= len(head) <= 12 and head not in {"哪", "各", "所有", "其他", "该", "这", "那"}:
            sites.add(head + label.group())
    for label in _EN_SITE.finditer(value):
        prefix = value[max(0, label.start() - 80) : label.start()]
        head = _english_name(prefix)
        if head:
            sites.add(head + " " + label.group().casefold())
    return sites


def site_for(query: str) -> str | None:
    """A comparison can require more than one site. Keep the usual reader for those."""
    targets = _sites(query)
    if len(targets) != 1:
        return None
    target = targets.pop()
    if target in {"microsoft office", "app store", "play store"}:
        return None
    if target.endswith(" branch") and _TECH_BRANCH.search(query):
        return None
    return target


def site_windows(text: str, title: str, site: str, limit: int, fallback):
    """Start at the named row. Include following fields up to a new site or blank line."""
    cursor = 0
    start = None
    seen = False
    for sep in chain(_SEPARATOR.finditer(text), (None,)):
        end = sep.start() if sep else len(text)
        sites = _sites(text[cursor:end])
        if sites:
            seen = True
            start = cursor if sites == {site} else None
        if start is not None and end - start <= limit and text[cursor:end].strip():
            yield text[start:end].strip()
        if sep:
            if sep.group().replace("\r\n", "\n").count("\n") > 1:
                start = None
            cursor = sep.end()

    # A title can qualify an otherwise unnamed record. A different site in
    # the body always takes precedence over the title.
    if not seen and _sites(title) == {site}:
        yield from fallback(text)
