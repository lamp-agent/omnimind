"""Locate the source recording within a longer track. Word boundaries are not labeled."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import tempfile
import wave
from collections import Counter
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import NamedTuple
from unittest.mock import patch

import av

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal

from . import moment_quotes as quotes

PROTOCOL = "omnimind-speech-timeline-v1"
EXPECTED_MANIFEST = "9c6965de46b0681e3043e65f1d03e8f4ce63dce3f8b8015d4dcaab14e9664046"
RATE = 16_000
GAP = 12_000
SILENCE = bytes(2 * GAP)
COLLECTION = "timeline"
WRITER = Principal("timeline", frozenset({COLLECTION}), True, subject="publisher")
READER = Principal("timeline", frozenset({COLLECTION}), subject="listener")


class Span(NamedTuple):
    """A half-open sample interval in a composite track."""

    track: int
    start: int
    end: int


def _pcm(audio: bytes) -> bytes:
    """Decode native FLAC samples without a resampler, mixer or volume change."""
    if not audio.startswith(b"fLaC"):
        raise ValueError("Expected a FLAC recording")
    with av.open(BytesIO(audio), format="flac") as source:
        (stream,) = source.streams.audio
        codec = stream.codec_context
        codec.thread_count = 1
        if (codec.name, codec.sample_rate, codec.layout.nb_channels) != ("flac", RATE, 1):
            raise ValueError("Expected 16 kHz mono FLAC")
        data = bytearray()
        for frame in source.decode(stream):
            if (
                frame.sample_rate != RATE
                or frame.layout.nb_channels != 1
                or frame.format.name not in {"s16", "s16p"}
            ):
                raise ValueError("Expected signed 16-bit mono samples at 16 kHz")
            data.extend(frame.to_ndarray().astype("<i2", copy=False).tobytes())
        if not data or (
            stream.duration and stream.duration * stream.time_base * RATE != len(data) // 2
        ):
            raise ValueError("Missing or incomplete audio samples")
        return bytes(data)


def _prepare(corpus: Path, folder: Path):
    recordings = quotes._speech(corpus)
    cases = quotes._speech_cases([text for _, text in recordings])
    queries = quotes._digest(
        {
            "protocol": quotes.PROTOCOL,
            "corpus": quotes.CORPUS,
            "cases": [vars(case) for case in cases],
        }
    )
    if queries != quotes.CHECKSUMS["speech"] or len(recordings) != 73 or len(cases) != 146:
        raise ValueError("Unexpected speech diagnostic")
    tracks, truth, originals, composites = [], [], [], []
    # Eight groups of eight. The ninth group includes the final singleton.
    for group in range(9):
        stop = (group + 1) * 8 if group < 8 else len(recordings)
        path = folder / f"{group:02}.wav"
        pcm = bytearray(SILENCE)
        for audio, _ in recordings[8 * group : stop]:
            samples = _pcm(audio)
            originals.append(hashlib.sha256(samples).hexdigest())
            start = len(pcm) // 2
            pcm.extend(samples)
            truth.append(Span(group, start, len(pcm) // 2))
            pcm.extend(SILENCE)
        composites.append(hashlib.sha256(pcm).hexdigest())
        tracks.append((path, len(pcm) // 2))
        with wave.open(str(path), "wb") as output:
            output.setparams((1, 2, RATE, 0, "NONE", ""))
            output.writeframes(pcm)
    digest = quotes._digest(
        {
            "protocol": PROTOCOL,
            "queries": queries,
            "pcm": ["s16le", RATE, 1],
            "silence_samples": GAP,
            "originals": originals,
            "composites": composites,
            "intervals": truth,
        }
    )
    if digest != EXPECTED_MANIFEST:
        raise ValueError("Unexpected speech timeline manifest")
    return cases, tracks, truth, digest


def _verify(kb, docs, row, mode, *, reader=READER):
    """Reopen every result under the querying identity, including negative probes."""
    lexical = mode == "lexical"
    eid = row["id" if lexical else "evidence_id"]
    source = kb.evidence(reader, eid)
    if row["document_id"] not in docs:
        raise ValueError("Invalid source track")
    track, version, samples = docs[row["document_id"]]
    start, end = row["start"], row["end"]
    if not (
        source["id"] == eid
        and source["is_current"]
        and source["document_id"] == row["document_id"]
        and source["version"] == row["version"] == version
        and source["collection"] == row["collection"] == COLLECTION
        and source["modality"] == row["modality"] == "audio"
        and 0 <= source["start"] <= start < end <= source["end"] <= samples / RATE
    ):
        raise ValueError("Invalid timeline citation")
    if lexical:
        if any(row[k] != source[k] for k in ("text", "start", "end")):
            raise ValueError("Invalid lexical segment")
    elif not (
        row["channel"] == "speech"
        and row["quote"]
        and (mode != "words" or isinstance(row["normalized"], bool))
        and any(
            row["quote"] in item["text"] and item["start"] <= start < end <= item["end"]
            for item in source["meta"]["utterances"]
        )
    ):
        raise ValueError("Invalid timed quotation")
    span = Span(track, round(start * RATE), round(end * RATE))
    if span.start >= span.end:
        raise ValueError("Invalid sample interval")
    return span


def _fetch(kb, docs, phrase, mode):
    if mode == "lexical":
        # A sixth hit detects overflow for the list API. Grade only the first five.
        rows = kb.search(READER, phrase, collection=COLLECTION, mode=mode, limit=6)
        truncated = len(rows) > 5
    else:
        request = MomentQuoteRequest(
            phrase=phrase, match=mode, channel="speech", collection=COLLECTION, limit=5
        )
        response = locate_quotes(kb, READER, request)
        rows, truncated = response["hits"], response["truncated"]
    return [_verify(kb, docs, row, mode) for row in rows][:5], truncated


def _score(cases, truth, predictions):
    counts = Counter(positives=0, negatives=0, negative_empty=0)
    durations = []
    for case, (hits, truncated) in zip(cases, predictions, strict=True):
        counts["truncated"] += truncated
        if case.recording is None:
            counts["negatives"] += 1
            counts["negative_empty"] += not hits
            continue
        counts["positives"] += 1
        target = truth[case.recording]
        for k in (1, 5):
            same = [h for h in hits[:k] if h.track == target.track]
            timed = [h for h in same if 2 * target.start <= h.start + h.end < 2 * target.end]
            counts[f"correct_document_at_{k}"] += bool(same)
            counts[f"midpoint_at_{k}"] += bool(timed)
            counts[f"contained_at_{k}"] += any(
                target.start <= h.start and h.end <= target.end for h in timed
            )
            if k == 1:
                counts["positive_empty"] += not hits
                counts["wrong_document_at_1"] += bool(hits and not same)
                counts["wrong_time_at_1"] += bool(same and not timed)
                if timed:
                    durations.append((timed[0].end - timed[0].start) / RATE)
            else:
                counts["positive_sets_with_other_source"] += len(same) < len(hits)
                counts["positive_sets_with_wrong_time"] += len(timed) < len(same)
    median = round(statistics.median(durations), 6) if durations else None
    return {**counts, "median_first_correct_seconds": median}


def run(corpus: Path, model: Path):
    if not model.is_dir():
        raise ValueError("Expected a local speech model directory")
    env = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    env.update(
        OMNIMIND_ENCODER="local",
        OMNIMIND_AUDIO_MODE="off",
        OMNIMIND_ASR_MODEL=str(model.resolve()),
        OMNIMIND_ASR_LANGUAGE="en",
        HF_HUB_OFFLINE="1",
    )
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, env, clear=True):
        folder = Path(tmp)
        cases, tracks, truth, digest = _prepare(corpus, folder)
        with closing(KnowledgeBase(folder / "index")) as kb:
            docs = {}
            for i, (path, samples) in enumerate(tracks):
                doc = kb.ingest(WRITER, path, COLLECTION, title="Recording")
                docs[doc["id"]] = (i, doc["version"], samples)
            if len(docs) != len(tracks):
                raise ValueError("Expected distinct indexed tracks")
            return {
                "protocol": PROTOCOL,
                "omnimind": __version__,
                "encoder": kb.encoder.name,
                "enrichment": kb.enricher.name,
                "manifest_sha256": digest,
                "queries_sha256": quotes.CHECKSUMS["speech"],
                "recordings": len(truth),
                "tracks": len(docs),
                "sample_rate": RATE,
                "silence_samples": GAP,
                "total_samples": sum(n for _, n in tracks),
                "results": {
                    mode: _score(cases, truth, (_fetch(kb, docs, c.phrase, mode) for c in cases))
                    for mode in ("lexical", "literal", "words")
                },
            }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech-corpus", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a new output file")
    report = json.dumps(run(args.speech_corpus, args.model), indent=2, sort_keys=True)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf8", newline="\n") as f:
        f.write(report + "\n")


if __name__ == "__main__":
    main()
