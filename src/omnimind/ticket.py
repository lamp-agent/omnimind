"""Deterministic, scoped support triage. Only quote explicit values from current records."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING

from pydantic import Field, model_validator

from .evidence_review import (
    LookupRequest,
    ReviewRequest,
    _check_fields,
    _Code,
    _lookup_rows,
    _selected_rows,
    _Selection,
)
from .record_fields import CODE_PATTERN
from .record_scope import RecordScope
from .storage import scope

if TYPE_CHECKING:
    from .storage import Catalog
    from .types import Principal

# A fullwidth keyboard can produce "ｖ２" or "Ｅ１８". Fold only ASCII-width
# variants for parsing. In particular, do not fold arbitrary compatibility
# numerals or rewrite the user's question, document tags or source text.
_WIDTH = {i: i - 0xFEE0 for i in range(0xFF01, 0xFF5F)} | {0x3000: ord(" ")}
_WORD = re.compile(CODE_PATTERN)
_VERSION = re.compile(r"v\d+(?:[._-]\d+)*(?:-[a-z]+\d*)?", re.ASCII | re.I)
_NAMED_FIRMWARE = re.compile(
    r"(?:(?:固件(?:版本)?|(?:软件)?版本)号?[ \t]*[为是]?|"
    r"(?<![a-z])(?:firmware(?:[ \t]+version)?|version|fw)(?:[ \t]+is\b)?)"
    r"[ \t:：=]*[(（]?[ \t]*v?([0-9]+(?:[._-][0-9]+)*(?:-[a-z]+[0-9]*)?)(?![a-z0-9_-]|\.[a-z0-9])",
    re.ASCII | re.I,
)
# A Han character can abut a firmware token. Don't split ASCII product
# codes such as TV3, and don't change the original question in receipts.
_VERSION_BOUNDARY = re.compile(r"(?:(?<=[\u3400-\u9fff])|[(（][ \t]*)(?=v[0-9])", re.ASCII | re.I)
_NAMED_MODEL = re.compile(
    r"(?:(?:型号|机型)[ \t]*[为是]?[ \t:：=]*|产品(?:名称)?[ \t]*[为是:：=][ \t:：=]*|"
    r"(?<![a-z])(?:product(?:[ \t]+(?:name|model))?|model(?:[ \t]+name)?)"
    r"(?:[ \t]+is\b)?[ \t:：=]+)"
    r"([a-z0-9\u3400-\u9fff]+(?:[._/-][a-z0-9\u3400-\u9fff]+)*)",
    re.ASCII | re.I,
)
# Codes such as 404 and TIMEOUT are unambiguous after an explicit label.
# Keep unrelated numbers and ordinary words out of the implicit code list.
_NAMED_CODE = re.compile(
    r"(?:(?:故障|错误|报错|告警|警告|异常|报警)(?:码|代码|编码|编号|号)[ \t]*[为是]?[ \t:：=]*|"
    r"(?<![a-z])(?:error|fault|alarm|diagnostic)[ _-]*code(?:[ \t]+is\b)?[ \t:：=]+|"
    r"(?:(?<![a-z])code|代码|编号)[ \t]*[:：=][ \t]*)"
    rf"[《“‘\x22']?({CODE_PATTERN})",
    re.ASCII | re.I,
)
# "报 E17" is a code even when E17 is also used as a document tag. A word
# or a number alone still needs an explicit code label.
_REPORTED_CODE = re.compile(
    r"(?:(?:报错|告警|警告|异常|报警|显示|出现|报)|"
    r"(?<![a-z])(?:reports?|shows?|displays?|error|fault|alarm)\b)"
    r"[ \t:：=]*"
    rf"[《“‘\x22']?({CODE_PATTERN})",
    re.ASCII | re.I,
)
# A product immediately before the firmware may be outside the visible tag
# vocabulary. Do not silently carry another product across that combination.
_SEPARATOR = r"""[\s,，;；:：。"“”‘’'「」()（）【】]"""
_BEFORE_VERSION = re.compile(
    rf"(?<![a-z0-9._/-])({CODE_PATTERN}){_SEPARATOR}+(?=v[0-9])", re.ASCII | re.I
)
_HAN_NAME = r"[\u3400-\u9fff]+(?:[/、][\u3400-\u9fff]+)*"
_CJK_BEFORE_VERSION = re.compile(
    rf"(?:^|{_SEPARATOR})({_HAN_NAME})(?={_SEPARATOR}+v[0-9])", re.ASCII | re.I
)
_AFTER_VERSION = re.compile(
    rf"(?<![a-z0-9._/-]){_VERSION.pattern}\s*[(（]\s*({_HAN_NAME}|{CODE_PATTERN})\s*[)）]",
    re.ASCII | re.I,
)
_BEFORE_REPORT = re.compile(rf"(?:^|{_SEPARATOR})({_HAN_NAME}){_SEPARATOR}*$")
_USING_MODEL = re.compile(
    r"(?:请问)?(?:客户|用户|我们|我|这边)?(?:目前|现在|正在)?(?:使用|用)(?:的)?[是为]"
)
_VERSION_PREFIXES = frozenset(
    "at build firmware for from fw in is of on release running to using version with "
    "固件 固件版本 版本 版本号 软件版本 使用 运行的是 在 升级到 更新到 请问 你好 您好 请教 "
    "客户反馈 客户咨询 用户反馈 用户咨询 设备异常".split()
)
# Ticket checks read current records only. An explicitly requested older
# manual needs a retained citation, even if the caller supplies a field.
_HISTORY = re.compile(
    r"上(?:一|个|一个)?版|前一版|[旧老]版|历史(?:版本|记录)|(?:先前|之前)版本?|"
    r"(?:修改|修订|更新|变更)前|"
    r"(?:旧|老|原|先前|之前|历史)"
    r"\s*的?\s*(?:用户|操作|维修|服务|技术|产品)?(?:手册|文档|指南|说明书|资料|处理办法)|"
    r"\b(?:old|older|previous|prior|superseded|historical)\s+"
    r"(?:(?:user|service|product|support)\s+)?(?:manual|guide|documentation|revision|edition)\b|"
    r"\b(?:old|older|previous|prior|historical)\s+(?:version|release)\b",
    re.ASCII | re.I,
)
_ACTION = re.compile(
    r"处理|处置|措施|怎么办|如何修|怎么修|解决|应对|怎么做|排查|排障|故障排除|修复|"
    r"(?:如何|怎么|怎样|建议|推荐)操作|操作(?:步骤|方法|指引)|应当做|"
    r"(?:排除|恢复|补救|消除)(?:办法|方法|步骤)|应急预案|"
    r"\b(?:fix|remedy|resolve|resolution|troubleshoot|what (?:should|can|do) (?:i|we) (?:do|try))\b",
    re.ASCII | re.I,
)
_OTHER = re.compile(
    r"谁|处理人|处理器|操作系统|经办人|负责人|联系人|处理进度|处理状态|"
    r"原因|为什么|为何|含义|意思|代表什么|售价|价格|保修|费用|额度|时长|多久|用时|耗时|收费|成本|责任人|截止|"
    r"\b(?:cause|meaning|means?|why|warranty|price|costs?|duration|fees?|how (?:long|much))\b",
    re.ASCII | re.I,
)


class TicketRequest(_Selection):
    question: str = Field(min_length=1, max_length=1024, pattern=r"\S")
    code: _Code | None = None
    field: str | None = Field(None, min_length=1, max_length=64)
    expected: str | None = Field(None, min_length=1, max_length=160)

    @model_validator(mode="after")
    def validate_fields(self):
        # Keep the public field syntax identical to the explicit evidence check.
        ReviewRequest(
            evidence_ids=["validation"], field=self.field or "处理办法", expected=self.expected
        )
        return self


def _tag_word(tag):
    kind, value = RecordScope.tag_kind(tag)
    if kind == "version" and value[:1].lower() != "v":
        value = "v" + value
    return value.lower()


def _matching_tags(db, who, collection, words):
    """Resolve only literal question tokens in the caller's visible tag vocabulary."""
    where, args = scope(who, collection)
    result = {}
    if not words:
        return result
    # Ignore unmentioned tags. Returns no document metadata or unrestricted tag lists.
    # Keep the original, case-sensitive metadata in the eventual selection.
    # Only the declared model or firmware value may match a word in the question.
    keys = set(words) | {w[1:] for w in words if _VERSION.fullmatch(w)}
    rows = db.execute(
        f"""SELECT DISTINCT t.value FROM documents d JOIN json_each(d.tags) t
            WHERE {where} AND lower(trim(substr(t.value,
                instr(replace(replace(t.value, '：', ':'), '=', ':'), ':')+1)))
                IN (SELECT value FROM json_each(?))""",
        [*args, json.dumps(sorted(keys))],
    )
    for row in rows:
        tag = row[0]
        key = _tag_word(tag)
        if key in words:
            result.setdefault(key, set()).add(tag)
    return result


def _mixed_code(word):
    return any(c.isdigit() for c in word) and any(c.isalpha() for c in word)


def _model_names(question):
    """Keep product cues separate from the ASCII code tokenizer and caller's filters."""
    earlier = []

    def separate_code(match):
        # In "银杏报E17" and "型号为银杏报E17" the report verb ends the name.
        if match.re is _REPORTED_CODE and not _mixed_code(match[1]):
            return match[0]
        if name := _BEFORE_REPORT.search(match.string, 0, match.start()):
            earlier.append(name[1])
        return " " + match[1]

    text = _REPORTED_CODE.sub(separate_code, _NAMED_CODE.sub(separate_code, question))
    declared = {value.lower() for value in _NAMED_MODEL.findall(text)}
    adjacent = set()
    for cue in earlier + _CJK_BEFORE_VERSION.findall(text) + _AFTER_VERSION.findall(text):
        if _NAMED_MODEL.fullmatch(cue):
            continue
        prefix = _USING_MODEL.match(cue)
        name = cue[prefix.end() :] if prefix else cue
        if name.endswith(("机型", "型号")) and len(name) > 2:
            name = name[:-2]
        if name and name not in _VERSION_PREFIXES:
            adjacent.add(name.lower())
    return declared, adjacent


def _parse(db, who, request, question):
    # Make a labeled bare number participate in exactly the same checks as v3.
    # An explicit caller filter cannot erase a conflicting version in the question.
    question = _NAMED_FIRMWARE.sub(lambda item: " v" + item[1], question)
    question = _VERSION_BOUNDARY.sub(" ", question)
    raw = _WORD.findall(question)
    words = {word.lower(): word for word in raw}
    declared, adjacent = _model_names(question)
    # The code tokenizer only returns ASCII words. For a Chinese name require
    # an exact, visible product tag before inferring a filter from the text.
    chinese = {name for name in adjacent | declared if re.fullmatch(r"[\u3400-\u9fff]+", name)}
    known = _matching_tags(db, who, request.collection, words.keys() | chinese)
    for name in sorted(chinese):
        products = {t for t in known.get(name, ()) if RecordScope.tag_kind(t)[0] == "model"}
        if products:
            words[name] = name
            known[name] = products
    required = request.required_tags or []
    tags = list(required)
    ambiguous = False
    codes = {}
    if request.code is not None:
        codes[request.code.lower()] = request.code
    for declared_code in _NAMED_CODE.findall(question):
        codes.setdefault(declared_code.lower(), declared_code)
    for reported in _REPORTED_CODE.findall(question):
        if _mixed_code(reported) and not _VERSION.fullmatch(reported):
            codes.setdefault(reported.lower(), reported)
    explicit = {_tag_word(tag): tag for tag in required}
    for word, original in words.items():
        if word in codes:
            continue
        if word in explicit:
            continue
        if word in known:
            if len(known[word]) != 1:
                ambiguous = True
            else:
                tags.append(next(iter(known[word])))
        elif re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", word):
            # A version without its prefix may be a second firmware in the question.
            if "v" + word not in words and "v" + word not in explicit:
                ambiguous = True
        elif _VERSION.fullmatch(word):
            # Never silently drop an unknown version from the scope.
            if len(original) > 80:
                ambiguous = True
            else:
                tags.append(original)
        elif _mixed_code(word):
            codes[word] = original
    versions = [t for t in tags if RecordScope.tag_kind(t)[0] == "version" or _VERSION.fullmatch(t)]
    typed = [t for t in tags if RecordScope.tag_kind(t)[0] == "model"]
    # Unrecognized key/value tags (department, region, etc.) can narrow the
    # search, but do not establish the product. Without a typed model, two
    # ordinary labels cannot tell us which one names the product.
    bare = [
        t for t in tags if t not in versions and t not in typed and not re.search(r"[:：=＝]", t)
    ]
    models = typed or bare
    # Ordinary prose can precede a version. An unknown adjacent word alone
    # cannot establish a product. Check it if a filter could otherwise carry
    # over from an earlier request, or the question names two Chinese models.
    if models and (required or chinese.intersection(words)):
        declared.update(adjacent)
        for candidate in _BEFORE_VERSION.findall(question):
            key = candidate.lower()
            if key not in codes and key not in _VERSION_PREFIXES and any(c.isalpha() for c in key):
                declared.add(key)
    if not declared.issubset({_tag_word(t) for t in models}):
        ambiguous = True
    if typed and any(t not in required for t in bare):
        ambiguous = True
    code = next(iter(codes.values())) if len(codes) == 1 else None
    if len(codes) > 1:
        reason = "multiple_codes"
    elif code is None or not 2 <= len(code) <= 64:
        reason = "no_code"
        code = None
    elif ambiguous or len(versions) > 1 or len(tags) > 8 or len(models) > 1:
        reason = "ambiguous_tags"
    elif not models or not versions:
        reason = "missing_tags"
    else:
        reason = None
    return code, tags, reason


def resolve_ticket(
    kb: Catalog, who: Principal, request: TicketRequest, *, bind_code: bool = True
) -> dict:
    """Return an exact field or an explicit reason to ask for clarification.

    bind_code=False is an evaluation control. Clients always use the bound check.
    """
    # Resolve tags, lookup candidates and check every value in the same read transaction.
    with kb.connection() as db:
        return _resolve(kb, db, who, request, bind_code)


def _resolve(kb, db, who, request, bind_code):
    question = request.question.translate(_WIDTH)
    code, tags, reason = _parse(db, who, request, question)
    field = request.field or "处理办法"
    output = dict(
        status="insufficient",
        reason=reason,
        code=code,
        required_tags=tags,
        field=field,
        expected=request.expected,
        # Replaying an inferred field as an explicit instruction changes the intent check.
        requested=request.model_dump(exclude={"question"}, exclude_none=True),
        answer="",
        citations=[],
        missing_ids=[],
    )
    if _HISTORY.search(question):
        return {**output, "reason": "historical_request"}
    if reason:
        return output
    if request.field is None and (not _ACTION.search(question) or _OTHER.search(question)):
        return {**output, "reason": "unknown_field"}
    filters = dict(collection=request.collection, required_tags=tags)
    selected = _lookup_rows(db, who, LookupRequest(code=code, limit=6, **filters))
    if selected["truncated"]:
        return {**output, "reason": "truncated"}
    ids = [row["evidence_id"] for row in selected["hits"]]
    if not ids:
        return {**output, "reason": "no_match"}
    check = ReviewRequest(
        evidence_ids=ids,
        field=field,
        expected=request.expected,
        code=code if bind_code else None,
        **filters,
    )
    rows = _selected_rows(db, who, check)
    review = _check_fields(kb, who, rows, check)
    published = {row["id"]: row["created_at"] for row in rows}
    for item in review["citations"]:
        item["created_at"] = published[item["evidence_id"]]
    status = review["status"]
    answer = ""
    reason = status
    if status == "insufficient":
        # A manual can cover the requested version but list this code only for another.
        reason = "missing_field" if review["missing_ids"] else "no_match"
    elif status in ("matched", "mismatch", "consistent"):
        answer = review["citations"][0]["value"]
    return {
        **output,
        **review,
        "answer": answer,
        "reason": reason,
    }
