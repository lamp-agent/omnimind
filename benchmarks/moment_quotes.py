"""Replay timed quote localization on generated subtitles or 73 pinned speech recordings."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import statistics
import tempfile
from contextlib import closing
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import av
from PIL import Image

from omnimind import __version__
from omnimind.core import KnowledgeBase
from omnimind.moment_quotes import MomentQuoteRequest, locate_quotes
from omnimind.types import Principal

PROTOCOL = "omnimind-moment-quotes-v1"
CORPUS = "4e69a06fa5edc90921e5e7e39a7084881f8b3ed9c805c574f4f39c6fde27c603"
OWNER = Principal("local", frozenset({"training"}), True)
CHECKSUMS = {
    "speech": "954a42fd97282818e52f4034127eb4048b2f4b771868e1f8ebfe05b79e59c74b",
    "subtitle": "a0a0052c6665a1eafd88ba350ff2f46d62d106eac61869f481bf8c4a55d24ad3",
}
SCHEDULE = ((350, 950), (1400, 2400), (2800, 3600))
# Each triple is one embedded subtitle, one literal probe, one absent variant.
SUBTITLES = (
    (
        ("故障码 E17，请确认。", "E17", "E17-1"),
        ("请返回帮助页面", "返回帮助页面", "返回首页"),
        ("Lift the blue cover.", "the blue cover", "the blue button"),
    ),
    (
        ("故障码 E170。", "E170", "E170.1"),
        ("按下红色按钮", "按下红色按钮", "红色按钮按下"),
        ("Check the power cable.", "power cable", "cable power"),
    ),
    (
        ("部件 SKU-42 到货", "sku-42", "SKU.42"),
        ("Wait for the green light.", "green light", "green cover"),
        ("核对检修计划", "检修计划", "检修记录"),
    ),
    (
        ("编号AB/55已启用", "AB/55", "AB-55"),
        ("Remove the battery pack.", "battery pack", "battery cable"),
        ("蓝色标签向上", "蓝色标签", "蓝色按钮"),
    ),
)


@dataclass(frozen=True)
class Case:
    phrase: str
    recording: int | None
    seconds: tuple[float, float] | None = None


def _digest(content) -> str:
    raw = json.dumps(content, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(raw.encode()).hexdigest()


def _subtitle_cases():
    return [
        case
        for i, rows in enumerate(SUBTITLES)
        for (_, query, absent), (left, right) in zip(rows, SCHEDULE, strict=True)
        for case in (Case(query, i, (left / 1000, right / 1000)), Case(absent, None))
    ]


def _speech_cases(transcripts):
    """Match the four central words in the existing English speech diagnostic."""
    words = [re.findall(r"[a-z0-9]+(?:'[a-z]+)?", text.lower()) for text in transcripts]
    cases = []
    for i, row in enumerate(words):
        start = max(0, (len(row) - 4) // 2)
        excerpt = row[start : start + 4]
        cases.append(Case(" ".join(excerpt), i))
        # Replace the final word using another recording. Exclude any resulting
        # probe that occurs in the normalized human references.
        for other in words[i + 1 :] + words[:i]:
            altered = [*excerpt[:-1], other[-1]]
            phrase = " ".join(altered)
            if altered != excerpt and all(
                f" {phrase} " not in " " + " ".join(ref) + " " for ref in words
            ):
                cases.append(Case(phrase, None))
                break
    return cases


def _video(path, rows):
    """Four seconds, a hard cut at two seconds and one cue spanning the cut."""

    def clock(ms):
        return f"00:00:{ms // 1000:02},{ms % 1000:03}"

    srt = "".join(
        f"{n}\n{clock(a)} --> {clock(b)}\n{text}\n\n"
        for n, ((text, _, _), (a, b)) in enumerate(zip(rows, SCHEDULE, strict=True), 1)
    )
    with (
        av.open(str(path), mode="w") as dst,
        av.open(BytesIO(srt.encode()), mode="r", format="srt") as cues,
    ):
        video = dst.add_stream("mpeg4", rate=6)
        video.codec_context.width, video.codec_context.height, video.codec_context.pix_fmt = (
            96,
            64,
            "yuv420p",
        )
        subtitle = dst.add_stream_from_template(cues.streams.subtitles[0])
        for n in range(24):
            frame = av.VideoFrame.from_image(
                Image.new("RGB", (96, 64), "red" if n < 12 else "blue")
            )
            frame.pts = n
            for packet in video.encode(frame):
                dst.mux(packet)
        for packet in video.encode():
            dst.mux(packet)
        for packet in cues.demux():
            if packet.pts is not None:
                packet.stream = subtitle
                dst.mux(packet)


def _speech(corpus):
    import duckdb

    with corpus.open("rb") as f:
        if hashlib.file_digest(f, "sha256").hexdigest() != CORPUS:
            raise ValueError("Expected the 73-recording speech diagnostic in docs/enrich.md")
    with duckdb.connect() as db:
        data = db.execute(
            "SELECT audio.bytes,text FROM read_parquet(?) ORDER BY id", [str(corpus)]
        ).fetchall()
    if len(data) != 73 or any(audio[:4] != b"fLaC" or not text for audio, text in data):
        raise ValueError("Invalid speech rows")
    return data


def _exact_interval(rows, doc, seconds):
    """Require complete interval coverage, no gap and no extra time or source."""
    if not rows or any(h["document_id"] != doc for h in rows):
        return False
    start, end = seconds
    span = sorted((h["start"], h["end"]) for h in rows)
    if abs(start - span[0][0]) > 0.002:
        return False
    for a, b in span:
        if a > start + 0.002:
            return False
        start = max(start, b)
    return abs(start - end) <= 0.002


def _score(kb, docs, cases, channel, mode):
    durations = []
    top = covered = empty = word_timing = exact = truncated = wrong_source = 0
    normalized_top = normalized_negative = normalized_wrong_source = 0
    positives = sum(case.recording is not None for case in cases)
    for case in cases:
        if mode == "lexical":
            rows = kb.search(OWNER, case.phrase, mode=mode, limit=5, collection="training")
        else:
            response = locate_quotes(
                kb,
                OWNER,
                MomentQuoteRequest(
                    phrase=case.phrase,
                    collection="training",
                    channel=channel,
                    limit=5,
                    match="words" if mode == "words" else "literal",
                ),
            )
            rows = response["hits"]
            truncated += response["truncated"]
            for hit in rows:
                source = kb.evidence(OWNER, hit["evidence_id"])
                if not (
                    source["document_id"] == hit["document_id"]
                    and source["version"] == hit["version"]
                    and source["start"] <= hit["start"] < hit["end"] <= source["end"]
                    and hit["channel"] == channel
                    and (mode != "words" or isinstance(hit.get("normalized"), bool))
                ):
                    raise RuntimeError("Invalid quote citation")
        if case.recording is None:
            empty += not rows
            normalized_negative += any(h.get("normalized") for h in rows)
            continue
        doc = docs[case.recording]
        correct = [h for h in rows if h["document_id"] == doc]
        wrong_source += any(h["document_id"] != doc for h in rows)
        normalized_wrong_source += any(
            h.get("normalized") and h["document_id"] != doc for h in rows
        )
        covered += bool(correct)
        if rows and rows[0]["document_id"] == doc:
            top += 1
            durations.append(rows[0]["end"] - rows[0]["start"])
            word_timing += rows[0].get("precision") == "word"
            normalized_top += rows[0].get("normalized", False)
        if case.seconds:
            exact += _exact_interval(rows, doc, case.seconds)
    result = {
        "positives": positives,
        "negatives": len(cases) - positives,
        "correct_source_at_1": top,
        "correct_source_at_5": covered,
        "positive_sets_with_other_source": wrong_source,
        "negative_empty": empty,
        "median_first_correct_seconds": round(statistics.median(durations), 4)
        if durations
        else None,
        "truncated": truncated,
    }
    if channel == "subtitle":
        result["exact_source_and_interval"] = exact
    if mode in ("quote", "words") and channel == "speech":
        result["word_timing_at_correct_top1"] = word_timing
    if mode == "words":
        result["normalized_correct_source_at_1"] = normalized_top
        result["normalized_positives_with_other_source"] = normalized_wrong_source
        result["normalized_negatives_with_hit"] = normalized_negative
    return result


def run(corpus: Path | None = None, model: Path | None = None):
    if (model is None) != (corpus is None):
        raise ValueError("Speech evaluation requires both corpus and model")
    recordings = _speech(corpus) if corpus else []
    channel = "speech" if recordings else "subtitle"
    cases = _speech_cases([r[1] for r in recordings]) if recordings else _subtitle_cases()
    manifest = {
        "protocol": PROTOCOL,
        "corpus": CORPUS if recordings else {"subtitles": SUBTITLES, "milliseconds": SCHEDULE},
        "cases": [vars(case) for case in cases],
    }
    digest = _digest(manifest)
    if digest != CHECKSUMS[channel]:
        raise ValueError("Unexpected timed quote evaluation manifest")
    config = {
        "OMNIMIND_ENCODER": "local",
        "OMNIMIND_AUDIO_MODE": "off",
        "HF_HUB_OFFLINE": "1",
        "OMNIMIND_ASR_MODEL": str(model) if model else "",
        "OMNIMIND_ASR_LANGUAGE": "en",
    }
    clean = {k: v for k, v in os.environ.items() if not k.startswith("OMNIMIND_")}
    with (
        patch.dict(os.environ, {**clean, **config}, clear=True),
        tempfile.TemporaryDirectory() as folder,
        closing(KnowledgeBase(Path(folder) / "index")) as kb,
    ):
        docs = []
        for i, row in enumerate(recordings or SUBTITLES):
            if recordings:
                path = Path(folder) / f"{i:03}.flac"
                path.write_bytes(row[0])
            else:
                path = Path(folder) / f"{i:03}.mkv"
                _video(path, row)
            doc = kb.ingest(OWNER, path, "training", title="Recording")
            docs.append(doc["id"])
        return {
            "protocol": PROTOCOL,
            "omnimind": __version__,
            "channel": channel,
            "synthetic": not recordings,
            "recordings": len(docs),
            "encoder": kb.encoder.name,
            "enrichment": kb.enricher.name,
            "manifest_sha256": digest,
            "results": {
                mode: _score(kb, docs, cases, channel, mode)
                for mode in ("lexical", "quote", "words")
            },
        }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--speech-corpus", type=Path)
    parser.add_argument("--model", type=Path)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists():
        parser.error("Choose a new output path")
    if bool(args.speech_corpus) != bool(args.model):
        parser.error("Speech evaluation requires both --speech-corpus and --model")
    report = json.dumps(run(args.speech_corpus, args.model), indent=2, sort_keys=True)
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        with args.output.open("x", encoding="utf8", newline="\n") as f:
            f.write(report + "\n")
    else:
        print(report)


if __name__ == "__main__":
    main()
