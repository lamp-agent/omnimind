"""Current ticket answers must agree with the typed request and the cited manual."""

from contextlib import closing

import pytest

from omnimind.core import KnowledgeBase
from omnimind.storage import Catalog
from omnimind.ticket import TicketRequest, resolve_ticket
from omnimind.types import Principal

_READER = Principal("team", frozenset({"manuals"}))
_SELECTED = ["型号:云雀", "v3"]


def _record(model, firmware, code, action):
    return f"型号：{model}\r\n固件版本：{firmware}\r\n故障码：{code}\r\n处理办法：{action}"


@pytest.fixture(scope="module")
def manual(tmp_path_factory):
    root = tmp_path_factory.mktemp("ticket-revisions")
    source = root / "维修手册.txt"
    editor = Principal("team", _READER.collections, True)
    first = _record("云雀", "v3", "E17", "请重启控制器")
    second = "\r\n\r\n".join(
        [
            _record("云雀", "v3", "E17", "查看通知"),
            _record("云雀", "v3", "E18", "检查面板"),
            _record("云雀", "v2", "E17", "调整屏幕亮度"),
            _record("银杏", "v3", "E17", "打开帮助页"),
        ]
    )
    with pytest.MonkeyPatch.context() as env:
        env.setenv("OMNIMIND_ENCODER", "local")
        env.setenv("OMNIMIND_AUDIO_MODE", "off")
        with closing(KnowledgeBase(root / "catalog")) as kb:
            source.write_bytes(first.encode())
            old = kb.ingest(editor, source, "manuals", tags=_SELECTED)
            [saved] = kb.segments(_READER, old["id"])
            source.write_bytes(second.encode())
            kb.ingest(editor, source, "manuals", tags=[*_SELECTED, "型号:银杏", "v2"])
            historical = kb.evidence(_READER, saved["id"])
            assert historical["text"] == first and historical["is_current"] is False
    with closing(Catalog(root / "catalog")) as catalog:
        yield catalog, second


def _ask(manual, question, **options):
    catalog, _ = manual
    request = TicketRequest(question=question, **options)
    original = request.model_dump()
    result = resolve_ticket(catalog, _READER, request)
    assert request.question == question and request.model_dump() == original
    assert result["requested"] == options
    return result


@pytest.mark.parametrize(
    ("question", "prefill"),
    [
        ("型号：云雀，固件版本：ｖ２，故障码：E17，怎么处理？", {}),
        ("云雀v２报E17，怎么处理？", {}),
        ("云雀v3报Ｅ１８，怎么处理？", {"code": "E17"}),
        ("云雀v3报E１８，怎么处理？", {"code": "E17"}),
    ],
)
def test_fullwidth_question_cannot_confirm_the_prefilled_action(manual, question, prefill):
    result = _ask(manual, question, required_tags=_SELECTED, expected="查看通知", **prefill)
    assert result["status"] == "insufficient"
    assert not result["answer"] and not result["citations"]


@pytest.mark.parametrize(
    "question",
    [
        "云雀v3报E17，旧版手册写的处理办法是什么？",
        "云雀v3报E17，按照上一版手册，应该怎么处理？",
        "云雀v3报E17，上一个版本的用户手册里怎么处理？",
        "云雀v3报E17，更新前的操作说明书里怎么处理？",
        "How do I fix E17 on v3 according to the previous manual?",
    ],
)
def test_previous_manual_question_never_asserts_the_current_action(manual, question):
    for fields in ({}, {"field": "处理办法"}):
        result = _ask(manual, question, required_tags=_SELECTED, expected="查看通知", **fields)
        assert result["status"] == "insufficient" and result["reason"] == "historical_request"
        assert not result["answer"] and not result["citations"]


@pytest.mark.parametrize(
    ("question", "model", "firmware", "code", "action"),
    [
        ("云雀v3报E17，按照现行手册，怎么处理？", "云雀", "v3", "E17", "查看通知"),
        ("型号：云雀，固件版本：ｖ３，故障码：Ｅ１７，怎么处理？", "云雀", "v3", "E17", "查看通知"),
        ("云雀Ｖ３报Ｅ１８，怎么处理？", "云雀", "v3", "E18", "检查面板"),
        ("银杏Ｖ３报Ｅ１７，怎么处理？", "银杏", "v3", "E17", "打开帮助页"),
        (
            "型号：云雀，固件版本：２，故障码：E１７，怎么处理？",
            "云雀",
            "v2",
            "E17",
            "调整屏幕亮度",
        ),
    ],
)
def test_question_width_preserves_original_manual_and_offsets(
    manual, question, model, firmware, code, action
):
    catalog, source = manual
    result = _ask(manual, question)
    assert result["status"] == "consistent" and result["answer"] == action
    [cite] = result["citations"]
    opened = catalog.evidence(_READER, cite["evidence_id"])
    assert opened["is_current"] is True and opened["version"] == cite["version"] == 2
    assert opened["text"] == source
    assert source[cite["code_start"] : cite["code_end"]] == cite["code"] == code
    assert cite["quote"] == f"处理办法：{action}"
    assert cite["scope"]["model"]["value"] == model
    assert cite["scope"]["version"]["value"] == firmware
    for part in (cite, *cite["scope"].values()):
        assert source[part["quote_start"] : part["quote_end"]] == part["quote"]
