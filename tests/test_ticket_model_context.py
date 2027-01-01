"""A saved model selection must still agree with the customer's current ticket."""

from contextlib import closing

import pytest

from omnimind.core import KnowledgeBase
from omnimind.storage import Catalog
from omnimind.ticket import TicketRequest, resolve_ticket
from omnimind.types import Principal

_BOTH = Principal("team", frozenset({"guides", "supplement"}))
_LARK_ONLY = Principal("team", frozenset({"guides"}))
_GINKGO = (
    "银杏，固件v3，报E17",
    "银杏：v3报E17",
    "“银杏” v3 报E17",
    "银杏报E17，固件v3",
    "银杏 报 E17，固件v3",
    "银杏，报E17，固件v3",
    "银杏，故障码：E17，固件版本：v3",
    "V3（银杏）报E17",
    "银杏。固件3，报E17",
    "客户用的是银杏，固件版本v3，报E17",
    "银杏机型，v3报E17",
    "银杏，v3，报E17",
)


@pytest.fixture(scope="module")
def manuals(tmp_path_factory):
    root = tmp_path_factory.mktemp("model-context")
    editor = Principal("team", _BOTH.collections, True)
    with pytest.MonkeyPatch.context() as env:
        env.setenv("OMNIMIND_ENCODER", "local")
        env.setenv("OMNIMIND_AUDIO_MODE", "off")
        with closing(KnowledgeBase(root / "catalog")) as kb:
            for name, collection, action in (
                ("云雀", "guides", "查看通知"),
                ("银杏", "supplement", "打开帮助页"),
            ):
                path = root / f"{name}.txt"
                path.write_text(
                    f"型号: {name}\n固件版本: v3\n故障码: E17\n处理办法: {action}", encoding="utf8"
                )
                kb.ingest(editor, path, collection, tags=[f"型号:{name}", "v3"])
    with closing(Catalog(root / "catalog")) as catalog:
        yield catalog


def _ask(manuals, question, *, model="云雀", expected="查看通知", who=_BOTH):
    request = TicketRequest(
        question=question, required_tags=[f"型号:{model}", "v3"], expected=expected
    )
    return resolve_ticket(manuals, who, request)


@pytest.mark.parametrize("context", (*_GINKGO, "银杏/云雀 v3 报E17"))
@pytest.mark.parametrize("who", [_BOTH, _LARK_ONLY], ids=["both", "lark-only"])
def test_previous_model_never_confirms_a_different_or_ambiguous_ticket(manuals, context, who):
    result = _ask(manuals, f"{context}，怎么处理？", who=who)
    assert result["status"] == "insufficient" and result["reason"] == "ambiguous_tags"
    assert not result["answer"] and not result["citations"]
    if who == _LARK_ONLY:
        assert "型号:银杏" not in result["required_tags"]


@pytest.mark.parametrize("context", _GINKGO)
def test_matching_model_returns_its_own_instructions(manuals, context):
    result = _ask(manuals, f"{context}，怎么处理？", model="银杏", expected="打开帮助页")
    assert result["status"] == "matched" and result["answer"] == "打开帮助页"
    [citation] = result["citations"]
    assert citation["scope"]["model"]["value"] == "银杏"
    # Resolve a new ticket from the actual question, without carrying either filter forward.
    request = TicketRequest(question=f"{context}，怎么处理？")
    inferred = resolve_ticket(manuals, _BOTH, request)
    assert inferred["status"] == "consistent" and inferred["citations"] == [citation]
    hidden = resolve_ticket(manuals, _LARK_ONLY, request)
    assert hidden["status"] == "insufficient" and not hidden["citations"]


@pytest.mark.parametrize(
    "question",
    [
        "v3报E17，怎么处理？",
        "固件 v3 报 E17，怎么办？",
        "报E17，怎么处理？",
        "客户反馈，报 E17，怎么处理？",
        "请问，报 E17，怎么处理？",
        "客户咨询，故障码 E17，怎么处理？",
        "设备异常，故障码 E17，怎么处理？",
        "故障码：E17，怎么处理？",
        "请问v3报E17怎么办？",
        "请问，云雀 v3 报E17，怎么处理？",
        "How do I fix E17 on v3?",
        "Firmware v3 reports E17. What should I do?",
    ],
)
def test_version_fault_and_greetings_preserve_the_chosen_model(manuals, question):
    result = _ask(manuals, question)
    assert result["status"] == "matched" and result["answer"] == "查看通知"
    [citation] = result["citations"]
    assert citation["scope"]["model"]["value"] == "云雀"
