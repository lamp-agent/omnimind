"""Pinned E5-Omni-7B. Uses the native Transformers backbone and local safetensors."""

from __future__ import annotations

import hashlib
import os
import re
import tempfile
import threading
from pathlib import Path

import numpy as np
from PIL import Image

from .gemma import _rgb
from .types import Segment

NAME = "e5-omni:3584:v1:bfloat16:e7679b8ddcc20bf351811bed"
DIMENSION = 3584
_DECODER_LAYERS = 28
# Haon-Chen/e5-omni-7B at e7679b8ddcc20bf351811bedbca38e9cfee334d6
_FILES = {
    "added_tokens.json": "e81a2cc3bd867a1217019eed202d1d8a07e1063ece716f22060dda14f6cc07d8",
    "chat_template.jinja": "d027e14db2e64eb2c23597240d42ea747b4fd5efd6e6a7604a990949c610f79c",
    "config.json": "7ae896f05feb94afd605221ccd1b06ee6002286085b2714d262db44c0ae57cc3",
    "merges.txt": "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5",
    "model-00001-of-00004.safetensors": "28a90ac824b8558cbfe3cc98b6ac58065a371c442e23055fafba8b318ec448ac",
    "model-00002-of-00004.safetensors": "d31d3d3eb4813802e8971947f8795393765bb4312aa4eaf9e29246dbcfb5c94f",
    "model-00003-of-00004.safetensors": "6f574bef6b1a978b5b4472c6c8a0248a3cb4d4c9b48dffe463cf8463feb1d889",
    "model-00004-of-00004.safetensors": "ac16577e9ee25eb36df9e8725e029c4a6cc8ff11faf4bdbfdf5b7640250ca925",
    "preprocessor_config.json": "b47055ce61463ce143e9aab741d55c0aa520801a0a5d63be73c5b17cecb6bc69",
    "special_tokens_map.json": "db7fd39f5dc9ee37998c3ed04e3a3386989182a550064d2a2a9af16822cf22f4",
    "tokenizer.json": "8441917e39ae0244e06d704b95b3124795cec478e297f9afac39ba670d7e9d99",
    "tokenizer_config.json": "23ec41e1562bab95487376c350e16e72a1b5e1e14a33f88e3c212b17a57f72c1",
    "vocab.json": "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910",
}
_TEMPLATE = (
    "<|im_start|>system\nYou are a helpful assistant.<|im_end|>\n"
    "<|im_start|>user\n{}<|im_end|>\n<|im_start|>assistant\n<|endoftext|>"
)
_IMAGE = "<|vision_bos|><|IMAGE|><|vision_eos|>"
_AUDIO = "<|audio_bos|><|AUDIO|><|audio_eos|>"
_VIDEO = "<|vision_bos|><|VIDEO|><|vision_eos|>"


# Every layer in the pinned BF16 shards has the same size, including both layer norms.
_LAYER_BYTES = 466_115_584


def _resident_count(budget_mb, cuda, *, joint):
    """Choose once, after the towers load. Leave space for inference and one streamed layer."""
    free, total = cuda.mem_get_info()
    fraction = cuda.get_per_process_memory_fraction()
    available = min(free, int(total * fraction) - cuda.memory_reserved())
    # Dual search may load Gemma after E5. The allowance includes media activations.
    spare = (6144 if joint else 4096) * 1024**2
    capacity = min(budget_mb * 1024**2, max(0, available - spare)) // _LAYER_BYTES
    if capacity >= _DECODER_LAYERS:
        return _DECODER_LAYERS
    return max(0, capacity - 1)


def _stamp(root):
    result = []
    for name in _FILES:
        info = (root / name).stat()
        result.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
    return tuple(result)


def _verify(root: Path):
    stamps = []
    for name, expected in _FILES.items():
        path = root / name
        if not path.is_file():
            raise ValueError(f"Incomplete E5-Omni snapshot, missing {name}")
        with path.open("rb") as source:
            info = os.fstat(source.fileno())
            stamps.append((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns))
            if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                raise ValueError(f"Unexpected E5-Omni checksum for {name}")

    return tuple(stamps)


def _load_model(root, device, torch, stream, resident_layers=0):
    from safetensors import safe_open
    from transformers import Qwen2_5OmniProcessor, Qwen2_5OmniThinkerConfig
    from transformers.models.qwen2_5_omni.modeling_qwen2_5_omni import Qwen2_5OmniThinkerModel

    # Isolate the exact configuration from other files in a Hub cache directory.
    with tempfile.TemporaryDirectory() as tmp:
        for name in _FILES:
            if not name.endswith(".safetensors"):
                (Path(tmp) / name).write_bytes((root / name).read_bytes())
        processor = Qwen2_5OmniProcessor.from_pretrained(tmp, local_files_only=True)
        cfg = Qwen2_5OmniThinkerConfig.from_pretrained(tmp, local_files_only=True)

    cfg._attn_implementation = "sdpa"
    cfg.text_config.use_cache = False
    # Avoid allocating a second 16 GB model or a vocabulary-sized output layer.
    with torch.device("meta"):
        model = Qwen2_5OmniThinkerModel(cfg)
    # These three small modules contain generated, non-persistent buffers.
    for block in (model.visual, model.language_model):
        block.rotary_emb = type(block.rotary_emb)(block.config)
    pos = model.audio_tower.positional_embedding
    model.audio_tower.positional_embedding = type(pos)(pos.length, pos.channels)
    layers = None
    if stream:
        layers = model.language_model.layers
        model.language_model.layers = torch.nn.ModuleList()
    state = {}
    paths = []
    for name in _FILES:
        if not name.endswith(".safetensors"):
            continue
        paths.append(root / name)
        # Read individual tensors. Mapping a whole shard can reserve another
        # 5 GB of Windows commit even when the destination is a CUDA device.
        with safe_open(root / name, framework="pt", device="cpu", backend="pread") as shard:
            for key in shard.keys():
                if key == "lm_head.weight":
                    continue
                new = "language_model." + key[6:] if key.startswith("model.") else key
                if stream and key.startswith("model.layers."):
                    continue
                state[new] = shard.get_tensor(key).to(device)
    model.load_state_dict(state, strict=True, assign=True)
    model.to(device).eval()
    decoder = None
    if stream:
        from ._embeddings.e5_stream import StreamedDecoder

        model.language_model.layers = layers
        decoder = StreamedDecoder(
            model.language_model, paths, torch, resident_layers=resident_layers
        )
    return processor, model, decoder


def _visual(blob):
    image = _rgb(blob)
    # The native resize rejects ratios over 200. Keep every pixel of a banner.
    width, height = image.size
    short = (max(width, height) + 199) // 200
    if min(width, height) >= short:
        return image
    padded = Image.new("RGB", (max(short, width), max(short, height)), "white")
    padded.paste(image, ((padded.width - width) // 2, (padded.height - height) // 2))
    return padded


def _fps(segment):
    times = segment.meta.get("frame_times")
    if isinstance(times, (list, tuple)) and len(times) == len(segment.frames) and len(times) > 1:
        steps = np.diff(np.asarray(times, dtype=np.float64))
        if np.isfinite(steps).all() and (steps > 0).all():
            return min(2.0, 1.0 / float(steps.mean()))
    return 2.0


def _prepare(segment: Segment, tokenizer):
    items = {}
    parts = []
    if segment.frames:
        if len(segment.frames) > 32:
            raise ValueError("Split video into windows of at most 32 decoded frames")
        frames = [_visual(blob) for blob in segment.frames]
        size = frames[0].size
        items["videos"] = [
            np.stack([np.asarray(im.resize(size) if im.size != size else im) for im in frames])
        ]
        items["videos_kwargs"] = {
            "fps": _fps(segment),
            "input_data_format": "channels_last",
            "do_sample_frames": False,
            "cap_pixels_per_frame": True,
            "size": {"shortest_edge": 4 * 28**2, "longest_edge": 64 * 28**2},
        }
        parts.append(_VIDEO)
    elif segment.image:
        items["images"] = [_visual(segment.image)]
        parts.append(_IMAGE)
    if segment.audio is not None:
        wave = np.asarray(segment.audio, dtype=np.float32)
        if wave.ndim != 1 or not wave.size or not np.isfinite(wave).all():
            raise ValueError("Audio must be a nonempty, finite, mono 16 kHz waveform")
        if wave.size > 30 * 16_000:
            raise ValueError("Split audio into windows of at most 30 seconds")
        wave = np.pad(wave, (0, max(0, 1600 - wave.size)))
        items["audio"] = [wave]
        items["audio_kwargs"] = {
            "sampling_rate": 16_000,
            # Reserve half a 400-sample FFT window for the final real frame.
            "max_length": (len(wave) + 200 + 159) // 160 * 160,
            "truncation": False,
            "return_attention_mask": True,
        }
        parts.append(_AUDIO)
    if segment.text.strip():
        text = segment.text.replace("<|", "<| ")
        if len(text) > 512:
            ids = tokenizer.encode(text, add_special_tokens=False, truncation=True, max_length=2048)
            text = tokenizer.decode(ids, skip_special_tokens=False)
        if segment.meta.get("is_query") is True:
            text = "Query: " + text
        parts.append(text)
    if not parts:
        raise ValueError("At least one text, image, audio, or video input is required")
    items["text"] = [_TEMPLATE.format("".join(parts))]
    return items


class E5Encoder:
    """Four-modality encoder with pinned BF16 weights and an independent index."""

    name = NAME

    def __init__(self):
        root = os.environ.get("OMNIMIND_E5_PATH", "").strip()
        if not root:
            raise ValueError("Set OMNIMIND_E5_PATH to the pinned Haon-Chen/e5-omni-7B snapshot")
        self._device = os.environ.get("OMNIMIND_E5_DEVICE", "cuda")
        if not re.fullmatch(r"cuda(?::\d+)?", self._device):
            raise ValueError("OMNIMIND_E5_DEVICE must be cuda or cuda:N")
        stream = os.environ.get("OMNIMIND_E5_STREAM", "0")
        if stream not in ("0", "1"):
            raise ValueError("OMNIMIND_E5_STREAM must be 0 or 1")
        self.streaming = stream == "1"
        count = os.environ.get("OMNIMIND_E5_RESIDENT_LAYERS", "0")
        if not re.fullmatch(r"[0-9]{1,5}", count) or int(count) > _DECODER_LAYERS:
            raise ValueError(f"OMNIMIND_E5_RESIDENT_LAYERS must be 0 to {_DECODER_LAYERS}")
        self.resident_layers = int(count)
        budget = os.environ.get("OMNIMIND_E5_DECODER_MB", "0")
        if not re.fullmatch(r"[0-9]{1,5}", budget) or int(budget) > 65536:
            raise ValueError("OMNIMIND_E5_DECODER_MB must be 0 to 65536")
        self.decoder_mb = int(budget)
        host = os.environ.get("OMNIMIND_E5_HOST_MB", "0")
        if not re.fullmatch(r"[0-9]{1,5}", host) or int(host) > 65536:
            raise ValueError("OMNIMIND_E5_HOST_MB must be 0 to 65536")
        self.host_mb = int(host)
        if self.host_mb and not self.streaming:
            raise ValueError("OMNIMIND_E5_HOST_MB requires OMNIMIND_E5_STREAM=1")
        self._joint = os.environ.get("OMNIMIND_ENCODER", "").strip().lower() == "e5+gemma"
        if self.decoder_mb and (not self.streaming or self.resident_layers):
            raise ValueError(
                "OMNIMIND_E5_DECODER_MB requires OMNIMIND_E5_STREAM=1 and zero fixed layers"
            )
        if self.resident_layers and not self.streaming:
            raise ValueError("OMNIMIND_E5_RESIDENT_LAYERS requires OMNIMIND_E5_STREAM=1")
        self._root = Path(root).expanduser().resolve()
        self._stamp = _verify(self._root)
        self._decoder = None
        self._lock = threading.Lock()
        self._model = None

    @property
    def host_layers(self):
        return self._decoder.host_layers if self._decoder is not None and self.host_mb else 0

    def _load(self):
        if self._model is not None:
            return
        try:
            import torch

            if not torch.cuda.is_available():
                raise RuntimeError("E5-Omni requires CUDA with BF16 support")
            with torch.cuda.device(self._device):
                if not torch.cuda.is_bf16_supported(including_emulation=False):
                    raise RuntimeError("E5-Omni requires CUDA with BF16 support")
                self._device = f"cuda:{torch.cuda.current_device()}"
                processor, model, decoder = _load_model(
                    self._root, self._device, torch, self.streaming, self.resident_layers
                )
                if self.decoder_mb:
                    count = _resident_count(self.decoder_mb, torch.cuda, joint=self._joint)
                    decoder.resident_layers = count
                    self.resident_layers = count
                if self.host_mb:
                    # Exclude the GPU prefix. Round down before the first read
                    # to avoid buffering a partial layer during a cold start.
                    count = min(
                        self.host_mb * 1024**2 // _LAYER_BYTES,
                        _DECODER_LAYERS - self.resident_layers,
                    )
                    decoder.host_budget_bytes = count * _LAYER_BYTES
                self._processor, self._model, self._decoder = processor, model, decoder
            self._torch = torch
        except ImportError as exc:
            raise RuntimeError("Install lamp-omnimind[e5] for local inference") from exc

    def _infer(self, inputs):
        batch = self._processor(
            **inputs,
            text_kwargs={"padding": True, "padding_side": "left", "truncation": False},
            return_tensors="pt",
        )
        if batch["input_ids"].shape[-1] > 8192:
            raise ValueError("Split long E5-Omni inputs into smaller segments")
        batch = batch.to(device=self._device, dtype=self._torch.bfloat16)
        hidden = self._model(**batch, use_cache=False, return_dict=True).last_hidden_state
        mask = batch["attention_mask"]
        # EOS and padding share ID 151643. Take the last *attended* token.
        last = mask.size(1) - 1 - mask.long().flip(1).argmax(1)
        rows = self._torch.arange(mask.size(0), device=mask.device)
        if self._decoder is not None:
            return [hidden, self._decoder.take(), rows, last]
        return hidden[rows, last].float().cpu().numpy()

    def encode(self, segments: list[Segment]) -> np.ndarray:
        result = np.empty((len(segments), DIMENSION), dtype=np.float32)
        if not segments:
            return result
        with self._lock:
            if self._stamp != _stamp(self._root):
                raise RuntimeError("E5-Omni snapshot changed after verification")
            self._load()
            with self._torch.inference_mode():
                pending = []
                tokens = 0

                def infer(indices, inputs):
                    nonlocal tokens
                    output = self._infer(inputs)
                    if self._decoder is None:
                        result[indices] = output
                        return
                    pending.append([*output, indices])
                    tokens += output[0].numel() // DIMENSION
                    if tokens >= 65536:
                        self._decoder.finish(pending, result, self._device)
                        tokens = 0

                groups = {False: [], True: []}
                for i, segment in enumerate(segments):
                    if (
                        segment.audio is not None
                        or segment.frames
                        or len(segment.text.encode()) > 512
                    ):
                        infer([i], _prepare(segment, self._processor.tokenizer))
                    else:
                        groups[bool(segment.image)].append(i)
                for images, ids in groups.items():
                    size = 4 if images else 32
                    for start in range(0, len(ids), size):
                        indices = ids[start : start + size]
                        data = [_prepare(segments[i], self._processor.tokenizer) for i in indices]
                        batch = {k: [v[k][0] for v in data] for k in data[0]}
                        infer(indices, batch)
                if pending:
                    self._decoder.finish(pending, result, self._device)
            if self._stamp != _stamp(self._root):
                raise RuntimeError("E5-Omni snapshot changed during inference")
        norms = np.linalg.norm(result, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms < 1e-12).any():
            raise RuntimeError("E5-Omni produced a non-finite or empty embedding")
        return result / norms
