"""Exercise ranking, ACL-preserving graph expansion and strict chat citations."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest

from omnimind.answer import answer
from omnimind.types import Principal

USER = Principal("demo", frozenset({"notes", "photos"}))


class Store:
    """A bounded index double; graph neighbors can span authorized collections."""

    encoder = SimpleNamespace(name="local-v1")

    def __init__(self, *hits, links=None):
        self.hits = list(hits)
        self.links = links or {}

    def search(self, who, query, *, collection, limit):
        assert who is USER
        return [h for h in self.hits if not collection or collection == h["collection"]][:limit]

    def related(self, who, evidence_id, limit):
        assert who is USER
        return self.links.get(evidence_id, [])[:limit]


def hit(key, text, title="", collection="notes", **extra):
    return dict(id=key, title=title, text=text, collection=collection, **extra)


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("URL", "MODEL", "API_KEY", "HOPS", "READER"):
        monkeypatch.delenv(f"OMNIMIND_ANSWER_{name}", raising=False)


def test_extract_exact_sentence_with_locator():
    chunk = hit("h", "演示稿。雪松计划的截止日期是周四。天气晴朗。", page=2)
    result = answer(Store(chunk), USER, "请问雪松计划的截止日期是什么？")
    assert result == {
        "answer": "雪松计划的截止日期是周四。 [1]",
        "citations": [chunk],
        "supports": [{"citation": 1, "start": 4, "end": 17, "quote": "雪松计划的截止日期是周四。"}],
        "grounded": True,
    }


@pytest.mark.parametrize(
    ("query", "text", "title"),
    [
        ("银杏分店的电话是多少？", "莲花分店\n电话：112233\n银杏分店\n地址：北街", ""),
        ("银杏分店的电话是多少？", "银杏分店\n北街\n\n电话：112233", ""),
        ("银杏分店的电话是多少？", "银杏分店地址在北街，风铃门店电话是112233。", ""),
        ("银杏分店的电话是多少？", "风铃门店电话为112233。", "银杏分店"),
        ("银杏分店的电话是多少？", "银杏分店地址在北街。", "银杏分店电话清单"),
        ("东门分店的电话是多少？", "城东门分店电话为112233。", ""),
        ("请问和平路支行电话是多少？", "太平路支行电话为112233。", ""),
        ("What is the phone number at West Branch?", "North West Branch phone number: 123.", ""),
        (
            "What is the phone number at Lotus Branch?",
            "Juniper Branch\nPhone number: 123\nLotus Branch\nOpen Tuesdays",
            "",
        ),
        ("what is the phone number at the lotus branch?", "Juniper Branch phone number: 123.", ""),
        (
            "What is the phone number at Lotus Branch?",
            "Juniper Office phone number: 123.",
            "Lotus Branch",
        ),
        ("when is the lotus branch open?", "Juniper Branch is open Tuesday.", ""),
        (
            "When is Lotus Branch open?",
            "Lotus Branch is busy. Our Juniper Office is open Tuesday.",
            "",
        ),
        (
            "What weekly cleaning fee does Leaf Rental charge at the Sycamore Creek branch?",
            "Leaf Rental charges a weekly cleaning fee of 8 credits at the Birch Creek branch.",
            "",
        ),
    ],
)
def test_named_site_cannot_use_another_heading_or_title_as_the_requested_fact(query, text, title):
    item = hit("list", text, title)
    result = answer(Store(item), USER, query)
    assert not result["grounded"] and result["citations"] == result["supports"] == []


@pytest.mark.parametrize(
    ("query", "text", "expected"),
    [
        (
            "帮我查银杏分店的电话是多少？",
            "莲花分店\r\n电话：112233\r\n银杏分店\r\n地址：北街\r\n电话：778899\r\n莲花分店",
            "银杏分店\r\n地址：北街\r\n电话：778899",
        ),
        (
            "和平路支行电话是多少？",
            "和平路支行周一营业；电话：112233。",
            "和平路支行周一营业；电话：112233。",
        ),
        (
            "望月书院乌鸦校区的迎新活动是什么时间？",
            "望月書院天鵝校區沒有活動。望月書院烏鴉校區的迎新活動是星期三。",
            "望月書院烏鴉校區的迎新活動是星期三。",
        ),
        (
            "what is the phone number at the lotus branch?",
            "Juniper Branch phone number: 123. Lotus Branch phone number: 234.",
            "Lotus Branch phone number: 234.",
        ),
        (
            "When is the Hawthorn branch open?",
            "Westfield branch: open Saturday; Hawthorn branch: open Thursday.",
            "Hawthorn branch: open Thursday.",
        ),
    ],
)
def test_target_site_quote_starts_at_its_own_heading_and_preserves_offsets(query, text, expected):
    item = hit("contacts", text)
    result = answer(Store(item), USER, query)
    assert result["answer"] == expected + " [1]" and result["citations"] == [item]
    start = text.index(expected)
    assert result["supports"] == [
        {"citation": 1, "start": start, "end": start + len(expected), "quote": expected}
    ]


def test_site_can_be_the_title_only_when_the_body_has_the_fact():
    item = hit("doc", "The standard exchange period is 25 days.", "Westfield Branch")
    q = "What is the standard exchange period at the Westfield branch?"
    assert answer(Store(item), USER, q)["answer"] == item["text"] + " [1]"


def test_second_hop_cannot_supply_a_missing_attribute_from_another_site(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    a = hit("a", "Echo Institute Hartwell campus shuttle service is running.")
    b = hit("b", "Echo Institute Bluewater campus shuttle fee is 12 credits.")
    kb = Store(a, links={"a": [b]})
    q = "What is the shuttle fee for the Hartwell campus of Echo Institute?"
    assert not answer(kb, USER, q)["grounded"]


@pytest.mark.parametrize(
    ("question", "text"),
    [
        ("What is the Git branch name?", "The name of the branch in Git is release-4."),
        ("How do I install Microsoft Office?", "Install Office using your Microsoft account."),
    ],
)
def test_software_terms_can_still_use_ordinary_passage_reading(question, text):
    assert answer(Store(hit("app", text)), USER, question)["answer"] == text + " [1]"


@pytest.mark.parametrize(
    ("question", "text"),
    [
        (
            "What was the 2026 rental fee at the Canyon studio?",
            "The 2025 rental fee at the Canyon studio was £10. The 2026 fee at the Canal studio is £12.",
        ),
        (
            "落日剧场的演出票取票截止时间是什么时候？",
            "晨光剧场的演出票取票截止时间是16点。落日剧场的演出票请到三楼取票。",
        ),
        (
            "What time does the last tram depart from the Aspen campus?",
            "The first tram departs from the Aspen campus at 07:50.",
        ),
        (
            "When does the morning tour begin at Gull Gallery?",
            "Gull Gallery is near the lake. The afternoon tour begins at 3 pm.",
        ),
        ("柳林校区的班车几点出发？", "柳林校区的班车从北门出发。"),
        ("What is the ZT-17 rate at Haze Depot?", "Haze Depot sets the OP-17 rate at 42 credits."),
        (
            "Which badge do River Grove staff use at the Central desk?",
            "At the Central desk, River Bend staff use a grey badge. River Grove staff sign a form.",
        ),
    ],
)
def test_named_site_qualifiers_stay_with_the_active_record(question, text):
    assert not answer(Store(hit("one", text)), USER, question)["grounded"]


@pytest.mark.parametrize(
    ("question", "text", "value", "excluded"),
    [
        (
            "2026年青洲社区的“风信”计划每人可领取多少棵柳树苗？",
            "“风信”计划的柳树苗按人发放。2025年港口社区每人领两棵。2026年青洲社区每人可领取四棵。",
            "四棵",
            "两棵",
        ),
        (
            "What does the Laurel desk at Sea Glass Studio use for Silver Lake deliveries?",
            "Sea Glass Studio uses two desks for Silver Lake deliveries. The Laurel desk uses a linen bag. The Pine desk uses a box.",
            "linen bag",
            "box",
        ),
        (
            "What is the pickup address of Ridge Branch?",
            "The pickup address of Ridge Branch is Counter Three in Atrium Hall.",
            "Counter Three",
            None,
        ),
        (
            "What time does the first tram depart from the Aspen campus?",
            "The first tram departs from the Aspen campus at 07:50.",
            "07:50",
            None,
        ),
        (
            "青禾茶社河岸店的招牌茶是什么？",
            "青禾茶社有多个品种。东门店的招牌茶是乌龙。河岸店的招牌茶是茉莉花茶。",
            "茉莉花茶",
            "乌龙",
        ),
    ],
)
def test_shared_topic_is_supported_by_a_local_site_quote(question, text, value, excluded):
    result = answer(Store(hit("one", text)), USER, question)
    assert result["grounded"] and value in result["answer"]
    assert not excluded or excluded not in result["answer"]
    assert len(result["supports"]) == 1
    support = result["supports"][0]
    assert value in text[support["start"] : support["end"]] == support["quote"]


@pytest.mark.parametrize(
    ("question", "text", "title", "wanted"),
    [
        (
            "When does Sea Willow's Ivy Branch close?",
            "Sea Willow runs a reading club. Ivy Branch closes on Friday.",
            "",
            "Friday",
        ),
        (
            "When does Sea Willow’s Ivy Branch close?",
            "Ivy Branch at Sea Willow closes on Tuesday.",
            "",
            "Tuesday",
        ),
        (
            "How many books can I borrow from Sea Willow's Ivy Branch?",
            "Ivy Branch allows readers to borrow six books.",
            "Sea Willow",
            "six books",
        ),
        (
            "青禾茶社河岸店的招牌茶是什么？",
            "青禾茶社在河岸店的招牌茶是白牡丹。",
            "",
            "白牡丹",
        ),
        (
            "What is the price of admission at Westfield branch?",
            "The price of admission at Westfield branch is free.",
            "",
            "free",
        ),
    ],
)
def test_location_owner_in_same_row_intro_or_title(question, text, title, wanted):
    result = answer(Store(hit("one", text, title)), USER, question)
    assert result["grounded"] and wanted in result["answer"]
    assert wanted in result["supports"][0]["quote"]


@pytest.mark.parametrize(
    ("question", "text", "title"),
    [
        (
            "When does Sea Willow's Ivy Branch close?",
            "Ivy Branch at Windy Grove closes on Tuesday.",
            "",
        ),
        (
            "When does Sea Willow's Ivy Branch close?",
            "Windy Grove's Ivy Branch closes on Tuesday.",
            "Sea Willow",
        ),
        (
            "When does Sea Willow's Ivy Branch close?",
            "Sea Willow offers a club.\n\nIvy Branch closes on Tuesday.",
            "",
        ),
        (
            "How many books can I borrow from Sea Willow's Ivy Branch?",
            "Sea Willow runs a reading club. Ivy Branch allows members to borrow books.",
            "",
        ),
        (
            "How many seats does the Meadow branch offer in 2026?",
            "In 2026 the Meadow branch offers seats on request.",
            "",
        ),
        (
            "When does Sea Willow's Ivy Branch close?",
            "Ivy Branch at Windy Grove closes on Tuesday.",
            "Sea Willow",
        ),
        (
            "南桥茶社河岸店的招牌茶是什么？",
            "青禾茶社在河岸店的招牌茶是白牡丹。",
            "",
        ),
    ],
)
def test_explicit_owner_and_amount_cannot_be_satisfied_by_similar_names_or_dates(
    question, text, title
):
    result = answer(Store(hit("one", text, title)), USER, question)
    assert not result["grounded"] and not result["supports"]


def test_filter_conflicting_year_and_handle_headings():
    older = hit("a", "Aurora annual revenue in 2020 was $60.")
    new = hit("b", "Aurora annual revenue 2021\n$110.")
    result = answer(Store(older, new), USER, "What was Aurora annual revenue in 2021?")
    assert result["grounded"]
    assert result["citations"] == [new]
    assert "$110" in result["answer"] and "$60" not in result["answer"]


@pytest.mark.parametrize(
    ("query", "segments"),
    [
        ("Which team?", []),
        ("2024 fall meeting date", [hit("x", "2023 fall meeting date was September 2.")]),
        ("Aurora project budget?", [hit("a", "The Aurora Project is in Tokyo.")]),
        ("海洋工程的造价是多少？", [hit("a", "海洋工程即将开始。")]),
        ("Open day?", [hit("a", "", "Open day", modality="image")]),
        ("Open day?", [hit("a", "Other notes", "Open day")]),
        ("What is the meeting code?", [hit("x", "What is the meeting code?")]),
        ("Where is it?", [hit("a", "Where is it? No idea.")]),
    ],
)
def test_refusal_for_insufficient_or_irrelevant_evidence(query, segments):
    result = answer(Store(*segments), USER, query)
    assert not result["grounded"]
    assert not result["citations"]


def test_merge_two_sources_with_same_subject_and_avoid_extra_repeats():
    date = hit("x", "Orchid opens on Tuesday.", page=4)
    room = hit("y", "Orchid venue is Room 7.", start=37.2, end=48.7)
    reply = answer(Store(date, date, room), USER, "When does Orchid open and what is its venue?")
    assert reply["grounded"]
    assert "[1]" in reply["answer"] and "[2]" in reply["answer"]
    assert {p["id"] for p in reply["citations"]} == {"x", "y"}
    assert not answer(Store(date, room), USER, "Orchid opening and venue", limit=1)["grounded"]


def test_second_hop_only_when_enabled_and_scope_preserved(monkeypatch):
    start = hit("x", "The winner of the Lantern award is Atlas.")
    linked = hit("y", "Atlas has director Mira.")
    other = hit("z", "The Lantern award director is not public.", collection="photos")
    kb = Store(start, links={"x": [other, linked]})
    question = "Who is the director of the Lantern award winner?"
    assert not answer(kb, USER, question, collection="notes")["grounded"]
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    reply = answer(kb, USER, question, collection="notes")
    assert reply["grounded"]
    assert "Mira" in reply["answer"]
    assert reply["citations"] == [start, linked]


def test_invalid_settings(monkeypatch):
    with pytest.raises(ValueError):
        answer(Store(), USER, "  ")
    with pytest.raises(ValueError):
        answer(Store(), USER, "hi", limit=0)
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "3")
    with pytest.raises(ValueError):
        answer(Store(), USER, "hello")


@pytest.fixture
def server(monkeypatch):
    recorder = SimpleNamespace(calls=[], status=200, content="{}")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            recorder.calls.append((self.path, self.headers.get("Authorization"), data))
            self.send_response(recorder.status)
            self.end_headers()
            self.wfile.write(
                json.dumps({"choices": [{"message": {"content": recorder.content}}]}).encode()
            )

    with HTTPServer(("127.0.0.1", 0), Handler) as httpd:
        t = threading.Thread(
            target=httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True
        )
        t.start()
        monkeypatch.setenv(
            "OMNIMIND_ANSWER_URL", f"http://127.0.0.1:{httpd.server_port}/v1/chat/completions"
        )
        monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "fixture")
        monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "local-fixture")
        try:
            yield recorder
        finally:
            httpd.shutdown()
            t.join(timeout=3)


def test_real_http_roundtrip_minimizes_data_and_builds_indices(server):
    date = hit("a", "Orchid opens on Tuesday.", source="private://a", page=8)
    room = hit("b", "Orchid venue is Room 7.", source="private://b", start=2)
    extra = hit("c", "Unrelated private data.")
    server.content = json.dumps(
        {
            "claims": [
                {
                    "text": "Orchid opens in Room 7 on Tuesday.",
                    "evidence": [
                        {"index": 2, "quote": "Orchid venue is Room 7."},
                        {"index": 1, "quote": "Orchid opens on Tuesday."},
                    ],
                },
                {
                    "text": "Orchid opens on Tuesday.",
                    "evidence": [{"index": 1, "quote": "Orchid opens on Tuesday."}],
                },
            ]
        }
    )
    reply = answer(Store(date, room, extra), USER, "Orchid opens and venue")
    assert reply["grounded"]
    assert (
        reply["answer"] == "Orchid opens in Room 7 on Tuesday. [1][2]\nOrchid opens on Tuesday. [2]"
    )
    assert reply["citations"] == [room, date]
    assert reply["supports"] == [
        {"citation": i, "start": 0, "end": len(h["text"]), "quote": h["text"]}
        for i, h in enumerate([room, date], 1)
    ]
    [(path, auth, data)] = server.calls
    assert path == "/v1/chat/completions" and auth == "Bearer local-fixture"
    assert data["model"] == "fixture" and data["response_format"] == {"type": "json_object"}
    assert "private" not in str(data)
    assert len(json.loads(data["messages"][1]["content"])["excerpts"]) == 2


@pytest.mark.parametrize(
    ("index", "quote", "text"),
    [
        (2, "Orchid", "Orchid"),
        (0, "Orchid", "Orchid"),
        ("1", "Orchid", "Orchid"),
        (1, "to be confirmed", "Orchid to be confirmed"),
        (1, "Orchid", "Orchid on day 9."),
        (1, "Orchid", "Orchid [21]"),
        (1, "Orchid", "Orchid https://example.com"),
        (1, "Orchid", "Click the button"),
    ],
)
def test_reject_invalid_evidence(server, index, quote, text):
    server.content = json.dumps(
        {"claims": [{"text": text, "evidence": [{"index": index, "quote": quote}]}]}
    )
    result = answer(Store(hit("h", "Orchid blooms.")), USER, "Orchid")
    assert not result["grounded"] and not result["citations"]


def test_quote_agreement_uses_local_location_and_ignores_untrusted_fields(monkeypatch, server):
    from omnimind import quote_reader

    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "quote")
    first = hit("a", "The earlier report gives -5 degrees.", source="never-send://a")
    second = hit(
        "b", "📎 Current report: -5 degrees. Corrected: 12 degrees.", source="never-send://b"
    )

    def candidates(items, query):
        assert items == [first, second]
        return [
            (
                9,
                h,
                {
                    "citation": 1,
                    "start": h["text"].index(q),
                    "end": h["text"].index(q) + len(q),
                    "quote": q,
                },
            )
            for h, q in [(first, "-5"), (second, "12")]
        ]

    monkeypatch.setattr(quote_reader, "_candidates", candidates)
    kb = Store(first, second)
    for payload in (
        '{"answer":"5"}',
        '{"answer":"1.2"}',
        '{"answer":"12","citation":1}',
        '{"answer":""}',
        "null",
    ):
        server.content = payload
        denied = answer(kb, USER, "What temperature did the report record?")
        assert not denied["grounded"] and not denied["supports"]
    server.content = '{"answer":"12"}'
    accepted = answer(kb, USER, "What temperature did the report record?")
    assert accepted["citations"] == [second] and accepted["answer"] == "12 [1]"
    assert accepted["supports"][0]["start"] == second["text"].index("12")
    payload = server.calls[-1][2]
    assert payload["response_format"]["type"] == "json_schema"
    assert "never-send" not in json.dumps(payload)
    assert not answer(kb, USER, "What temperature did the report record?", limit=1)["grounded"]


def test_quote_reader_local_rejection_never_calls_provider(monkeypatch, server):
    from omnimind import quote_reader

    src = hit("a", "The earlier report gives -5 degrees.")
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "quote")
    monkeypatch.setattr(quote_reader, "_candidates", lambda *a: [(-10, src, {"quote": "5"})])
    assert not answer(Store(src), USER, "How cold?")["grounded"]
    assert not server.calls
    monkeypatch.delenv("OMNIMIND_ANSWER_URL")
    with pytest.raises(RuntimeError, match="OMNIMIND_ANSWER_URL"):
        answer(Store(src), USER, "How cold?")


def test_refusal_and_transport_errors_are_distinct(server):
    kb = Store(hit("x", "Orchid blooms in spring."))
    server.content = '{"claims":[]}'
    result = answer(kb, USER, "Orchid")
    assert not result["grounded"] and not result["citations"]
    server.status = 503
    with pytest.raises(RuntimeError, match="Answer provider failed"):
        answer(kb, USER, "Orchid")


def test_no_chat_request_for_insufficient_candidates(server):
    assert not answer(Store(hit("x", "Nothing relevant.")), USER, "Orchid")["grounded"]
    assert server.calls == []


def test_real_scoped_graph_edges_and_evidence(tmp_path, monkeypatch):
    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    for suffix in ("OCR", "ASR_MODEL", "VLM_MODEL", "VLM_URL"):
        monkeypatch.delenv("OMNIMIND_" + suffix, raising=False)
    kb = KnowledgeBase(tmp_path / "kb")
    writer = Principal(USER.tenant, frozenset({"*"}), True)
    question = "Who is the director of the Lantern award winner?"
    for filename, collection, text in (
        ("event.txt", "notes", "The winner of the Lantern award is [[Atlas]]."),
        ("person.txt", "notes", "[[Atlas]] has director Mira."),
        ("draft.txt", "drafts", "The director of the Lantern award winner is [[Ada]]."),
    ):
        path = tmp_path / filename
        path.write_text(text, encoding="utf-8")
        kb.ingest(writer, path, collection)
    monkeypatch.setenv("OMNIMIND_ANSWER_HOPS", "2")
    result = kb.answer(USER, question)
    assert result["grounded"] and "Mira" in result["answer"] and "Ada" not in result["answer"]
    assert len(result["citations"]) == 2
    for cited in result["citations"]:
        assert kb.evidence(USER, cited["id"])["text"] == cited["text"]
        assert cited["collection"] == "notes"
    assert not kb.answer(Principal("empty", frozenset({"*"})), question)["grounded"]


def test_chinese_missing_attribute_on_long_entity():
    candidate = hit("a", "红石音乐学院春季交流会定于周五召开。")
    result = answer(Store(candidate), USER, "红石音乐学院春季交流会的预算是多少？")
    assert not result["grounded"]


def test_unrelated_phrases_cannot_be_pooled():
    candidates = Store(
        hit("a", "The Jupiter club is near our school."),
        hit("b", "The river concert ends at noon."),
    )
    assert not answer(candidates, USER, "Jupiter club river concert?")["grounded"]


def test_synthesis_cannot_discard_question_date(server):
    server.content = json.dumps(
        {
            "claims": [
                {
                    "text": "Orchid revenue is $20.",
                    "evidence": [{"index": 1, "quote": "Orchid revenue is $20."}],
                }
            ]
        }
    )
    result = answer(
        Store(hit("x", "In 2022, Orchid revenue is $20.")), USER, "Orchid revenue in 2026"
    )
    assert not result["grounded"]


def test_script_conversion_keeps_source_spelling():
    source = hit("events", "展覽會的開幕日期是週六。")
    reply = answer(Store(source), USER, "展览会的开幕日期是什么？")
    assert reply["answer"] == source["text"] + " [1]"
    assert reply["citations"] == [source]


@pytest.mark.parametrize("claim", ["Orchid opens on Sunday.", "Orchid never opens on Tuesday."])
def test_semantic_substitutions_are_conservatively_rejected(server, claim):
    server.content = json.dumps(
        {
            "claims": [
                {"text": claim, "evidence": [{"index": 1, "quote": "Orchid opens on Tuesday."}]}
            ]
        }
    )
    result = answer(Store(hit("p", "Orchid opens on Tuesday.")), USER, "When does Orchid open?")
    assert not result["grounded"]


@pytest.mark.parametrize(
    ("question", "statement"),
    [
        (
            "Where was the Atlas keyboard put together?",
            "The Atlas keyboard was put together in Oslo.",
        ),
        (
            "What did the Alpine network go through?",
            "The Alpine network went through two upgrades.",
        ),
        (
            "Where did the Zephyr motor get its name from?",
            "The Zephyr motor got its name from Greek mythology.",
        ),
        ("When was the Elm ledger handed in?", "The Elm ledger was handed in on Tuesday."),
    ],
)
def test_english_action_and_nominal_forms(question, statement):
    result = answer(Store(hit("item", statement)), USER, question)
    assert result["grounded"] and statement in result["answer"]


@pytest.mark.parametrize("attribute", ["value", "owner", "cost"])
def test_code_and_entity_hits_do_not_establish_the_requested_attribute(attribute):
    item = hit("item", "Fixture KP-836 has a green label. The equipment replacement is scheduled.")
    result = answer(Store(item), USER, f"Give the replacement {attribute} for fixture KP-836.")
    assert not result["grounded"]


def test_cross_document_wrong_subject_cannot_fill_a_missing_fact():
    correct = hit("one", "The Northview music festival location is Park Street.")
    wrong = hit("two", "The Seaview music festival attendance was 900.")
    question = "What are the Northview music festival location and attendance?"
    assert not answer(Store(correct, wrong), USER, question)["grounded"]
    other = hit("three", "The Northview music festival attendance was 875.")
    result = answer(Store(correct, wrong, other), USER, question)
    assert result["grounded"]
    assert {h["id"] for h in result["citations"]} == {"one", "three"}


def test_short_paragraph_facts_can_span_nonconsecutive_sentences():
    p = hit(
        "workshop",
        "Coral venue is the red hall. Seating is free. Lunch is optional. Coral tutor is Jun.",
    )
    result = answer(Store(p), USER, "What are the venue and tutor of Coral?")
    assert result["grounded"] and "Jun" in result["answer"] and "red hall" in result["answer"]
    assert result["citations"] == [p]


def test_temporal_change_preserves_old_and_new_from_different_records():
    question = "In my later note, what did I switch my garden pump from and to?"
    old = hit("a", "Before the switch my garden pump was an Iris.", document_id="day1")
    new = hit(
        "b",
        "I swapped the garden pump! The new one is a Marlow.\nOther: irrelevant",
        document_id="day2",
    )
    kb = Store(new, old)
    result = answer(kb, USER, question)
    assert result["citations"] == [old, new]
    assert "Iris" in result["answer"] and "Marlow" in result["answer"]
    assert "irrelevant" not in result["answer"]
    assert not answer(kb, USER, question, limit=1)["grounded"]


def test_current_state_can_reopen_a_fully_matched_historical_record():
    old = hit("a", "The old studio gate is now blue.", document_id="first")
    new = hit("b", "I changed the studio gate to white.\nTomorrow is Friday.", document_id="last")
    result = answer(Store(old, new), USER, "What is the studio gate now?")
    assert result["citations"] == [old, new]
    assert "Friday" not in result["answer"]


@pytest.mark.parametrize(
    "line",
    [
        "I swapped the garden pumpjack for a Marlow.",
        "I never swapped the garden pump.",
        "I might have swapped the garden pump for a Marlow.",
        "Why was the garden pump swapped?",
    ],
)
def test_speculative_or_unrelated_update_does_not_complete_comparison(line):
    old = hit("a", "Before the switch my garden pump was an Iris.", document_id="first")
    other = hit("b", line, document_id="second")
    question = "In the later note, what did I switch my garden pump from and to?"
    assert not answer(Store(old, other), USER, question)["grounded"]


class ContextStore(Store):
    def __init__(self, *hits, extra=(), neighbors=()):
        super().__init__(*hits)
        self.extra = extra
        self.neighbors = neighbors
        self.probes = []

    def search(self, who, query, *, collection, limit, mode="hybrid"):
        if mode == "lexical":
            assert who is USER and limit == 4
            self.probes.append((query, collection))
            return self.extra
        return super().search(who, query, collection=collection, limit=limit)

    def segments(self, who, document_id, *, offset, limit):
        assert who is USER and limit == 3
        return self.neighbors


@pytest.fixture
def context(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "context")


def test_unknown_reader_fails_before_search(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "remote")
    with pytest.raises(RuntimeError, match="ANSWER_READER"):
        answer(Store(), USER, "anything")


def test_context_adjacent_value_scoped_to_the_same_revision(context):
    first = hit(
        "a", "The autumn train platform code is on the station board.", document_id="r", pos=2
    )
    wrong = [
        hit("w1", 'The train platform code is "Lili".', document_id="old", pos=3),
        hit("w2", 'The train platform code is "Luna".', document_id="r", pos=8),
        hit(
            "w3", 'The train platform code is "Mila".', document_id="r", pos=3, collection="photos"
        ),
    ]
    other = hit("b", 'The platform code reads "Rene".', document_id="r", pos=3)
    kb = ContextStore(first, neighbors=[*wrong, other])
    reply = answer(kb, USER, "What is the autumn train platform code?", collection="notes")
    assert reply["citations"] == [first, other]
    assert reply["answer"].endswith('The platform code reads "Rene". [2]')
    assert all(word not in reply["answer"] for word in ("Lili", "Luna", "Mila"))
    limited = answer(
        kb, USER, "What is the autumn train platform code?", collection="notes", limit=1
    )
    assert limited["citations"] == [first]


def test_context_resolves_subquestions_with_separate_coordinates(context):
    code = hit("a", "The station access code is H7.", document_id="a", pos=1)
    route = hit("b", "The station transfer route is northbound.", document_id="b", pos=2)
    private = hit("x", "The station transfer route is eastbound.", collection="photos")
    kb = ContextStore(code, extra=[route, private])
    query = "Which station access code? Which station transfer route?"
    reply = answer(kb, USER, query, collection="notes")
    assert len(kb.probes) == 2 and all(c == "notes" for _, c in kb.probes)
    assert reply["citations"] == [code, route]
    assert "H7" in reply["answer"] and "northbound" in reply["answer"]
    assert "eastbound" not in reply["answer"]


def test_context_does_not_use_a_follow_up_question_as_evidence(context):
    h = hit("a", "Do you happen to know the station platform code?")
    assert not answer(ContextStore(h), USER, "What is the station platform code?")["grounded"]


def test_context_cross_document_shared_witness(context):
    red = hit("a", "The red train crossed near [[Amber]] at noon.", document_id="r")
    blue = hit("b", "The blue route runs near the train depot.", document_id="b")
    link = hit("c", "The red train crossed into [[Amber]] before sunrise.", document_id="c")
    unrelated = hit("d", "The red train crossed into [[Willow]] at midnight.", document_id="d")
    query = "Where has the red train crossed and what is the blue route?"
    kb = ContextStore(red, blue, unrelated, link)
    reply = answer(kb, USER, query)
    assert reply["citations"] == [red, blue, link]
    assert "Willow" not in reply["answer"]


def test_context_duplicate_source_windows_share_one_marker(context, server):
    top = "The winter observatory schedule shows its project title."
    second = 'The project title is "Equinox".'
    paragraph = top + "\n" + "Filler sentence. " * 46 + "\n" + second
    h = hit("a", paragraph, document_id="same", pos=1)
    server.content = json.dumps(
        {
            "claims": [
                {
                    "text": second,
                    "evidence": [
                        {"index": 1, "quote": top},
                        {"index": 2, "quote": second},
                    ],
                }
            ]
        }
    )
    reply = answer(ContextStore(h), USER, "winter observatory schedule project title")
    assert reply["grounded"] and reply["citations"] == [h]
    assert reply["answer"] == second + " [1]"
    excerpts = json.loads(server.calls[0][2]["messages"][1]["content"])["excerpts"]
    assert len(excerpts) == 2
    assert all(excerpt["text"] in paragraph for excerpt in excerpts)


def test_context_multilingual_scoped_lexical_expansion(context):
    opening = hit("a", "果园开门时间为八点。", document_id="a", pos=1)
    route = hit("b", "果園公車路線是三號線。", document_id="b", pos=1)
    kb = ContextStore(opening, extra=[route])
    reply = answer(kb, USER, "果园开门时间？果园公车路线？", collection="notes")
    assert len(kb.probes) == 2
    assert {h["id"] for h in reply["citations"]} == {"a", "b"}
    assert "八点" in reply["answer"] and "三號線" in reply["answer"]


def test_context_detail_in_same_segment_shares_coordinate(context):
    top = "The northern railway office displays its station code."
    detail = 'The station code is "MIL".'
    paragraph = top + "\n" + "A quiet carriage passed by. " * 20 + "\n" + detail
    h = hit("a", paragraph, document_id="revision", pos=4)
    reply = answer(ContextStore(h), USER, "northern railway office station code")
    assert reply["citations"] == [h]
    assert reply["answer"].endswith(detail + " [1]")
    assert reply["answer"].count("[1]") == 2


def test_context_real_catalog_does_not_cross_tenant_boundary(tmp_path, context, monkeypatch):
    from omnimind.core import KnowledgeBase

    monkeypatch.setenv("OMNIMIND_ENCODER", "local")
    for suffix in ("OCR", "ASR_MODEL", "VLM_MODEL", "VLM_URL", "RERANK_MODEL"):
        monkeypatch.delenv("OMNIMIND_" + suffix, raising=False)
    kb = KnowledgeBase(tmp_path / "scoped")
    for tenant, collection, label in (
        ("demo", "notes", "North Gate"),
        ("demo", "private", "Secret Gate"),
        ("other", "notes", "Remote Gate"),
    ):
        path = tmp_path / "route.txt"
        path.write_text(
            f'The autumn train station access point is "{label}".',
            encoding="utf-8",
        )
        kb.ingest(Principal(tenant, frozenset({"*"}), True), path, collection)
    result = kb.answer(USER, "What is the autumn train station access point?")
    assert result["grounded"] and "North Gate" in result["answer"]
    assert "Secret Gate" not in str(result) and "Remote Gate" not in str(result)
    for h in result["citations"]:
        assert h["collection"] == "notes"
        assert kb.evidence(USER, h["id"])["document_id"] == h["document_id"]
