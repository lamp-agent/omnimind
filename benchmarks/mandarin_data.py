"""Prepare timed Mandarin probes from a pinned local copy of Google FLEURS."""

from __future__ import annotations

import hashlib
import re
import wave
from collections import Counter
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path

import av
import numpy as np

from omnimind.lexical import norm

from .moment_quotes import _digest
from .speech_timeline import RATE, SILENCE, Span

PROTOCOL = "omnimind-mandarin-timeline-v1"
REVISION = "be675a8bc08e10d67498831e25d9f87e7e498336"
# SHA-256, total recordings, sentences.
FILES = {
    "validation": ("18698ffdd46c36c54af641821684d3f0313a7b64e0a49615597ec61a98f2b57e", 409, 150),
    "test": ("87c0aebbe183f3a36ac87b5c3421b6ab57036824744ff695029a3f858e7622fd", 945, 349),
}
MANIFESTS = {
    "validation": "9465d8d914294971bf29647d23fca0e007d2aff197b0d8bd373359d3f79401d6",
    "test": "8afebc02dc65fe346619b6d46c145617c6a47f719bc8b5ba1dbbcb1008f9b9c0",
}
GROUP = 8
_WINDOWS = re.compile(r"(?=([\u4e00-\u9fff]{8}))")
_NON_HAN = re.compile(r"[^\u4e00-\u9fff]+")


@dataclass(frozen=True)
class Probe:
    index: int
    phrase: str
    changed: str


def _probes(labels: list[str]) -> list[Probe]:
    """Choose by location in the reference alone, before any recognition or ranking."""
    clean = [_NON_HAN.sub("", norm(text)) for text in labels]
    joined = "\n".join(clean)
    counts = Counter("".join(clean))
    alphabet = sorted(counts, key=lambda ch: (-counts[ch], ch))
    output = []
    for i, text in enumerate(labels):
        windows = sorted(
            _WINDOWS.finditer(text),
            key=lambda m: (abs(2 * m.start() + 8 - len(text)), m.start()),
        )
        for window in windows:
            phrase = window[1]
            key = norm(phrase)
            if len(key) != 8 or key not in clean[i] or joined.find(key) != joined.rfind(key):
                continue
            # A one-character edit shares the first seven characters. Check
            # absence across all labels, including punctuation-free variants.
            for char in alphabet:
                changed = phrase[:-1] + char
                if norm(changed) not in joined:
                    output.append(Probe(i, phrase, changed))
                    break
            else:
                continue
            break
    return output


def _read(path: Path, split: str):
    digest, n_rows, n_labels = FILES[split]
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
            raise ValueError("Unexpected FLEURS source, check the split and SHA-256")

    from pyarrow.parquet import ParquetFile

    table = ParquetFile(path)
    rows = table.read(
        columns=["id", "raw_transcription", "language", "num_samples"], use_threads=False
    ).to_pylist()
    first = {}
    labels = {}
    for i, row in enumerate(rows):
        key, text = row["id"], row["raw_transcription"]
        if row["language"] != "Mandarin Chinese" or labels.setdefault(key, text) != text:
            raise ValueError("Inconsistent FLEURS labels")
        first.setdefault(key, i)
    if len(rows) != n_rows or len(first) != n_labels or len(set(labels.values())) != n_labels:
        raise ValueError("Unexpected FLEURS split")
    return table, {i: rows[i]["num_samples"] for i in first.values()}, list(labels.values())


def _pcm(data: bytes, samples: int) -> bytes:
    """Round float PCM to signed 16-bit without resampling or gain adjustments."""
    if not data.startswith(b"RIFF") or not 0 < samples <= RATE * 60:
        raise ValueError("Invalid Mandarin recording")
    signal = bytearray()
    with av.open(BytesIO(data), format="wav") as file:
        (stream,) = file.streams.audio
        codec = stream.codec_context
        if (codec.name, codec.sample_rate, codec.layout.nb_channels) != ("pcm_f32le", RATE, 1):
            raise ValueError("Expected mono 16 kHz float PCM")
        for frame in file.decode(stream):
            values = frame.to_ndarray()
            if not np.isfinite(values).all():
                raise ValueError("Invalid PCM values")
            signal.extend(np.clip(np.rint(values * 32768), -32768, 32767).astype("<i2").tobytes())
    if len(signal) != samples * 2:
        raise ValueError("FLEURS sample count does not match")
    return bytes(signal)


def _clips(table, selected):
    position = 0
    for batch in table.iter_batches(columns=["audio"], batch_size=4, use_threads=False):
        for row in batch.to_pylist():
            if position in selected:
                yield _pcm(row["audio"]["bytes"], selected[position])
            position += 1


def _tracks(clips, size: int, folder: Path):
    tracks, truth, digests = [], [], []
    pcm = bytearray(SILENCE)
    for i, audio in enumerate(clips):
        start = len(pcm) // 2
        pcm.extend(audio)
        truth.append(Span(len(tracks), start, len(pcm) // 2))
        pcm.extend(SILENCE)
        if (i + 1) % GROUP and i + 1 < size:
            continue
        path = folder / f"track-{len(tracks):03}.wav"
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, RATE, 0, "NONE", ""))
            output.writeframes(pcm)
        tracks.append((path, len(pcm) // 2))
        digests.append(hashlib.sha256(pcm).hexdigest())
        pcm = bytearray(SILENCE)
    if len(truth) != size:
        raise ValueError("Missing or extra recordings")
    return tracks, truth, digests


def prepare(root: Path, split: str, folder: Path):
    path = root / f"{split}-00000-of-00001.parquet"
    table, selected, labels = _read(path, split)
    probes = _probes(labels)
    tracks, truth, digests = _tracks(_clips(table, selected), len(labels), folder)
    manifest = {
        "protocol": PROTOCOL,
        "revision": REVISION,
        "split": split,
        "file_sha256": FILES[split][0],
        "selected_rows_sha256": _digest(list(selected)),
        "queries_sha256": _digest([vars(p) for p in probes]),
        "audio_sha256": _digest([digests, truth, RATE]),
        "recordings": len(labels),
        "excluded": len(labels) - len(probes),
        "queries_per_condition": len(probes),
        "tracks": len(tracks),
        "samples": sum(samples for _, samples in tracks),
    }
    if _digest(manifest) != MANIFESTS[split]:
        raise ValueError("Unexpected Mandarin queries or PCM, check your data and dependencies")
    return probes, tracks, truth, manifest
