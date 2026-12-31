"""Device-aware BF16 weight residency decisions, without a GPU or a model download."""

import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from omnimind import e5

MIB = 1024**2


def device(*, free=20000, capacity=24000, fraction=1, reserved=0):
    return SimpleNamespace(
        is_available=lambda: True,
        device=nullcontext,
        is_bf16_supported=lambda **kwargs: True,
        current_device=lambda: 0,
        mem_get_info=lambda: (free * MIB, capacity * MIB),
        get_per_process_memory_fraction=lambda: fraction,
        memory_reserved=lambda: reserved * MIB,
    )


def test_one_layer_is_reserved_until_all_layers_fit():
    cuda = device()
    assert e5._resident_count(400, cuda, joint=False) == 0
    assert e5._resident_count(889, cuda, joint=False) == 0
    assert e5._resident_count(890, cuda, joint=False) == 1
    assert e5._resident_count(2048, cuda, joint=False) == 3
    assert e5._resident_count(12288, cuda, joint=False) == 26
    assert e5._resident_count(13000, cuda, joint=False) == 28


def test_cap_observes_free_memory_allocator_and_later_gemma_load():
    assert e5._resident_count(65536, device(free=2000), joint=False) == 0
    assert e5._resident_count(65536, device(free=6144), joint=False) == 3
    assert e5._resident_count(65536, device(free=6144), joint=True) == 0
    assert (
        e5._resident_count(65536, device(capacity=24576, fraction=0.5, reserved=4096), joint=True)
        == 3
    )


@pytest.mark.parametrize(
    ("budget", "stream", "fixed"),
    [("-1", "1", "0"), ("65537", "1", "0"), ("2.5", "1", "0"), ("2", "1", "2"), ("2", "0", "0")],
)
def test_reject_before_verifying_weights(monkeypatch, tmp_path, budget, stream, fixed):
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_STREAM", stream)
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", fixed)
    monkeypatch.setenv("OMNIMIND_E5_DECODER_MB", budget)
    with pytest.raises(ValueError, match="DECODER_MB"):
        e5.E5Encoder()


def test_choose_only_after_base_load_and_retry_cleanly(monkeypatch, tmp_path):
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", "0")
    monkeypatch.setenv("OMNIMIND_ENCODER", "e5+gemma")
    monkeypatch.setenv("OMNIMIND_E5_DECODER_MB", "12000")
    monkeypatch.setattr(e5, "_FILES", {})
    cuda = device(free=8192)
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    loads = []

    def load(*args):
        loads.append(args[-1])
        return object(), object(), SimpleNamespace(resident_layers=0)

    monkeypatch.setattr(e5, "_load_model", load)
    kb = e5.E5Encoder()
    saved = cuda.mem_get_info

    def fail():
        raise RuntimeError("device unavailable")

    cuda.mem_get_info = fail
    with pytest.raises(RuntimeError, match="unavailable"):
        kb._load()
    assert kb._model is None and kb._decoder is None
    cuda.mem_get_info = saved
    kb._load()
    assert kb.resident_layers == kb._decoder.resident_layers == 3
    cuda.mem_get_info = fail
    kb._load()
    assert loads == [0, 0]
