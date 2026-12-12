import hashlib
import os
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind import translation


@pytest.fixture
def local_snapshot(monkeypatch, tmp_path):
    files = {}
    for name in translation._SHA256:
        content = (
            b'{"in": 4, "one": 7, "two": 8, "three": 9}' if name == "vocab.json" else name.encode()
        )
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        files[name] = hashlib.sha256(content).hexdigest()
    monkeypatch.setattr(translation, "_SHA256", files)
    monkeypatch.setenv("OMNIMIND_TRANSLATION_PATH", str(tmp_path))
    return tmp_path


def test_model_path_required(monkeypatch):
    monkeypatch.delenv("OMNIMIND_TRANSLATION_PATH", raising=False)
    with pytest.raises(ValueError, match="OMNIMIND_TRANSLATION_PATH"):
        translation.LocalTranslator()


def test_model_integrity_before_loading(local_snapshot):
    (local_snapshot / "target.spm").unlink()
    with pytest.raises(ValueError, match="target.spm"):
        translation.LocalTranslator()
    (local_snapshot / "target.spm").write_bytes(b"different")
    with pytest.raises(ValueError, match="SHA-256 mismatch"):
        translation.LocalTranslator()


def test_optional_dependencies(local_snapshot, monkeypatch):
    monkeypatch.setitem(sys.modules, "onnxruntime", None)
    with pytest.raises(RuntimeError, match=r"lamp-omnimind\[translation\]"):
        translation.LocalTranslator()


@pytest.fixture
def translator(local_snapshot, monkeypatch):
    class Options:
        def add_session_config_entry(self, name, value):
            assert (name, value) == ("session.intra_op.allow_spinning", "0")

    class Tokenizer:
        def __init__(self, model_proto, num_threads):
            assert num_threads == 1
            self.model = model_proto

        def encode(self, text, out_type):
            assert self.model == b"source.spm" and out_type is str
            return ["in" if char == "甲" else "unknown" for char in text]

        def decode(self, pieces):
            assert self.model == b"target.spm"
            return " ".join(pieces)

    class Session:
        def __init__(self, path, sess_options, providers):
            self.encoder = path.endswith("encoder_model.onnx")
            assert providers == ["CPUExecutionProvider"]
            assert sess_options.intra_op_num_threads == 2
            assert sess_options.inter_op_num_threads == 1
            assert sess_options.execution_mode == "sequential"

        def get_inputs(self):
            return [SimpleNamespace(name="past_key_values.0.decoder.key")]

        def run(self, outputs, batch):
            tokens = batch["input_ids"]
            assert tokens.dtype == np.int64
            if self.encoder:
                np.testing.assert_array_equal(tokens, [[4, 1, 0]])
                np.testing.assert_array_equal(batch["attention_mask"], [[1, 1, 1]])
                return [np.zeros((1, 3, 512), dtype=np.float32)]
            count = len(tokens)
            assert outputs == ["logits"]
            assert not batch["use_cache_branch"][0]
            assert batch["past_key_values.0.decoder.key"].shape == (count, 8, 0, 64)
            assert batch["encoder_hidden_states"].shape == (count, 3, 512)
            assert batch["encoder_attention_mask"].shape == (count, 3)
            assert (tokens[:, 0] == 65000).all()
            logits = np.full((count, 1, 65001), -100, dtype=np.float32)
            logits[:, 0, 65000] = 25  # Never emit padding.
            if tokens.shape[1] == 1:
                logits[:, 0, 7:10] = [5, 4.9, 0]
            else:
                logits[:, 0, 0] = 5
                if tokens.shape[1] == 2:
                    # The second prefix has a better complete sequence.
                    logits[tokens[:, 1] == 7, 0, 10:15] = 5
            return [logits]

    ort = SimpleNamespace(
        SessionOptions=Options,
        ExecutionMode=SimpleNamespace(ORT_SEQUENTIAL="sequential"),
        GraphOptimizationLevel=SimpleNamespace(ORT_ENABLE_BASIC="basic"),
        InferenceSession=Session,
    )
    monkeypatch.setitem(sys.modules, "onnxruntime", ort)
    monkeypatch.setitem(
        sys.modules, "sentencepiece", SimpleNamespace(SentencePieceProcessor=Tokenizer)
    )
    return translation.LocalTranslator()


def test_beam_search_and_independent_calls(translator):
    assert translator.english("  甲乙 ") == "two"
    assert translator.english("甲丙") == "two"


def test_input_bounds_without_truncation(translator):
    assert translator.english("   ") == ""
    with pytest.raises(ValueError, match="text query"):
        translator.english(None)
    with pytest.raises(ValueError, match="characters"):
        translator.english("甲" * 513)
    with pytest.raises(ValueError, match="tokens"):
        translator.english("甲" * 129)


def test_no_silent_fallback_or_raw_backend_error(translator, monkeypatch):
    def fail(_):
        raise RuntimeError("example backend data")

    monkeypatch.setattr(translator, "_decode", fail)
    with pytest.raises(RuntimeError, match="^Local OPUS-MT translation failed$"):
        translator.english("甲乙")


@pytest.mark.skipif(
    os.getenv("OMNIMIND_TEST_TRANSLATION") != "1", reason="requires verified local OPUS-MT files"
)
def test_integration_cpu_translation():
    translator = translation.LocalTranslator()
    assert "tomorrow" in translator.english("明天下午三点见").lower()
