"""Integration and math checks for the optional dual profile."""

from contextlib import closing
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from omnimind import e5, gemma
from omnimind._embeddings.dual import DIMENSION, DualEncoder, dual_name, is_dual
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder, is_e5
from omnimind.types import Principal, Segment

GEMMA = "gemma2:768:v1:bfloat16:" + "b" * 24


def _backend(name, vec):
    return SimpleNamespace(name=name, encode=lambda items: vec)


def _unit(rows, width, seed):
    x = np.random.default_rng(seed).normal(size=(rows, width)).astype(np.float32)
    return x / np.linalg.norm(x, axis=1, keepdims=True)


def test_contract_and_numeric_equivalence():
    first = _unit(37, 3584, 2)
    second = _unit(37, 768, 3)
    backend = DualEncoder(_backend(e5.NAME, first), _backend(GEMMA, second))
    assert is_dual(backend.name)
    assert is_e5(backend.name)
    assert not is_e5(backend.name + "-modified")
    assert not is_dual(e5.NAME)
    assert not is_dual(GEMMA)
    assert backend.name != dual_name(GEMMA[:-1] + "c")
    assert backend.encode([]).shape == (0, DIMENSION)
    combined = backend.encode([Segment(text=str(i)) for i in range(37)])
    assert combined.shape == (37, 4352)
    assert combined.dtype == np.float32
    np.testing.assert_allclose(np.linalg.norm(combined, axis=1), 1, atol=1e-6)
    actual = backend.similarities(combined[:34], combined[34:])
    expected = (first[:34] @ first[34:].T + second[:34] @ second[34:].T) / 2
    np.testing.assert_allclose(actual, expected, atol=1e-6)
    assert np.any(actual < 0)
    with pytest.raises(ValueError, match="dimensions"):
        backend.similarities(first, second)


def test_checks_both_profile_and_values():
    with pytest.raises(ValueError, match="identity"):
        DualEncoder(_backend("other", None), _backend(GEMMA, None))
    with pytest.raises(ValueError, match="bfloat16"):
        dual_name(GEMMA.replace("bfloat16", "auto"))
    first = _unit(1, 3584, 12)
    second = _unit(1, 768, 13)
    for bad in (second.astype(np.float64), second[:, :34], second * 0, second * 2, second * np.nan):
        backend = DualEncoder(_backend(e5.NAME, first), _backend(GEMMA, bad))
        with pytest.raises(RuntimeError, match="e5\\+gemma"):
            backend.encode([Segment(text="test")])
    backend = DualEncoder(_backend(e5.NAME, first * 2), _backend(GEMMA, second))
    with pytest.raises(RuntimeError, match="unit vectors"):
        backend.encode([Segment(text="test")])


def test_fusion_is_applied_before_ranking(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_ENCODER", "e5+gemma")
    monkeypatch.setenv("OMNIMIND_IMAGE_INPUT", "rgb")
    monkeypatch.setenv("OMNIMIND_AUDIO_MODE", "off")
    monkeypatch.setenv("OMNIMIND_CACHE_MB", "2")
    monkeypatch.setenv("OMNIMIND_ANN", "exact")
    monkeypatch.setenv("OMNIMIND_OCR", "0")
    monkeypatch.delenv("OMNIMIND_GEMMA_DTYPE", raising=False)
    with pytest.raises(ValueError, match="bfloat16"):
        Encoder()
    monkeypatch.setenv("OMNIMIND_GEMMA_DTYPE", "bfloat16")
    calls = []

    def fake(name, dim, values):
        def encode(items):
            out = np.zeros((len(items), dim), dtype=np.float32)
            for i, s in enumerate(items):
                if s.image:
                    key = gemma._rgb(s.image).getpixel((0, 0))[0]
                    assert s.image.startswith(b"P6")
                    score = values[key]
                else:
                    key = s.text
                    assert s.meta["is_query"]
                    score = 1.0
                calls.append((name, key))
                out[i, :2] = score, np.sqrt(1 - score * score)
            return out

        return SimpleNamespace(name=name, encode=encode)

    monkeypatch.setattr(e5, "E5Encoder", lambda: fake(e5.NAME, 3584, [0.9, 0.5, -0.9, -1]))
    monkeypatch.setattr(gemma, "GemmaEncoder", lambda: fake(GEMMA, 768, [-0.9, 0.5, 0.9, -1]))
    editor = Principal("test", frozenset({"photos"}), True)
    root = tmp_path / "dual"
    with closing(KnowledgeBase(root)) as kb:
        for i in range(4):
            path = tmp_path / f"image{i}.png"
            Image.new("RGB", (84, 84), (i, 50, 100)).save(path)
            kb.ingest(editor, path, "photos")
        hits = kb.search(editor, "query", mode="dense", limit=4)
        assert [h["score"] for h in hits] == pytest.approx([0.5, 0, 0, -1])
        assert hits[0]["source"] == "image1.png"
        assert kb.photo_status(editor) == {"mode": "rgb", "rgb": 4, "jpeg": 0}
        assert len(calls) == 10
        assert [x[1] for x in calls[::2]] == [0, 1, 2, 3, "query"]
        assert kb.search(editor, "query", mode="hybrid")[0]["source"] == "image1.png"
    monkeypatch.setenv("OMNIMIND_ENCODER", "e5")
    with pytest.raises(ValueError, match="Encoder mismatch"):
        KnowledgeBase(root)
