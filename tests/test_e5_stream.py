"""Optional CPU-only E5 streaming checks with synthetic BF16 shards."""

import sys
from collections import Counter
from contextlib import contextmanager, nullcontext
from types import SimpleNamespace

import numpy as np
import pytest

from omnimind import e5
from omnimind._embeddings.e5_stream import StreamedDecoder


@pytest.fixture(scope="module")
def runtime():
    torch = pytest.importorskip("torch", minversion="2.9")
    pytest.importorskip("safetensors", minversion="0.8")
    transformers = pytest.importorskip("transformers")
    if transformers.__version__ != "5.27.1" or not torch.__version__.startswith("2."):
        pytest.skip("requires the E5 extra's PyTorch and Transformers versions")
    model = pytest.importorskip("transformers.models.qwen2_5_omni.modeling_qwen2_5_omni")
    return torch, model.Qwen2_5OmniThinkerTextModel


@pytest.fixture
def tiny(runtime):
    torch, text_model = runtime
    with torch.random.fork_rng(devices=[]), torch.device("cpu"):
        torch.default_generator.manual_seed(42)
        config = text_model.config_class(
            vocab_size=257,
            hidden_size=64,
            intermediate_size=128,
            num_hidden_layers=3,
            num_attention_heads=4,
            num_key_value_heads=2,
            pad_token_id=0,
            max_position_embeddings=512,
            layer_types=["full_attention"] * 3,
            attn_implementation="sdpa",
            use_cache=False,
            rope_parameters={
                "rope_type": "default",
                "rope_theta": 1_000_000.0,
                "mrope_section": [2, 3, 3],
            },
        )
        text = text_model(config).eval().to(dtype=torch.bfloat16)
        with torch.inference_mode():
            yield torch, text


def _stream(torch, text, tmp_path, omit=None, resident_layers=0):
    from safetensors.torch import save_file

    # Split each layer across two files and force all parameters to be reloaded.
    weights = {f"model.layers.{k}": v for k, v in text.layers.state_dict().items()}
    if omit:
        del weights[omit]
    paths = [tmp_path / f"{i}.safetensors" for i in range(2)]
    for i, path in enumerate(paths):
        save_file({k: weights[k] for k in list(weights)[i::2]}, path)
    text.layers.to_empty(device="meta")
    return StreamedDecoder(text, paths, torch, resident_layers=resident_layers)


def _batch(torch, text, left, length, *, multi_axis=False):
    mask = (torch.arange(length)[None, :] >= torch.tensor(left)[:, None]).long()
    ids = torch.randint(1, 257, mask.shape).masked_fill(mask == 0, 0)
    p = (mask.cumsum(-1) - 1).masked_fill(mask == 0, 1)
    args = dict(attention_mask=mask, use_cache=False, return_dict=True)
    if not multi_axis:
        return dict(args, input_ids=ids, position_ids=p)
    # Repeated and discontinuous time/height/width positions, as in video inputs.
    axes = torch.stack([(p // 4) * 25, (p % 4 // 2) * 11, (p % 2) * 17], dim=-1)
    return dict(args, inputs_embeds=text.embed_tokens(ids), position_ids=axes.permute(2, 0, 1))


@pytest.mark.parametrize("count", [0, 1, 2, 3])
def test_matches_native_bf16_across_batches_and_reloads(tiny, tmp_path, monkeypatch, count):
    import safetensors

    torch, text = tiny
    groups = []
    for length in (13, 17):
        batches = [
            _batch(torch, text, [3], length),
            _batch(torch, text, [0, 2, 5, 8], length + 10, multi_axis=True),
        ]
        groups.append([(batch, text(**batch).last_hidden_state) for batch in batches])
    decoder = _stream(torch, text, tmp_path, resident_layers=count)
    original = safetensors.safe_open
    opened = []
    reads = Counter()

    @contextmanager
    def measured(path, **kwargs):
        opened.append(path)
        with original(path, **kwargs) as shard:

            def read(key):
                reads[key] += 1
                return shard.get_tensor(key)

            yield SimpleNamespace(keys=shard.keys, get_tensor=read)

    monkeypatch.setattr(safetensors, "safe_open", measured)
    pending = []
    decoder.finish(pending, None, "cpu")
    assert not opened
    for step, batches in enumerate(groups):
        # First pool the last attended token, then check every position including pads.
        expected = []
        offset = 0
        for batch, reference in batches:
            hidden = text(**batch).last_hidden_state
            args = decoder.take()
            size, length, _ = reference.shape
            rows = torch.arange(size)
            last = torch.full_like(rows, length - 1)
            if step:
                rows = rows.repeat_interleave(length)
                last = torch.arange(length).repeat(size)
            indices = list(reversed(range(offset, offset + len(rows))))
            pending.append([hidden, args, rows, last, indices])
            expected.append(reference[rows, last].float().numpy()[::-1])
            offset += len(rows)
        result = np.full((offset, 64), np.nan, dtype=np.float32)
        decoder.finish(pending, result, "cpu")
        assert pending == []
        for i, layer in enumerate(decoder.layers):
            assert all(p.is_meta == (i >= count) for p in layer.parameters())
            for name in layer.state_dict():
                # Count tensor reads from the real synthetic shards, including split layers.
                assert reads[f"model.layers.{i}.{name}"] == 1 + step * (i >= count)
        assert len(opened) == 2 * (1 + step * (count < len(decoder.layers)))
        assert np.isfinite(result).all()
        np.testing.assert_array_equal(result, np.concatenate(expected))


@pytest.mark.parametrize("count", [0, 1, 3])
def test_missing_second_layer_weight_fails_closed(tiny, tmp_path, count):
    torch, text = tiny
    key = "model.layers.1.self_attn.q_proj.weight"
    decoder = _stream(torch, text, tmp_path, omit=key, resident_layers=count)
    hidden = text(**_batch(torch, text, [2], 9)).last_hidden_state
    pending = [[hidden, decoder.take(), torch.tensor([0]), torch.tensor([8]), [0]]]
    result = np.full((1, 64), np.nan, dtype=np.float32)
    with pytest.raises(KeyError) as error:
        decoder.finish(pending, result, "cpu")
    assert error.value.args == (key,)
    assert pending == []
    assert np.isnan(result).all()
    assert all(p.is_meta for p in decoder.layers.parameters())


@pytest.mark.parametrize("sliding_layers", [1, 3], ids=["mixed", "sliding-only"])
def test_requires_full_attention(tiny, sliding_layers):
    torch, text = tiny
    text.config.layer_types[-sliding_layers:] = ["sliding_attention"] * sliding_layers
    with pytest.raises(RuntimeError, match="uniform full attention"):
        StreamedDecoder(text, [], torch)


@pytest.mark.parametrize("use_cache,cache", [(True, None), (False, object())])
def test_rejects_kv_cache(tiny, use_cache, cache):
    torch, text = tiny
    decoder = StreamedDecoder(text, [], torch)
    decoder.capture(torch.zeros(1, 1, 64), use_cache=use_cache, cache=cache)
    with pytest.raises(RuntimeError, match="KV caching"):
        decoder.take()


@pytest.mark.parametrize("failed_layer", [0, 2])
def test_failure_drops_warm_layers_and_reloads_cleanly(tiny, tmp_path, monkeypatch, failed_layer):
    torch, text = tiny
    batch = _batch(torch, text, [1], 7)
    native = text(**batch).last_hidden_state[:, -1].float().numpy()
    decoder = _stream(torch, text, tmp_path, resident_layers=2)
    pending = []

    def run():
        hidden = text(**batch).last_hidden_state
        pending.append([hidden, decoder.take(), torch.tensor([0]), torch.tensor([6]), [0]])
        result = np.full((1, 64), np.nan, dtype=np.float32)
        decoder.finish(pending, result, "cpu")
        np.testing.assert_array_equal(result, native)

    def fail(*args, **kwargs):
        raise RuntimeError("interrupted layer")

    run()
    with monkeypatch.context() as patch:
        patch.setattr(decoder.layers[failed_layer], "forward", fail)
        with pytest.raises(RuntimeError, match="interrupted layer"):
            run()
    assert pending == []
    assert all(p.is_meta for p in decoder.layers.parameters())
    run()


def test_residency_checked_against_real_depth(tiny):
    torch, text = tiny
    with pytest.raises(ValueError, match="layer count"):
        StreamedDecoder(text, [], torch, resident_layers=4)
    assert len(text.layers) == 3


@pytest.mark.parametrize("count", ["", "-1", "1.0", "auto", " 1", "1 ", "29", "000001"])
def test_residency_rejects_invalid_count_before_reading_snapshot(monkeypatch, tmp_path, count):
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", count)
    with pytest.raises(ValueError, match="RESIDENT_LAYERS"):
        e5.E5Encoder()


def test_residency_is_opt_in_and_requires_streaming(monkeypatch, tmp_path):
    monkeypatch.setattr(e5, "_FILES", {})
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "0")
    monkeypatch.delenv("OMNIMIND_E5_RESIDENT_LAYERS", raising=False)
    assert e5.E5Encoder().resident_layers == 0
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", "1")
    with pytest.raises(ValueError, match="STREAM=1"):
        e5.E5Encoder()
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    for count in (0, 1, 14, 28):
        monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", str(count))
        encoder = e5.E5Encoder()
        assert encoder.streaming and encoder.resident_layers == count
        assert encoder.name == e5.NAME


def test_residency_reaches_model_loader(monkeypatch, tmp_path):
    monkeypatch.setattr(e5, "_FILES", {})
    monkeypatch.setenv("OMNIMIND_E5_PATH", str(tmp_path))
    monkeypatch.setenv("OMNIMIND_E5_DEVICE", "cuda:1")
    monkeypatch.setenv("OMNIMIND_E5_STREAM", "1")
    monkeypatch.setenv("OMNIMIND_E5_RESIDENT_LAYERS", "4")
    cuda = SimpleNamespace(
        is_available=lambda: True,
        device=nullcontext,
        is_bf16_supported=lambda **kwargs: True,
        current_device=lambda: 1,
    )
    monkeypatch.setitem(sys.modules, "torch", SimpleNamespace(cuda=cuda))
    calls = []

    def load(root, device, torch, stream, resident_layers):
        calls.append((root, device, stream, resident_layers))
        return object(), object(), object()

    monkeypatch.setattr(e5, "_load_model", load)
    encoder = e5.E5Encoder()
    encoder._load()
    encoder._load()
    assert calls == [(tmp_path.resolve(), "cuda:1", True, 4)]
