"""Synthetic fixtures exercise NQ mapping and scoring without dataset excerpts."""

from __future__ import annotations

from copy import deepcopy

import pytest

from benchmarks import grounded_qa as qa


def test_annotations_need_two_identical_spans_or_five_nulls():
    null = {"start_token": []}
    single = {"start_token": [3], "end_token": [5], "start_byte": [7], "end_byte": [10]}
    a = {
        "short_answers": [null] * 5,
        "long_answer": [{"start_token": -1}] * 5,
        "yes_no_answer": [-1] * 5,
    }
    assert qa.annotations(a) == []
    a["long_answer"][0] = {"start_token": 1}
    assert qa.annotations(a) is None
    a["short_answers"][:2] = [single, {**single, "end_byte": [12]}]
    assert qa.annotations(a) is None
    a["short_answers"][1] = single
    assert qa.annotations(a) == [(3, 5, 7, 10)]
    a["yes_no_answer"][-1] = 0
    assert qa.annotations(a) is None


def test_render_preserves_token_text_and_tracks_byte_to_unicode_conversion():
    html = "<p>🌔 Ava, Étoile</p><p>二</p>"
    raw = html.encode()
    tokens = ["<p>", "🌔", "Ava", ",", "Étoile", "</p>", "<p>", "二", "</p>"]
    starts, ends = [], []
    pos = 0
    for token in tokens:
        pos = raw.index(token.encode(), pos)
        starts.append(pos)
        pos += len(token.encode())
        ends.append(pos)
    source = {
        "html": html,
        "tokens": {
            "token": tokens,
            "is_html": [t.startswith("<") for t in tokens],
            "start_byte": starts,
            "end_byte": ends,
        },
    }
    body, gold = qa.render(
        source,
        [
            (4, 5, starts[4], ends[4]),
            (4, 5, starts[4] + 1, ends[4]),
            (4, 8, starts[4], ends[7]),
        ],
    )
    assert body == "🌔 Ava, Étoile\n二"
    assert len(gold) == 1
    assert body[gold[0]["start"] : gold[0]["end"]] == "Étoile"
    assert gold[0]["start"] != starts[4]


@pytest.fixture()
def case():
    body = "🌔 first: Iris. Later: Iris."
    word = "Iris"
    start = body.rindex(word)
    item = {"document": "digest", "answers": [{"text": word, "start": start, "end": start + 4}]}
    hit = {
        "id": "e",
        "version": 1,
        "source": "digest.txt",
        "document_id": "d",
        "text": body[2:],
        "meta": {"char_start": 2, "char_end": len(body)},
    }
    result = {
        "answer": "Iris [1]",
        "grounded": True,
        "citations": [deepcopy(hit)],
        "supports": [{"citation": 1, "start": start - 2, "end": start + 2, "quote": word}],
    }
    return item, [hit], result, {"d": ("digest", body)}, lambda uid: hit


def test_correct_answer_and_dereferenced_gold_position(case):
    result = qa.score(*case)
    assert result["grounded_em"] == result["answer_em"] == result["span_hit@1"] == 1
    assert result["contains_with_gold_citation"] == result["support_covers_gold"] == 1


def test_repeated_answer_at_wrong_coordinate_does_not_pass_exact(case):
    _, hits, result, _, _ = case
    offset = hits[0]["text"].index("Iris")
    result["supports"][0].update(start=offset, end=offset + 4)
    scores = qa.score(*case)
    assert scores["verified_support"] == scores["answer_em"] == 1
    assert scores["grounded_em"] == scores["support_covers_gold"] == 0
    assert scores["citation_covers_gold"] == 1


def test_sentences_with_answer_are_diagnostic_only(case):
    _, hits, result, _, _ = case
    text = hits[0]["text"]
    result["answer"] = text + " [1]"
    result["supports"][0].update(start=0, end=len(text), quote=text)
    scores = qa.score(*case)
    assert scores["answer_em"] == scores["grounded_em"] == 0
    assert scores["contains_with_gold_citation"] == scores["support_covers_gold"] == 1
    assert 0 < scores["token_f1"] < 1
    assert not qa._contains("irises", "Iris")


@pytest.mark.parametrize("broken", ["marker", "quote", "index", "version", "offset", "identifier"])
def test_malformed_citation_never_gets_credit(case, broken):
    result = case[2]
    if broken == "marker":
        result["answer"] = "Iris [2]"
    elif broken == "quote":
        result["supports"][0]["quote"] = "other"
    elif broken == "index":
        result["supports"][0]["citation"] = 0
    elif broken == "version":
        result["citations"][0]["version"] = 2
    elif broken == "offset":
        result["supports"][0]["start"] = -1
    else:
        result["citations"][0]["id"] = "swapped"
    scores = qa.score(*case)
    assert scores["grounded_em"] == scores["verified_support"] == 0


def test_null_needs_an_explicit_abstention_without_citations(case):
    item, _, result, _, _ = case
    item["answers"] = []
    assert qa.score(*case)["false_answer"] == 1
    result["grounded"] = False
    assert qa.score(*case)["correct_abstention"] == 0
    result.update(answer="Insufficient evidence", citations=[], supports=[])
    assert qa.score(*case)["correct_abstention"] == 1


def test_always_abstaining_has_half_score_and_no_precision():
    rows = qa.aggregate([{"answered": 0, "success": 0}], [{"answered": 0, "success": 1}])
    assert rows["primary"] == 0.5
    assert rows["primary_bootstrap"]["low"] == rows["primary_bootstrap"]["high"] == 0.5
    assert rows["grounded_precision"] is None


def test_holdout_trace_rejected_before_opening_data(tmp_path):
    with pytest.raises(ValueError, match="development"):
        qa.evaluate(tmp_path, tmp_path, "test", tmp_path / "trace.json")


def test_observer_does_not_add_ranking_hints(monkeypatch):
    calls = []

    def fake_search(self, *args, **kwargs):
        calls.append((args, kwargs))
        return [{"id": len(calls)}]

    monkeypatch.setattr(qa.KnowledgeBase, "search", fake_search)
    observer = object.__new__(qa.ObservedKB)
    first = observer.search(qa.WHO, "Where did Rowan go?", collection=qa.COLLECTION, limit=12)
    observer.search(qa.WHO, "Any other event?", collection=qa.COLLECTION, limit=12)
    assert calls[0] == (
        (qa.WHO, "Where did Rowan go?"),
        {"collection": qa.COLLECTION, "limit": 12},
    )
    assert observer.first_hits == first == [{"id": 1}]


def test_wrong_document_with_identical_text_gets_no_gold_location_credit(case):
    item, hits, result, index, resolve = case
    item["document"] = "other"
    scored = qa.score(item, hits, result, index, resolve)
    assert scored["answer_em"] == scored["answer_contains_gold"] == 1
    assert scored["grounded_em"] == scored["contains_with_gold_citation"] == 0
    assert scored["span_hit@10"] == scored["doc_hit@10"] == 0


def test_article_hit_outside_annotated_span(case):
    item, hits, result, index, resolve = case
    unrelated = deepcopy(hits[0])
    unrelated["text"] = "🌔"
    unrelated["meta"] = {"char_start": 0, "char_end": 1}
    ranked = [unrelated] * 5 + hits
    scored = qa.score(item, ranked, result, index, resolve)
    assert scored["doc_hit@1"] == 1 and scored["span_hit@5"] == 0
    assert scored["span_hit@10"] == 1 and scored["span_mrr@10"] == pytest.approx(1 / 6)


def _local_quote(monkeypatch):
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "quote")
    monkeypatch.setenv("OMNIMIND_ANSWER_MODEL", "stub-small")
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", "http://127.0.0.1:1234/v1/chat/completions")
    monkeypatch.delenv("OMNIMIND_ANSWER_API_KEY", raising=False)


@pytest.mark.parametrize("reader", ["quote", "fact"])
def test_local_quote_requires_explicit_opt_in_and_a_public_alias(monkeypatch, reader):
    _local_quote(monkeypatch)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", reader)
    assert qa._quote_config(True) == "stub-small"
    with pytest.raises(ValueError):
        qa._quote_config(False)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", "default")
    with pytest.raises(ValueError):
        qa._quote_config(True)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", reader)
    monkeypatch.setenv("OMNIMIND_ANSWER_API_KEY", "stub-small")
    with pytest.raises(ValueError, match="public model alias"):
        qa._quote_config(True)


@pytest.mark.parametrize(
    "endpoint",
    [
        "",
        "http://127.0.0.1/v1/chat/completions",
        "http://127.0.0.1:0/v1/chat/completions",
        "http://127.0.0.1:65536/v1/chat/completions",
        "http://localhost:1234/v1/chat/completions",
        "https://example.org:1234/v1/chat/completions",
        "http://127.0.0.1:1234/v1/chat/completions?other=1",
        "http://127.0.0.1:1234/v1/chat/completions#fragment",
        "http://127.0.0.1:1234/v1/chat/completions/",
    ],
)
@pytest.mark.parametrize("reader", ["quote", "fact"])
def test_quote_endpoint_is_checked_before_opening_any_question(
    tmp_path, monkeypatch, endpoint, reader
):
    _local_quote(monkeypatch)
    monkeypatch.setenv("OMNIMIND_ANSWER_READER", reader)
    monkeypatch.setenv("OMNIMIND_ANSWER_URL", endpoint)
    with pytest.raises(ValueError, match="loopback") as exc:
        qa.evaluate(tmp_path, tmp_path, "dev", allow_local_quote=True)
    assert "http" not in str(exc.value)


def test_redirect_rejected_and_not_reported(monkeypatch):
    from contextlib import contextmanager

    import httpx

    from omnimind.answer import _request

    _local_quote(monkeypatch)
    assert qa._quote_config(True) == "stub-small"
    calls = []

    @contextmanager
    def redirect(method, url, **kwargs):
        assert kwargs["follow_redirects"] is False
        assert kwargs["trust_env"] is False
        calls.append(method)
        yield httpx.Response(
            302, headers={"Location": "https://example.org/"}, request=httpx.Request(method, url)
        )

    monkeypatch.setattr(httpx, "stream", redirect)
    with pytest.raises(RuntimeError) as exc:
        _request("http://127.0.0.1:1234/v1/chat/completions", "Synthetic query", [])
    assert calls == ["POST"] and "http" not in str(exc.value)


@pytest.mark.parametrize("split", ["dev", "test"])
def test_both_panel_b_splits_forbid_private_traces_before_loading(tmp_path, split):
    with pytest.raises(ValueError, match="panel A development"):
        qa.evaluate(tmp_path, tmp_path, split, tmp_path / "trace.json", panel="B")


def test_both_wikipedia_url_forms_have_same_page_identity():
    assert qa._page("https://en.wikipedia.org/w/index.php?title=Two_Words&oldid=42") == qa._page(
        "https://en.wikipedia.org/wiki/Two%20Words"
    )


def test_panel_b_rejects_duplicate_with_excluded_panel(monkeypatch, tmp_path):
    excluded = {("page", "synthetic")}
    data_a = {"digest-a": "one"}
    data_b = {"digest-b": "two"}
    qa_rows = {"dev": [], "test": []}
    monkeypatch.setattr(qa, "PIN", qa._manifest(data_a, qa_rows))

    def fake_select(source, expected, blocked):
        if expected == qa.SHA256:
            assert blocked == set()
            return data_a, qa_rows, excluded
        assert expected == qa.SHA256_B and blocked == excluded
        return data_b, qa_rows, excluded

    monkeypatch.setattr(qa, "_select", fake_select)
    with pytest.raises(ValueError, match="Cross-panel"):
        qa.select(tmp_path / qa.SHARD_B, panel="B")


def test_panel_b_preparation_never_writes_question_file(monkeypatch, tmp_path):
    text = "Invented corpus document."
    docs = {qa._sha(text): text}
    panels = {"dev": [{"question": "Private dummy"}], "test": []}
    monkeypatch.setattr(qa, "select", lambda *args, **kwargs: (docs, panels))
    monkeypatch.setattr(qa, "PIN_B", qa._manifest(docs, panels))
    qa.prepare(tmp_path / qa.SHARD_B, tmp_path, panel="B")
    assert {p.name for p in tmp_path.iterdir()} == {"corpus", "manifest.json"}
    assert "Private dummy" not in (tmp_path / "manifest.json").read_text()


@pytest.mark.parametrize("split", ["dev", "test"])
def test_panel_c_disallows_private_trace_before_loading(tmp_path, split):
    with pytest.raises(ValueError, match="panel A development"):
        qa.evaluate(tmp_path, tmp_path, split, tmp_path / "trace.json", panel="C")


@pytest.mark.parametrize(
    "overlap", ["page-a", "page-b", "file-a", "file-b", "id-a", "id-b", "none"]
)
def test_panel_c_excludes_both_controls(tmp_path, monkeypatch, overlap):
    source_a = tmp_path / "a"
    source_b = tmp_path / "b"
    source_c = tmp_path / "c"

    def rows(label):
        return {"dev": [{"key": label}], "test": []}

    def docs(label):
        return {qa._sha(label): label}

    def pages(label):
        return {("page", label)}

    monkeypatch.setattr(qa, "PIN", qa._manifest(docs("a"), rows("a")))
    monkeypatch.setattr(qa, "PIN_B", qa._manifest(docs("b"), rows("b")))

    def mock(source, digest, excluded):
        if source == source_a:
            assert not excluded and digest == qa.SHA256
            return docs("a"), rows("a"), pages("a")
        if source == source_b:
            assert excluded == pages("a") and digest == qa.SHA256_B
            return docs("b"), rows("b"), pages("b")
        assert source == source_c and digest == qa.SHA256_C
        assert excluded == pages("a") | pages("b")
        return (
            docs(overlap[-1] if overlap.startswith("file") else "c"),
            rows(overlap[-1] if overlap.startswith("id") else "c"),
            pages(overlap[-1] if overlap.startswith("page") else "c"),
        )

    monkeypatch.setattr(qa, "_select", mock)
    if overlap == "none":
        assert qa.select(source_c, panel="C", source_a=source_a, source_b=source_b) == (
            docs("c"),
            rows("c"),
        )
    else:
        with pytest.raises(ValueError, match="Cross-panel overlap"):
            qa.select(source_c, panel="C", source_a=source_a, source_b=source_b)


def test_panel_c_checks_preceding_exclusion_pin(monkeypatch, tmp_path):
    data = {"d": "source"}
    rows = {"dev": [], "test": []}

    def mock(source, digest, excluded):
        if digest == qa.SHA256:
            return data, rows, {("page", "original")}
        assert digest == qa.SHA256_B
        return {"d2": "changed"}, rows, {("page", "new")}

    monkeypatch.setattr(qa, "_select", mock)
    monkeypatch.setattr(qa, "PIN", qa._manifest(data, rows))
    with pytest.raises(ValueError, match="Panel B exclusion set changed"):
        qa.select(tmp_path / qa.SHARD_C, panel="C")


def test_panel_c_stores_only_corpus_and_manifest(monkeypatch, tmp_path):
    text = "An invented selection"
    docs = {qa._sha(text): text}
    rows = {"dev": [{"question": "SYNTHETIC_DEV"}], "test": [{"question": "SYNTHETIC_TEST"}]}
    monkeypatch.setattr(qa, "_select", lambda *a, **kw: pytest.fail("Selection patched"))
    monkeypatch.setattr(qa, "select", lambda *a, **kw: (docs, rows))
    monkeypatch.setattr(qa, "PIN_C", qa._manifest(docs, rows))
    qa.prepare(tmp_path / qa.SHARD_C, tmp_path, "test", panel="C")
    assert {p.name for p in tmp_path.iterdir()} == {"corpus", "manifest.json"}
    assert "SYNTHETIC" not in (tmp_path / "manifest.json").read_text(encoding="utf8")
