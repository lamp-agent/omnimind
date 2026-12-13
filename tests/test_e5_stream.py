"""Optional CPU-only E5 streaming checks with synthetic BF16 shards."""

import numpy as np
import pytest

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


def _stream(torch, text, tmp_path, omit=None):
    from safetensors.torch import save_file

    # Split each layer across two files and force all parameters to be reloaded.
    weights = {f"model.layers.{k}": v for k, v in text.layers.state_dict().items()}
    if omit:
        del weights[omit]
    paths = [tmp_path / f"{i}.safetensors" for i in range(2)]
    for i, path in enumerate(paths):
        save_file({k: weights[k] for k in list(weights)[i::2]}, path)
    text.layers.to_empty(device="meta")
    return StreamedDecoder(text, paths, torch)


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


def test_matches_native_bf16_across_batches_and_reloads(tiny, tmp_path):
    torch, text = tiny
    batches = [
        _batch(torch, text, [3], 13),
        _batch(torch, text, [0, 2, 5, 8], 23, multi_axis=True),
    ]
    native = [text(**batch).last_hidden_state for batch in batches]
    decoder = _stream(torch, text, tmp_path)
    pending = []
    for all_tokens in (False, True):
        # First pool the last attended token, then check every position including pads.
        expected = []
        offset = 0
        for batch, reference in zip(batches, native, strict=True):
            hidden = text(**batch).last_hidden_state
            args = decoder.take()
            size, length, _ = reference.shape
            rows = torch.arange(size)
            last = torch.full_like(rows, length - 1)
            if all_tokens:
                rows = rows.repeat_interleave(length)
                last = torch.arange(length).repeat(size)
            indices = list(reversed(range(offset, offset + len(rows))))
            pending.append([hidden, args, rows, last, indices])
            expected.append(reference[rows, last].float().numpy()[::-1])
            offset += len(rows)
        result = np.full((offset, 64), np.nan, dtype=np.float32)
        decoder.finish(pending, result, "cpu")
        assert pending == []
        assert all(p.is_meta for p in decoder.layers.parameters())
        assert np.isfinite(result).all()
        np.testing.assert_array_equal(result, np.concatenate(expected))


def test_missing_second_layer_weight_fails_closed(tiny, tmp_path):
    torch, text = tiny
    key = "model.layers.1.self_attn.q_proj.weight"
    decoder = _stream(torch, text, tmp_path, omit=key)
    hidden = text(**_batch(torch, text, [2], 9)).last_hidden_state
    pending = [[hidden, decoder.take(), torch.tensor([0]), torch.tensor([8]), [0]]]
    result = np.full((1, 64), np.nan, dtype=np.float32)
    with pytest.raises(KeyError) as error:
        decoder.finish(pending, result, "cpu")
    assert error.value.args == (key,)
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
