"""Run the same BF16 decoder across batches, optionally keeping its first layers loaded."""

from __future__ import annotations

from contextlib import ExitStack


def _readers(paths, stack):
    from safetensors import safe_open

    keys = {}
    for path in paths:
        shard = stack.enter_context(safe_open(path, framework="pt", device="cpu", backend="pread"))
        keys.update(dict.fromkeys(shard.keys(), shard))
    return keys


def _load_layer(layer, number, keys, device):
    prefix = f"model.layers.{number}."
    state = {
        name: keys[prefix + name].get_tensor(prefix + name).to(device)
        for name in layer.state_dict()
    }
    layer.load_state_dict(state, strict=True, assign=True)


class StreamedDecoder:
    """Bound GPU weight residency without changing minibatches or attention."""

    def __init__(self, text, paths, torch, *, resident_layers=0):
        class Capture(torch.nn.Module):
            def forward(self, hidden_states, **kwargs):
                self.arguments = kwargs
                return hidden_states

        if set(text.config.layer_types) != {"full_attention"}:
            raise RuntimeError("E5 streaming requires uniform full attention")
        if type(resident_layers) is not int or not 0 <= resident_layers <= len(text.layers):
            raise ValueError("Invalid E5 resident layer count")
        self.resident_layers = resident_layers
        self._warm = False
        self.layers = text.layers.eval()
        self.norm = text.norm
        self.capture = Capture()
        text.layers = torch.nn.ModuleList([self.capture])
        text.norm = torch.nn.Identity()
        self.paths = paths

    def take(self):
        # The native text backbone constructs the exact mask and multi-axis
        # rotary positions once per batch. Every decoder layer uses this pair.
        arguments, self.capture.arguments = self.capture.arguments, None
        if arguments.get("use_cache") or arguments.get("cache") is not None:
            raise RuntimeError("KV caching is disabled for retrieval")
        return arguments

    def _forward(self, pending, device):
        with ExitStack() as readers:
            keys = None
            for number, layer in enumerate(self.layers):
                keep = number < self.resident_layers
                try:
                    if not (keep and self._warm):
                        if keys is None:
                            keys = _readers(self.paths, readers)
                        _load_layer(layer, number, keys, device)
                    for batch in pending:
                        batch[0] = layer(batch[0], **batch[1])
                finally:
                    if not keep:
                        layer.to_empty(device="meta")

    def finish(self, pending, result, device):
        if not pending:
            return
        try:
            self._forward(pending, device)
            for hidden, _, rows, last, indices in pending:
                result[indices] = self.norm(hidden)[rows, last].float().cpu().numpy()
            self._warm = True
        except BaseException:
            # A partially assigned layer must never be reused by the next request.
            self._warm = False
            for number in range(self.resident_layers):
                self.layers[number].to_empty(device="meta")
            raise
        finally:
            pending.clear()
