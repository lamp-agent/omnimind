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


def _weights(layer, number, keys):
    prefix = f"model.layers.{number}."
    for name in layer.state_dict():
        key = prefix + name
        yield name, keys[key].get_tensor(key)


def _load_layer(layer, weights, device):
    # Uncached layers are iterators so only one CPU tensor is needed at a time.
    state = {name: value.to(device) for name, value in weights}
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
        self.host_budget_bytes = 0
        self._host = {}
        self._host_bytes = 0
        self._warm = False
        self.layers = text.layers.eval()
        self.norm = text.norm
        self.capture = Capture()
        text.layers = torch.nn.ModuleList([self.capture])
        text.norm = torch.nn.Identity()
        self.paths = paths

    @property
    def host_layers(self):
        return len(self._host)

    def _load(self, layer, number, keep, keys, device):
        weights = self._host.get(number)
        if weights is None:
            weights = _weights(layer, number, keys)
            remaining = self.host_budget_bytes - self._host_bytes
            # The pinned BF16 decoder has equal-sized layers. Retain a prefix
            # after the GPU layers, and only if the whole layer fits.
            if not keep and remaining > 0 and not self._warm:
                weights = tuple(weights)
                size = sum(value.nbytes for _, value in weights)
                if size <= remaining:
                    self._host[number] = weights
                    self._host_bytes += size
        _load_layer(layer, weights, device)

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
                        if keys is None and number not in self._host:
                            keys = _readers(self.paths, readers)
                        self._load(layer, number, keep, keys, device)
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
            self._host.clear()
            self._host_bytes = 0
            for number in range(self.resident_layers):
                self.layers[number].to_empty(device="meta")
            raise
        finally:
            pending.clear()
