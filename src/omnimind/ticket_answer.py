"""For explicit fault remedies, answer only from the verified code and field."""

from __future__ import annotations

import re
from contextlib import nullcontext

from .storage import scope
from .ticket import (
    _ACTION,
    _NAMED_CODE,
    _NAMED_FIRMWARE,
    _OTHER,
    _REPORTED_CODE,
    _VERSION,
    _WIDTH,
    _WORD,
    TicketRequest,
    _mixed_code,
    _resolve,
)

# The resolver is stricter than the router. For example a proposed reset
# should never surface an adjacent entry just because "reset" matches.
_PROPOSAL = re.compile(
    r"复位|重置|重启|断电|更换|清除|重装|校准|维修|停机|拔掉|恢复出厂|"
    r"重试|重连|重新(?:上电|启动|开机)|清洗|拔电源|关闭电源|拆机|"
    r"(?:能否|可否|能不能|要不要|是否应该|可不可以|需不需要)|"
    r"(?:能|可以|需要|是否|应该|要)[^。?!\n]{0,32}(?:吗|么)|"
    r"\b(?:should|can|must|may|do|need)\b.{0,48}\b(?:reset|replace|restart|reboot|unplug)\b",
    re.ASCII | re.I,
)
_FAULT = re.compile(
    r"故障|报错|错误码|告警|报警|异常|(?:出现|显示)(?:了)?(?:错误|提示)|"
    r"\b(?:error|fault|alarm|diagnostic)(?:s| code)?\b",
    re.ASCII | re.I,
)
_FIELD = re.compile(
    r"处理(?:办法|方法|方式|步骤)|解决(?:方案|办法|方法)|排查|修复|措施|排障|故障排除|处置|\bremedy\b",
    re.I,
)
_UNRELATED = re.compile(
    r"处理(?:人|器|进度|状态|时间|速度|费用|中心|量|能力|费)|操作系统|维修(?:费|价|成本|时间|人员|周期)"
)
_IMPLICIT = re.compile(r"[a-z]{1,5}[-_]?[0-9]{2,}(?:[-_.][a-z0-9]+)*", re.ASCII | re.I)


def asks_remedy(query: str) -> bool:
    """Route likely support requests. Leave general questions to the configured reader."""
    question = query.translate(_WIDTH)
    action = _UNRELATED.sub(" ", question)
    if not _ACTION.search(action) and (not _PROPOSAL.search(action) or _OTHER.search(question)):
        return False
    if _NAMED_CODE.search(question):
        return True
    if any(_mixed_code(w) and not _VERSION.fullmatch(w) for w in _REPORTED_CODE.findall(question)):
        return True
    words = _WORD.findall(question)
    version = _NAMED_FIRMWARE.search(question) or any(_VERSION.fullmatch(w) for w in words)
    fault = _FAULT.search(question)
    if version and fault:
        return True
    strong = version or fault or _FIELD.search(question)
    # A one-digit identifier directly followed by an action also occurs
    # in short messages. Keep "A4 文件怎么处理" on the general path.
    if first := _WORD.match(question):
        tail = question[first.end() :].lstrip(" ,，:的\t")
        if (
            _mixed_code(first[0])
            and not _VERSION.fullmatch(first[0])
            and (
                _PROPOSAL.match(tail)
                or re.match(r"(?:怎么|如何|怎样|该|应该)?(?:处理|解决|修复|办)", tail)
            )
        ):
            return True
    return any(
        _mixed_code(w) and not _VERSION.fullmatch(w) and (strong or _IMPLICIT.fullmatch(w))
        for w in words
    )


_REMEDY_LINE = re.compile(r"(?m)(?:^|[\t|]) *处理办法 *(?:[:：=][^\r\n|]*|(?=\r?$))")


def unchecked_remedy(query: str, reply: dict) -> bool:
    """Also catch terse questions when a generic answer quotes the reserved field."""
    if not reply.get("grounded"):
        return False
    question = query.translate(_WIDTH)
    if not _NAMED_CODE.search(question) and not any(
        _mixed_code(w) and not _VERSION.fullmatch(w) for w in _WORD.findall(question)
    ):
        return False
    for n, hit in enumerate(reply["citations"], 1):
        spans = [s for s in reply.get("supports", ()) if s["citation"] == n]
        for line in _REMEDY_LINE.finditer(hit.get("text", "")):
            # In a column-ordered PDF the header and its cells need not
            # be consecutive. Only the verified table reader can bind them.
            if hit.get("modality") == "pdf" or not spans:
                return True
            if any(s["start"] < line.end() and s["end"] > line.start() for s in spans):
                return True
    return False


_MESSAGES = {
    "incomplete": (
        "请提供型号、固件版本和一个故障码，以便核对当前手册。",
        "Provide the model, firmware version and one fault code to check current manuals.",
    ),
    "conflict": (
        "当前资料对该故障码的说明不一致。请在工单核对中逐条查看来源。",
        "Current records disagree. Review the sources in the ticket check.",
    ),
    "historical_request": (
        "这里仅核对当前手册。请打开当时保存的引用查看旧版本。",
        "This check covers current manuals only. Reopen a saved citation for the old revision.",
    ),
    "unknown_field": (
        "请单独询问该故障码的处理办法。",
        "Ask for the remedy for this fault code separately.",
    ),
    "unverified": (
        "当前资料不足以确认该故障码对应的处理办法。",
        "The current evidence does not establish a remedy for this fault code.",
    ),
}


def _refusal(query, reason):
    if reason in {"missing_tags", "ambiguous_tags", "multiple_codes", "no_code"}:
        reason = "incomplete"
    zh, en = _MESSAGES.get(reason, _MESSAGES["unverified"])
    message = zh if re.search(r"[\u3400-\u9fff]", query) else en
    return dict(grounded=False, answer=message, citations=[], supports=[])


def answer_ticket(kb, db, who, query, collection, limit):
    """Review every candidate before applying the display limit, including on follow-ups."""
    from .followup import _Snapshot

    scope(who, collection)
    if len(query) > 1024:
        return _refusal(query, "unverified")
    request = TicketRequest(question=query, collection=collection)
    with kb.connection() if db is None else nullcontext(db) as conn:
        checked = _resolve(kb, conn, who, request, bind_code=True)
        if checked["status"] != "consistent" or not checked["citations"] or checked["missing_ids"]:
            return _refusal(query, checked["reason"])
        snapshot = _Snapshot(conn)
        citations, supports = [], []
        for n, ref in enumerate(checked["citations"][:limit], 1):
            hit = snapshot.evidence(who, ref["evidence_id"])
            citations.append(hit)
            for key in ("code", "quote"):
                start, end = ref[key + "_start"], ref[key + "_end"]
                if not 0 <= start < end <= len(hit["text"]) or hit["text"][start:end] != ref[key]:
                    return _refusal(query, "unverified")
                supports.append(dict(citation=n, start=start, end=end, quote=ref[key]))
    markers = " ".join(f"[{i + 1}]" for i in range(len(citations)))
    return dict(
        grounded=True,
        answer=f"{checked['citations'][0]['quote']} {markers}",
        citations=citations,
        supports=supports,
    )
