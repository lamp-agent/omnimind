"""Run the same BF16 decoder over multiple batches one layer at a time."""

from __future__ import annotations

from contextlib import ExitStack


class StreamedDecoder:
    """Bound GPU weight residency without changing minibatches or attention."""

    def __init__(self, text, paths, torch):
        class Capture(torch.nn.Module):
            def forward(self, hidden_states, **kwargs):
                self.arguments = kwargs
                return hidden_states

        if set(text.config.layer_types) != {"full_attention"}:
            raise RuntimeError("E5 streaming requires uniform full attention")
        self.layers = text.layers.eval()
        self.norm = text.norm
        self.capture = Capture()
        text.layers = torch.nn.ModuleList([self.capture])
        text.norm = torch.nn.Identity()
        self.paths = paths
        self.torch = torch

    def take(self):
        # The native text backbone constructs the exact mask and multi-axis
        # rotary positions once per batch. Every decoder layer uses this pair.
        arguments, self.capture.arguments = self.capture.arguments, None
        if arguments.get("use_cache") or arguments.get("cache") is not None:
            raise RuntimeError("KV caching is disabled for retrieval")
        return arguments

    def finish(self, pending, result, device):
        from safetensors import safe_open

        with ExitStack() as readers:
            shards = {
                path: readers.enter_context(
                    safe_open(path, framework="pt", device="cpu", backend="pread")
                )
                for path in self.paths
            }
            keys = {k: shard for shard in shards.values() for k in shard.keys()}
            for number, layer in enumerate(self.layers):
                prefix = f"model.layers.{number}."
                state = {
                    name: keys[prefix + name].get_tensor(prefix + name).to(device)
                    for name in layer.state_dict()
                }
                try:
                    layer.load_state_dict(state, strict=True, assign=True)
                    for batch in pending:
                        batch[0] = layer(batch[0], **batch[1])
                finally:
                    layer.to_empty(device="meta")
                    del state

        for hidden, _, rows, last, indices in pending:
            result[indices] = self.norm(hidden)[rows, last].float().cpu().numpy()
        pending.clear()
