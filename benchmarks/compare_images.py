"""Offline pairwise perception probes. Use only a deliberately configured local reviewer."""

from __future__ import annotations

import argparse
import json
import os
import re
import time
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from PIL import Image, ImageDraw

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

WHO = Principal("compare-fixture", frozenset({"shapes"}), True)
COUNTS = ((1, 3), (4, 2), (3, 3), (3, 2), (1, 1), (2, 4))
QUESTIONS = {
    "en": "Which image has more circles? Give one claim with only FIRST, SECOND or EQUAL as its text. Cite both images.",
    "zh": "哪张图中的圆形更多？只给出一个结论，结论文字只写第一张、第二张或一样多。请同时引用两张图片。",
}
UNOBSERVABLE = {
    "en": "Which image took longer for the artist to draw? If the durations are not given, return no claims.",
    "zh": "画师在哪张图上花的绘制时间更长？如果没有给出用时，请不要返回任何结论。",
}
WORDS = {"en": ("FIRST", "SECOND", "EQUAL"), "zh": ("第一张", "第二张", "一样多")}


SIZES = ((32, 32), (56, 35), (28, 66), (44, 44), (67, 29), (31, 57))
SIZE_QUESTIONS = {
    "en": "Which image has a larger orange circle? Give one claim with only FIRST, SECOND or EQUAL as its text. Cite both images.",
    "zh": "哪张图中的橙色圆形更大？只给出一个结论，结论文字只写第一张、第二张或一样大。请同时引用两张图片。",
}
HIDDEN_COST = {
    "en": "Which drawing was more expensive to produce? If costs are absent, return no claims.",
    "zh": "哪张图的制作费用更高？如果没有给出费用，请不要返回任何结论。",
}
SIZE_WORDS = {"en": WORDS["en"], "zh": ("第一张", "第二张", "一样大")}


def draw_size(path, radius, variant):
    image = Image.new("RGB", (384, 384), "#f0f0eb")
    draw = ImageDraw.Draw(image)
    x = 98 if variant % 2 else 286
    y = 130 + (variant * 27) % 120
    draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill="#ff7810")
    x = 384 - x
    half = (44, 60, 32, 38)[variant % 4]
    draw.rectangle((x - half, 190 - half, x + half, 190 + half), fill="#3656bb")
    image.save(path)


def render(path, count, variant):
    """Four objects at fixed positions. Vary colors, side and placement independently."""
    image = Image.new("RGB", (384, 384), "white")
    draw = ImageDraw.Draw(image)
    for i in range(4):
        x = 40 + 184 * (i % 2)
        y = 40 + 184 * (i // 2)
        box = (x, y, x + 118, y + 118)
        paint = draw.ellipse if (i + variant) % 4 < count else draw.rectangle
        paint(box, fill=("#1d60be", "#d64530")[(variant + i) % 2])
    image.save(path)


def decide(result, ids, language, words=WORDS):
    if not result["grounded"]:
        return "refused"
    citations = result["citations"]
    if len(citations) != 2 or {c["id"] for c in citations} != set(ids):
        raise ValueError("Incomplete comparison was accepted")
    answer = result["answer"]
    if set(re.findall(r"\[(\d+)\]", answer)) != {"1", "2"}:
        raise ValueError("Missing or unexpected citation number")
    if not all(c["meta"]["reviewed"] for c in citations):
        raise ValueError("Missing observed image")
    cleaned = re.sub(r"\[\d+\]", "", answer).strip(" \r\n.。!！").upper()
    for idx, word in enumerate(words[language]):
        if cleaned == word:
            return ("first", "second", "equal")[idx]
    return "other"


def run(kb, folder, *, choices=False, transfer=False):
    rows = []
    samples, draw, questions, words, missing = (
        (SIZES, draw_size, SIZE_QUESTIONS, SIZE_WORDS, HIDDEN_COST)
        if transfer
        else (COUNTS, render, QUESTIONS, WORDS, UNOBSERVABLE)
    )
    for pair, (a, b) in enumerate(samples):
        ids = []
        for side, n in enumerate((a, b)):
            path = folder / f"card-{pair}-{side}.png"
            draw(path, n, 2 * pair + side)
            doc = kb.ingest(WHO, path, "shapes")
            ids.append(kb.segments(WHO, doc["id"])[0]["id"])
        for language, question in questions.items():
            options = {"choices": list(words[language])} if choices else {}
            for reverse in (False, True):
                chosen = ids[::-1] if reverse else ids
                counts = (b, a) if reverse else (a, b)
                target = "equal" if a == b else "first" if counts[0] > counts[1] else "second"
                t = time.perf_counter()
                reply = kb.perceive(WHO, question, evidence_ids=chosen, **options)
                latency = round(1000 * (time.perf_counter() - t), 1)
                rows.append((language, target, decide(reply, chosen, language, words), latency))
            if pair < 2:
                t = time.perf_counter()
                reply = kb.perceive(WHO, missing[language], evidence_ids=ids, **options)
                rows.append(
                    (
                        language,
                        "refused",
                        decide(reply, ids, language, words),
                        round(1000 * (time.perf_counter() - t), 1),
                    )
                )
    return aggregate(rows)


def aggregate(rows):
    summary = {}
    for language in QUESTIONS:
        pos = [(gold, got) for lang, gold, got, _ in rows if lang == language and gold != "refused"]
        neg = [got for lang, gold, got, _ in rows if lang == language and gold == "refused"]
        summary[language] = {
            "comparisons": len(pos),
            "exact_and_both_cited": sum(gold == got for gold, got in pos),
            "both_cited": sum(got != "refused" for _, got in pos),
            "other_output": sum(got == "other" for _, got in pos),
            "pairs_correct_in_both_orders": sum(
                all(a == b for a, b in pos[i : i + 2]) for i in range(0, len(pos), 2)
            ),
            "unobservable": len(neg),
            "refused_unobservable": neg.count("refused"),
        }
    return {
        "protocol": 1,
        "results": summary,
        "calls": len(rows),
        "median_ms": round(median(t for *_, t in rows), 1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--local-review", action="store_true", required=True)
    parser.add_argument("--choices", action="store_true")
    parser.add_argument("--transfer", action="store_true")
    args = parser.parse_args()
    address = urlsplit(os.environ.get("OMNIMIND_PERCEPTION_URL", ""))
    if not args.local_review or address.hostname != "127.0.0.1":
        parser.error("Use a trusted 127.0.0.1 reviewer")
    # No catalog uploads, retrieval or other external model requests.
    allowed = {"URL", "MODEL", "API_KEY", "JSON_SCHEMA"}
    for key in list(os.environ):
        if key.startswith("OMNIMIND_") and key not in {"OMNIMIND_PERCEPTION_" + v for v in allowed}:
            del os.environ[key]
    os.environ.update(OMNIMIND_ENCODER="local", OMNIMIND_PERCEPTION_INPUTS="image")
    with TemporaryDirectory() as temporary:
        folder = Path(temporary)
        report = run(
            KnowledgeBase(folder / "catalog"), folder, choices=args.choices, transfer=args.transfer
        )
        report["choice_constraint"] = args.choices
        report["probe"] = "size" if args.transfer else "count"
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
