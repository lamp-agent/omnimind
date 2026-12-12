from io import BytesIO

import numpy as np
from PIL import Image

from omnimind._embeddings.fusion import SignalFusion
from omnimind.core import KnowledgeBase
from omnimind.embeddings import Encoder
from omnimind.retrieval import _sample_windows
from omnimind.types import Principal, Segment


class SilentModel:
    name = "constant"

    def encode(self, segments):
        return np.tile([[0.65, 0.35]], (len(segments), 1)).astype("f")


def sound(freq):
    t = np.arange(16000, dtype=np.float32) / 16000
    return 0.45 * np.sin(2 * np.pi * freq * t)


def image():
    buf = BytesIO()
    Image.new("RGB", (128, 128), "#1279ca").save(buf, "PNG")
    return buf.getvalue()


def test_signal_changes_audio_comparison_and_preserves_text():
    f = SignalFusion(SilentModel())
    rows = f.encode([Segment(audio=sound(185)), Segment(audio=sound(764)), Segment(text="sample")])
    probes = f.encode([Segment(audio=sound(764)), Segment(text="blue")])
    # Orthogonal native semantics simulate a failed text-only match.
    probes[:, 0:2] = np.array([-0.35, 0.65])
    scores = f.similarities(rows, probes)
    assert scores[1, 0] > 0.8
    assert scores[0, 0] < scores[1, 0] - 0.3
    assert np.allclose(scores[:, 1], 0, atol=1e-6)
    assert np.allclose(scores[2, :], 0, atol=1e-6)


def test_close_pitch_can_rescue_a_low_semantic_video_score():
    fusion = SignalFusion(SilentModel())
    rows = fusion.encode(
        [
            Segment(modality="video", image=image(), audio=sound(640)),
            Segment(modality="audio", audio=sound(200)),
        ]
    )
    probe = fusion.encode([Segment(audio=sound(640))])
    rows[:, :2] = [[0.75, 0.6614378], [0.92, 0.3919184]]
    probe[:, :2] = [[1.0, 0.0]]
    scores = fusion.similarities(rows, probe).ravel()
    assert scores[0] > scores[1] and np.isclose(scores[1], 0.92)
    noisy = fusion.encode([Segment(audio=np.random.default_rng(4).normal(size=16000))])
    from omnimind._embeddings.local import LocalEncoder

    assert not LocalEncoder.tonal_agreement(noisy[:, 2:], noisy[:, 2:]).any()


def test_vector_query_by_example_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("OMNIMIND_ENCODER", "gemma+signal")
    monkeypatch.setattr("omnimind.gemma.GemmaEncoder", SilentModel)
    model = Encoder()
    assert "constant" in model.name
    vectors = model.encode([Segment(image=image()), Segment(text="anything")])
    assert np.allclose(np.linalg.norm(vectors, axis=1), 1)
    who = Principal("example", frozenset({"show"}), True)
    picture = tmp_path / "picture.png"
    picture.write_bytes(image())
    root = tmp_path / "library"
    kb = KnowledgeBase(root)
    kb.ingest(who, picture, "show", source="one")
    kb.ingest(who, picture, "show", source="two")
    probe = kb.search(who, media=picture, mode="dense")[0]
    reopened = KnowledgeBase(root)
    matches = reopened.search(who, evidence_id=probe["id"], mode="dense")
    assert len(matches) == 1
    assert matches[0]["source"] != probe["source"]


def test_neural_fusion_preserves_literal_queries(tmp_path, monkeypatch):
    class Meaning:
        name = "test-semantic"

        @staticmethod
        def encode(items):
            return np.array(
                [
                    [0.45, np.sqrt(1 - 0.45**2)] if item.text.startswith("Keyword") else [1, 0]
                    for item in items
                ],
                dtype=np.float32,
            )

    monkeypatch.delenv("OMNIMIND_RERANK_MODEL", raising=False)
    kb = KnowledgeBase(tmp_path / "library", encoder=Meaning())
    who = Principal("example", frozenset({"show"}), True)
    for name, text in (
        ("a", "Keyword index Find a venue XYZ-27"),
        ("b", "The exhibition takes place in the atrium"),
    ):
        path = tmp_path / f"{name}.txt"
        path.write_text(text, encoding="utf-8")
        kb.ingest(who, path, "show")
    assert kb.search(who, "Find a venue")[0]["source"] == "b.txt"
    for query in ('"Find a venue"', "XYZ-27"):
        assert kb.search(who, query)[0]["source"] == "a.txt"
    assert kb.search(who, "Find a venue", mode="lexical")[0]["source"] == "a.txt"


def test_temporal_sampling_covers_a_long_stream():
    assert _sample_windows(iter(range(32))) == list(range(32))
    points = _sample_windows(iter(range(20000)))
    assert len(points) == 32 and points[0] == 0 and points[-1] == 19999
    gaps = np.diff(points)
    assert min(gaps) > 0 and max(gaps) < 1300
    assert points == _sample_windows(iter(range(20000)))


def test_late_window_can_retrieve_the_target(tmp_path, monkeypatch):
    who = Principal("example", frozenset({"show"}), True)
    kb = KnowledgeBase(tmp_path / "library")
    target = tmp_path / "target.txt"
    target.write_text("mangrove", encoding="utf8")
    kb.ingest(who, target, "show")

    def extended_file(_):
        for _ in range(100):
            yield Segment(text="traffic")
        yield Segment(text="mangrove")

    monkeypatch.setattr("omnimind.media.extract", extended_file)
    matches = kb.search(who, media=tmp_path / "long.txt", mode="dense")
    assert matches[0]["source"] == "target.txt"
    assert matches[0]["scores"]["dense"] > 0.99
