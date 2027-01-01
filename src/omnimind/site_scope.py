"""Identify explicit branches and campuses in ordinary extractive questions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from itertools import chain

from .lexical import norm

_EN_SITE = re.compile(
    r"\b(?:branch office|branch|campus|depot|warehouse|clinic|office|outlet|store|"
    r"station|hub|kiosk|plant|terminal|facility|site|room|desk|counter)\b",
    re.I,
)
_EN_VENUE = re.compile(
    r"\b(?:gallery|theat(?:re|er)|studio|library|museum|hall|hotel|arena|jetty|airport|"
    r"school|hospital|lab|laboratory|centre|center)\b",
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
    r"校区|园区|厂区|分馆|分院|门店|网点|仓库|集合点|取货点|售票处|服务台|会议室"
)
_ZH_VENUE = re.compile(
    r"剧场|剧院|社区|营地|影城|影院|会场|酒店|展馆|图书馆|博物馆|医院|机场|"
    r"中心|学校|学院|乐园|展厅|店(?!员|主|长|铺|面)|站(?!点|牌|台|在)"
)
# Keep 和 in place names such as 和平路. Match whole names rather than endings.
_ZH_BREAK = re.compile(
    r"请告诉我|请问|参加|前往|探访|[0-9]{4}年|(?:帮我|请|麻烦)?查(?:询|一下|下|查)?|想知道|关于|分别|哪一个|哪个|什么|每个|"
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


def _sites(value: str, *, requested: str | None = None) -> set[str]:
    """Prefer the specific room or branch over the venue in which it operates."""
    sites = set()
    text = norm(value)
    rooms = (" room", " desk", " counter")
    for zh, en in ((_ZH_SITE, _EN_SITE), (_ZH_VENUE, _EN_VENUE)):
        last_name, last_start = "", -1
        for label in zh.finditer(text):
            prefix = text[max(0, label.start() - 40) : label.start()]
            head = _ZH_BREAK.split(prefix.rstrip())[-1]
            if len(label.group()) == 1 and len(head) < 2:
                continue
            if 1 <= len(head) <= 12 and head not in {"哪", "各", "所有", "其他", "该", "这", "那"}:
                start = label.start() - len(head)
                # A store name can include the name of its parent shop.
                if start == last_start:
                    sites.discard(last_name)
                last_name, last_start = head + label.group(), start
                sites.add(last_name)
        for label in en.finditer(value):
            prefix = value[max(0, label.start() - 80) : label.start()]
            if label.group().casefold() in {"room", "desk", "counter"}:
                # Descriptions such as "at the reception desk" can occur
                # inside a branch record without introducing a new owner.
                last = prefix.split()[-1:]
                if not last or not last[0][0].isupper():
                    continue
            head = _english_name(prefix)
            if head:
                sites.add(head + " " + label.group().casefold())
        if sites:
            # A venue can be in the same sentence as its pickup counter or
            # room number. Keep separate branches distinct even within a row.
            if requested in sites and not requested.endswith(rooms):
                return {s for s in sites if not s.endswith(rooms)}
            if requested is None or not all(s.endswith(rooms) for s in sites):
                break
    return sites


_PROPER = re.compile(r"(?<![\w-])[A-Z][a-z]+(?:[ -][A-Z][a-z]+){0,4}\b")
_TITLES = re.compile(r'[“「《"]([^”」》"\n]{2,48})[”」》"]')
_OPPOSITES = (
    ("first", "last"),
    ("morning", "afternoon", "evening"),
    ("weekday", "weekend"),
    ("adult", "child"),
)
_NUMBER = re.compile(r"[0-9]+(?:[.,][0-9]+)*")
_CODE = re.compile(r"(?<![a-z0-9_-])[a-z]{1,16}[-_]?\d+[a-z0-9_-]*(?![a-z0-9_-])")
_ASK_DEADLINE = re.compile(r"截止|最晚|最迟|\b(?:deadline|cut[- ]?off)\b")
_DEADLINE = re.compile(
    r"截止|截至|最迟|最晚|之前|结束|停止|闭馆|到期|"
    r"\b(?:deadline|cut[- ]?off|closes?|ends?|due|before|until|latest|by)\b"
)
_ASK_AMOUNT = re.compile(
    r"\b(?:how many|how much|what (?:is |was )?the (?:price|fee|cost|capacity))\b|"
    r"多少|几(?:人|位|名|个|次|元|件|张|份|台|天|小时)"
)
_AMOUNT = re.compile(
    r"\b(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|zero|"
    r"thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|thirty|"
    r"forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|free|unlimited|none|"
    r"no charge|complimentary)\b|[零一二三四五六七八九十两百千]+(?:人|位|名|个|次|元|件|"
    r"张|份|台|天|小时|本|周|棵|株|把|套|辆|种|日|年|间|只|箱|桶|包|瓶|公里|分钟)|"
    r"免费|不限|无需付费"
)
_ASK_CLOCK = re.compile(r"\bwhat time\b|几点")
_CLOCK = re.compile(
    r"\b(?:midnight|noon|[0-9]{1,2}[:.][0-9]{2}|[0-9]{1,2} *(?:am|pm))\b|"
    r"(?:[0-9]{1,2}:[0-9]{2}|[0-9一二三四五六七八九十两]+[点时])"
)


@dataclass(frozen=True)
class Site:
    name: str
    topics: tuple[str, ...]
    excluded: tuple[re.Pattern, ...]
    clock: bool
    amount: bool
    deadline: bool
    identifiers: frozenset[str]

    def compatible(self, quote: str) -> bool:
        text = norm(quote)
        if not _CLOCK.search(text) and (self.clock or self.deadline and not _DEADLINE.search(text)):
            return False
        numbers = set(_NUMBER.findall(text))
        if self.amount and not numbers - self.identifiers and not _AMOUNT.search(text):
            return False
        if not self.identifiers <= numbers | set(_CODE.findall(text)):
            return False
        if any(p.search(text) for p in self.excluded):
            return False
        # A later mention of the requested group cannot correct a statement
        # attributed to a different group with a similar name.
        for topic in self.topics:
            if " " not in topic or topic in self.name:
                continue
            head = topic.split()[0]
            for candidate in _PROPER.findall(quote):
                parts = candidate.casefold().split()
                if len(parts) > 1 and parts[0] == head and topic not in " ".join(parts):
                    return False
        return True

    def introduction(self, text: str) -> str:
        """A common title can precede all branches, but must not carry another row's data."""
        first = _SEPARATOR.split(text, maxsplit=1)[0].strip()
        if len(first) > 160 or re.search(r"[\d:=¥￥$£€]", norm(first)) or _sites(first):
            return ""
        return norm(first)


def site_for(query: str) -> Site | None:
    """A comparison can require more than one site. Keep the usual reader for those."""
    targets = _sites(query)
    if len(targets) != 1:
        return None
    target = targets.pop()
    if target in {"microsoft office", "app store", "play store"}:
        return None
    if target.endswith(" branch") and _TECH_BRANCH.search(query):
        return None
    # Only short names and quoted titles can supply background context.
    # A date, item code or requested detail still belongs to the active row.
    topics = [norm(m.group()) for m in _PROPER.finditer(query) if m.start()]
    topics.extend(norm(t) for t in _TITLES.findall(query))
    normalized = norm(query)
    words = {w.removesuffix("s") for w in re.findall(r"[a-z]+", normalized)}
    if "children" in words:
        words.add("child")
    excluded = []
    for group in _OPPOSITES:
        requested = words.intersection(group)
        if len(requested) == 1:
            for word in group:
                if word not in requested:
                    pattern = r"child(?:ren)?" if word == "child" else word + "s?"
                    excluded.append(re.compile(rf"\b{pattern}\b"))
    return Site(
        target,
        tuple(topics),
        tuple(excluded),
        bool(_ASK_CLOCK.search(normalized)),
        bool(_ASK_AMOUNT.search(normalized)),
        bool(_ASK_DEADLINE.search(normalized)),
        frozenset(_NUMBER.findall(normalized) + _CODE.findall(normalized)),
    )


def _belongs_to(site: str, names: set[str], row: str, introduction: str) -> bool:
    """Accept a shorter branch name only with an explicit parent in the same record."""
    if names == {site}:
        return True
    if len(names) != 1:
        return False
    local = next(iter(names))
    if not site.endswith(local) or len(local) < 3:
        return False
    parent = site.removesuffix(local)
    if "\u3400" <= local[0] <= "\u9fff":
        return len(parent) >= 2 and (parent in introduction or parent in norm(row))
    # Preserve the organization in a possessive such as "Maple's West Branch".
    # A plain modifier such as "North" in North West Branch is part of the name.
    if not re.search(r"['’]s $", parent):
        return False
    owner = re.escape(parent[:-3])
    name = re.compile(rf"(?<![\w-]){owner}(?![\w-])")
    text = norm(row)
    if name.search(text):
        return True
    # A row naming a different owner wins over an inherited heading.
    if re.search(rf"{re.escape(local)}\s+(?:at|of|operated by)\s+", text):
        return False
    return bool(name.search(introduction))


def site_windows(text: str, title: str, site: str, limit: int, fallback, introduction: str):
    """Start at the named row. Include following fields up to a new site or blank line."""
    cursor = 0
    start = None
    if len(title) <= 160 and not _sites(title):
        introduction = (norm(title) + "\n" + introduction).strip()
    seen = False
    for sep in chain(_SEPARATOR.finditer(text), (None,)):
        end = sep.start() if sep else len(text)
        row = text[cursor:end]
        sites = _sites(row, requested=site)
        if sites:
            seen = True
            start = cursor if _belongs_to(site, sites, row, introduction) else None
        if start is not None and end - start <= limit and row.strip():
            yield text[start:end].strip()
        if sep:
            if sep.group().replace("\r\n", "\n").count("\n") > 1:
                start = None
                introduction = ""
            cursor = sep.end()

    # A title can qualify an otherwise unnamed record. A different site in
    # the body always takes precedence over the title.
    if not seen and _sites(title, requested=site) == {site}:
        yield from fallback(text)
