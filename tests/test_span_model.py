import hashlib
import os
import sys
import threading
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind import span_model
from omnimind.span_model import SpanModel, SpanResult, _best_span, verify_span_model


def _encoding(offsets, *, segments=None, specials=()):
    n = len(offsets)
    return SimpleNamespace(
        offsets=offsets,
        sequence_ids=[None] + [1] * (n - 1) if segments is None else segments,
        special_tokens_mask=[int(i in specials or i == 0) for i in range(n)],
        ids=list(range(n)),
        attention_mask=[1] * n,
        overflowing=[],
    )


def _score(text, encoded, starts, ends):
    return _best_span(text, encoded, np.array([starts], float), np.array([ends], float))


def test_offsets_use_original_unicode_context_and_trim_only_edges():
    text = "📖\n  图  书馆 \r\n"
    tokens = _encoding(
        [(0, 0), (0, 1), (0, 0), (2, 5), (5, 5), (7, 10), (0, 0)],
        segments=[None, 0, None, 1, 1, 1, None],
        specials=(2, 6),
    )
    result = _score(text, tokens, [8, 50, 40, 6, 80, 1, 5], [7, 50, 40, 1, 80, 8, 5])
    assert result == SpanResult("图  书馆", 4, 9, 14.0, 15.0)
    assert result.margin == -1.0
    assert text[result.start : result.end] == result.text


def test_invalid_positions_and_special_tokens_are_never_boundaries():
    text = "abc"
    tokens = _encoding([(0, 0), (-1, 1), (0, 1), (1, 2), (2, 3), (2, 4)], specials=(3,))
    result = _score(text, tokens, [0, 99, 8, 100, 2, 99], [0, 99, 1, 100, 9, 99])
    assert result == SpanResult("c", 2, 3, 11, 0)
    empty = _encoding([(0, 0), (0, 2), (2, 2)])
    assert _score("  ", empty, [1, 3, 4], [1, 3, 4]) is None


def test_span_search_enforces_wordpiece_limit_and_start_before_end():
    text = "x" * 33
    encoding = _encoding([(0, 0)] + [(i, i + 1) for i in range(33)])
    starts = np.zeros(34)
    ends = np.zeros(34)
    starts[1], starts[33] = 10, 1
    ends[32], ends[33] = 7, 12
    result = _score(text, encoding, starts, ends)
    assert result == SpanResult(text[:32], 0, 32, 17, 0)


@pytest.mark.parametrize("logits", [[1], [1, np.nan], [1, np.inf]])
def test_reject_invalid_logits(logits):
    with pytest.raises(RuntimeError, match="finite"):
        _score("a", _encoding([(0, 0), (0, 1)]), logits, [1, 1])


def test_snapshot_verification_checks_file_pair(tmp_path, monkeypatch):
    def digest(value):
        return hashlib.sha256(value).hexdigest()

    monkeypatch.setattr(
        span_model,
        "_SNAPSHOTS",
        {"test": (digest(b"t"), digest(b"m")), "other": (digest(b"x"), digest(b"y"))},
    )
    monkeypatch.delenv("OMNIMIND_SPAN_PATH", raising=False)
    with pytest.raises(ValueError, match="OMNIMIND_SPAN_PATH"):
        verify_span_model()
    monkeypatch.setenv("OMNIMIND_SPAN_PATH", str(tmp_path))
    with pytest.raises(ValueError, match="tokenizer.json"):
        SpanModel()
    (tmp_path / "tokenizer.json").write_bytes(b"t")
    graph = tmp_path / "onnx" / "model_int8.onnx"
    graph.parent.mkdir()
    graph.write_bytes(b"y")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        SpanModel(tmp_path)
    graph.write_bytes(b"m")
    assert verify_span_model() == "test"
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(RuntimeError, match="onnxruntime"):
        SpanModel()


@pytest.fixture
def reader():
    class Tokenizer:
        def no_truncation(self):
            pass

        def enable_truncation(self, **kwargs):
            assert kwargs == {"max_length": 384, "stride": 96, "strategy": "only_second"}

        def encode(self, question, context=None, *, add_special_tokens=True):
            if context is None:
                assert not add_special_tokens
                return SimpleNamespace(ids=[1] * len(question))
            first = _encoding([(0, 0), (0, 1)])
            if len(context) > 1:
                second = _encoding([(0, 0), (len(context) - 1, len(context))])
                second.ids[1] = 2
                first.overflowing = [second]
            return first

    class Session:
        def run(self, outputs, inputs):
            assert outputs == ["start_logits", "end_logits"]
            assert inputs["input_ids"].dtype == inputs["attention_mask"].dtype == np.int64
            # Window 1 has larger raw logits. Window 2 has a better answer margin.
            values = [9.0, 10.0] if inputs["input_ids"][0, 1] == 1 else [0.0, 3.0]
            return [np.array([values])] * 2

    model = object.__new__(SpanModel)
    model._lock = threading.Lock()
    model._tokenizer = Tokenizer()
    model._session = Session()
    return model


def test_window_margin_and_context_order(reader):
    assert reader.predict("Q", []) == []
    assert reader.predict("Q", ["abc", "  ", "", "b"]) == [
        SpanResult("c", 2, 3, 6, 0),
        None,
        None,
        SpanResult("b", 0, 1, 20, 18),
    ]


@pytest.mark.parametrize(
    ("question", "contexts"),
    [
        ("   ", []),
        ("q" * 1025, []),
        ("q" * 129, ["ok"]),
        ("q", ["x" * 8193]),
        ("q", ["x"] * 25),
        ("q", [None]),
        ("q", "single"),
    ],
)
def test_input_limits_are_explicit(reader, question, contexts):
    with pytest.raises(ValueError):
        reader.predict(question, contexts)


def test_window_budget_checked_before_inference(reader, monkeypatch):
    monkeypatch.setattr(span_model, "_MAX_WINDOWS", 1)
    monkeypatch.setattr(reader._session, "run", lambda *_: pytest.fail("unexpected inference"))
    with pytest.raises(ValueError, match="windows"):
        reader.predict("Q", ["a", "b"])


def test_backend_errors_do_not_leak_user_data(reader, monkeypatch):
    def fail(*_):
        raise ValueError("private passage")

    monkeypatch.setattr(reader._session, "run", fail)
    with pytest.raises(RuntimeError, match="^Local QA inference failed$"):
        reader.predict("Q", ["a"])


@pytest.mark.skipif(
    os.getenv("OMNIMIND_TEST_SPAN") != "1", reason="requires a local pinned QA snapshot"
)
def test_real_reader(monkeypatch):
    from omnimind import span_reader

    model = SpanModel()
    question = "Where did Shannon go after the meeting?"
    text = "After the meeting, Shannon went to the library."
    distractor = "Morgan went to the concert before lunch."
    true, unrelated = model.predict(question, [text, distractor])
    # The INT8 raw margin can cross zero between ONNX Runtime versions.
    # Check the actual product boundary and both decisions with that reader.
    assert true.margin >= span_reader._DEFAULT_MARGIN > unrelated.margin
    monkeypatch.delenv("OMNIMIND_SPAN_MIN_MARGIN", raising=False)
    monkeypatch.setattr(span_reader, "_model", lambda: model)

    def read(passage):
        hit = {"id": "example", "text": passage}
        kb = SimpleNamespace(search=lambda *args, **kwargs: [hit])
        return span_reader.read(kb, None, question, None, "1")

    assert read(text)["supports"] == [
        {"citation": 1, "start": true.start, "end": true.end, "quote": true.text}
    ]
    declined = read(distractor)
    assert not declined["grounded"] and not declined["citations"] and not declined["supports"]
    assert "library" in true.text == text[true.start : true.end]
    background = "This is a background note. " * 160
    tail = model.predict(question, [background + text])[0]
    assert tail.start >= len(background)
    assert "library" in tail.text == (background + text)[tail.start : tail.end]
    if model.name == "xlmr-squad2-int8":
        chinese = "今天下午，小王去了图书馆借书。"
        result = model.predict("小王去了哪里？", [chinese])[0]
        assert result.text == chinese[result.start : result.end] == "图书馆"
        assert result.margin > 0 > model.predict("小王几岁了？", [chinese])[0].margin
