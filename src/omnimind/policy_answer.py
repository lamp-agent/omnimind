"""Check a literal dated policy field, using the same record reader as the policy API."""

from __future__ import annotations

import re
from contextlib import nullcontext

from pydantic import ValidationError

from .policy import PolicyRequest, resolve_policy
from .record_fields import CODE_PATTERN
from .storage import scope

_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
_DATE = re.compile(_DAY)
_CODE = re.compile(CODE_PATTERN)
_CJK = re.compile(r"[\u3400-\u9fff]")
# Keep the entire question in view. Never strip unrecognized qualifiers
# or silently choose the first of several dates, departments or fields.
_ZH = re.compile(
    r"(?:请问|请|帮我)?[ \t]*(?:(?:按|根据)?制度(?:编号)?[ \t:：]*)?"
    rf"(?P<code>{CODE_PATTERN})[ \t,，]+(?:核对|查询|查看)?"
    r"(?P<department>[\u3400-\u9fffa-zA-Z0-9&·]{1,80}?)(?:[ \t]*在[ \t]*|[ \t,，]+)"
    rf"(?P<on>{_DAY})[ \t,，]*的?[ \t]*"
    r"(?P<field>[\u3400-\u9fff]{1,64}?)"
    r"(?:(?:是|为)?(?:多少(?:元|钱)?|什么)|(?:是|为)[0-9]+(?:\.[0-9]+)?[ \t]*元吗)?[?？。]?"
)
_EN = re.compile(
    rf"(?i:policy)[ \t]+(?P<code>{CODE_PATTERN}),[ \t]*"
    rf"(?P<department>[a-zA-Z0-9& .'-]{{1,80}}),[ \t]*(?P<on>{_DAY}),[ \t]*"
    r"(?P<field>[a-zA-Z0-9& .'-]{1,64})\??"
)
_DIMENSION = re.compile(
    r"(?:上限|限额|标准|额度|补贴|补助|津贴|报销金额|报销多少|能报多少)|"
    r"\b(?:limit|cap|allowance|rate|ceiling|reimburse(?:d|ment)?)\b",
    re.ASCII | re.I,
)
_UNIT = re.compile(r"[\u3400-\u9fff](?:部|组|中心|团队|处|科|室|办|局|所|院|队)")
_MONEY = re.compile(
    r"住宿费?(?:标准|限额|上限|多少钱)|(?:报销|差旅)(?:标准|额度|上限|限额|金额|多少|补贴|补助)"
)
_PROCESS = re.compile(
    r"流程|手续|发票|找谁|负责人|经办人|如何提交|怎么提交|\b(?:workflow|process|contact|receipt)\b",
    re.ASCII | re.I,
)
_POLICY = re.compile(r"制度|差旅|报销|住宿|补贴|补助|津贴|\bpolicy\b", re.ASCII | re.I)
_REQUEST = re.compile(r"按制度|核对制度|制度编号|\bpolicy[ \t]+[a-z0-9._/-]+,", re.ASCII | re.I)
_MULTI = re.compile(r"(?:部|组|处|室|科|中心|团队)(?:和|与|及|或)|\b(?:and|or)\b", re.ASCII | re.I)
_CONDITIONS = re.compile(
    r"例外|特殊情况|是否符合|能否报销|可以报销|可否报销|是否报销|合规|能报销吗|"
    r"\b(?:except|exceptions?|eligible|eligibility|unless|if)\b",
    re.ASCII | re.I,
)
_WHEN = re.compile(
    r"最新|现行|当前|现在|今天|今年|去年|本月|上月|截至|截止|[0-9]{4}年|"
    r"\b(?:current|latest|today|now|last year|this year)\b",
    re.ASCII | re.I,
)
_RECORD = re.compile(r"^[ \t]*(?:制度编号|policy id)[ \t]*[:：]", re.ASCII | re.I | re.M)
_APPLIES = re.compile(
    r"^[ \t]*(?:适用部门|生效日期|department|effective from)[ \t]*[:：]",
    re.ASCII | re.I | re.M,
)


def asks_policy(query):
    """Require a policy context. An amount mentioned in general prose can be ordinary QA."""
    day = _DATE.search(query)
    if _PROCESS.search(query) and not day and not re.search(r"上限|限额|额度|多少", query):
        return False
    if _REQUEST.search(query):
        return True
    policy = _POLICY.search(query)
    if policy and (day or _CONDITIONS.search(query)):
        return True
    code = any(
        any(c.isalpha() for c in w) and any(c.isdigit() for c in w) for w in _CODE.findall(query)
    )
    department = _UNIT.search(query)
    if _MONEY.search(query) or (policy and _DIMENSION.search(query)):
        return bool(code or department or _WHEN.search(query))
    if _DIMENSION.search(query) and code and department:
        return True
    return bool(code and day and department and _ZH.fullmatch(query))


def unchecked_policy(query, result):
    """A general reader may quote ordinary prose, but cannot choose a dated policy record."""
    if not result.get("grounded") or not (
        _POLICY.search(query) or _MONEY.search(query) or _DIMENSION.search(query)
    ):
        return False
    for hit in result["citations"]:
        text = hit.get("text", "")
        if _RECORD.search(text) and _APPLIES.search(text):
            return True
    return False


def _request(query, collection):
    if (
        len(query) > 512
        or len(_DATE.findall(query)) != 1
        or _CONDITIONS.search(query)
        or _MULTI.search(query)
    ):
        return None
    match = _ZH.fullmatch(query) or _EN.fullmatch(query)
    if not match:
        return None
    try:
        return PolicyRequest(collection=collection, **match.groupdict())
    except ValidationError:
        return None


_REASON = {
    "request": (
        "请写明制度编号、一个部门、业务日期和要查的字段。例如“TR-7 研发部 2026-10-08 住宿上限”。",
        "Give one policy ID, department, business date and field. For example, "
        "“Policy TR-7, Engineering, 2026-10-08, Lodging cap”.",
    ),
    "eligibility": (
        "这里只能核对制度中的单个字段。报销资格和例外条款需要另行确认。",
        "This check covers one policy field. Review eligibility and exceptions separately.",
    ),
    "conflict": (
        "该部门在指定日期有相互冲突的制度记录。请到制度核对中查看原文。",
        "Applicable records disagree. Open the policy check to compare them.",
    ),
    "ambiguous": (
        "有多条制度记录同时适用，请核对各条记录的有效期。",
        "More than one rule applies. Check the effective dates of each record.",
    ),
    "invalid_record": (
        "无法核实制度原文。请检查适用部门、起止日期和目标字段是否完整。",
        "Check that the records contain the department, both date bounds and requested field.",
    ),
    "truncated": (
        "候选记录过多，请缩小资料范围后再核对。",
        "Too many candidate records. Narrow the source selection first.",
    ),
}


def _decline(query, reason):
    zh, en = _REASON.get(
        reason,
        (
            "在当前资料中找不到符合该编号、部门和日期的制度记录。",
            "No current record matches this policy, department and date.",
        ),
    )
    return dict(grounded=False, answer=zh if _CJK.search(query) else en, citations=[], supports=[])


def answer_policy(kb, db, who, query, collection):
    """Resolve all candidates, then reopen and highlight the one applicable rule."""
    from .followup import _Snapshot

    scope(who, collection)
    request = _request(query, collection)
    if request is None:
        return _decline(query, "eligibility" if _CONDITIONS.search(query) else "request")
    with kb.connection() if db is None else nullcontext(db) as conn:
        snapshot = _Snapshot(conn)
        checked = resolve_policy(snapshot, who, request)
        if checked["status"] != "consistent" or len(checked["citations"]) != 1:
            return _decline(query, checked["reason"])
        [line] = checked["citations"]
        hit = snapshot.evidence(who, line["evidence_id"])
    supports = []
    for span in (*line["scope"].values(), line):
        start, end = span["quote_start"], span["quote_end"]
        if not 0 <= start < end <= len(hit["text"]) or hit["text"][start:end] != span["quote"]:
            return _decline(query, "invalid_record")
        supports.append(dict(citation=1, start=start, end=end, quote=span["quote"]))
    return dict(grounded=True, answer=line["quote"] + " [1]", citations=[hit], supports=supports)
