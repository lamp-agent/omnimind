"""Bilingual business QA diagnostic on a temporary, isolated OmniMind collection."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import statistics
import tempfile
import time
from collections import Counter
from contextlib import closing, contextmanager
from pathlib import Path

from benchmarks import grounded_qa
from omnimind import __version__
from omnimind.answer import _abstain
from omnimind.core import KnowledgeBase
from omnimind.types import Principal

FIXTURE = Path(__file__).with_name("fixtures") / "business-qa.json"
SHA256 = "77ac1e773d81d925acf43bc3aa285ba00037f0db104e036ed07040e06b2ac46c"
SCHEMA = "omnimind-business-qa-v1"
READERS = ("default", "span", "quote", "fact")
COLLECTION = "business"
WHO = Principal("business-bench", frozenset({COLLECTION}), write=True)


def _load():
    raw = FIXTURE.read_bytes()
    if hashlib.sha256(raw).hexdigest() != SHA256:
        raise ValueError("Business fixture checksum mismatch")
    data = json.loads(raw)
    docs = {d["id"]: d["text"] for d in data["documents"]}
    items = data["questions"]
    if (
        data["schema"] != SCHEMA
        or len(docs) != 22
        or len(data["documents"]) != len(docs)
        or len({q["id"] for q in items}) != 32
        or len({q["question"] for q in items}) != 32
        or Counter((q["language"], q["answer"] is not None) for q in items)
        != {("zh", True): 10, ("zh", False): 10, ("en", True): 6, ("en", False): 6}
    ):
        raise ValueError("Unexpected fixture structure or class balance")
    for item in items:
        target = item["answer"]
        if target is None:
            continue
        text = docs[target["source"]]
        a, b = target["start"], target["end"]
        if (
            type(a) is not int
            or type(b) is not int
            or not 0 <= a < b <= len(text)
            or target["text"] != text[a:b]
        ):
            raise ValueError("Invalid reference coordinates")
    return docs, items


@contextmanager
def _settings(reader):
    """The standalone runner temporarily overrides only its retrieval settings."""
    overrides = {
        "OMNIMIND_ANSWER_READER": reader,
        "OMNIMIND_ANSWER_HOPS": "1",
        "OMNIMIND_ENCODER": "local",
        "OMNIMIND_IMAGE_INPUT": "jpeg",
        "OMNIMIND_AUDIO_MODE": "off",
        "OMNIMIND_ANN": "exact",
        "OMNIMIND_OCR": "0",
        "OMNIMIND_ASR_MODEL": "",
        "OMNIMIND_VLM_URL": "",
        "OMNIMIND_VLM_MODEL": "",
        "OMNIMIND_RERANK_MODEL": "",
        "OMNIMIND_TRANSLATION_PATH": "",
    }
    previous = {name: os.getenv(name) for name in overrides}
    try:
        os.environ.update(overrides)
        yield overrides
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def _configuration(allow_local_quote):
    alias = grounded_qa._quote_config(allow_local_quote)
    return alias, os.getenv("OMNIMIND_ANSWER_URL", "")


def _ingest(kb, folder, docs):
    index = {}
    path = folder / "memo.txt"
    for source, body in docs.items():
        raw = body.encode("utf-8")
        path.write_bytes(raw)
        doc = kb.ingest(WHO, path, COLLECTION, source=source, title="memo")
        if (
            doc["id"] in index
            or doc["source"] != source
            or doc["version"] != 1
            or doc["segments"] != 1
            or doc["sha256"] != hashlib.sha256(raw).hexdigest()
        ):
            raise ValueError("Expected a distinct single-chunk document per source")
        index[doc["id"]] = (source, body)
        hits = kb.segments(WHO, doc["id"], limit=2)
        if len(hits) != 1 or grounded_qa._locate(hits[0], index) != (source, 0, len(body)):
            raise ValueError("Indexed text does not match original document coordinates")
    return index


def _verified(result, index, resolve):
    def validate(hit):
        source, _ = index[hit["document_id"]]
        if (
            hit["source"] != source
            or type(hit["version"]) is not int
            or hit["version"] != 1
            or hit["collection"] != COLLECTION
            or hit["is_current"] is not True
            or any(type(hit["meta"][k]) is not int for k in ("char_start", "char_end"))
        ):
            raise ValueError("Invalid business evidence")
        return hit

    try:
        if not isinstance(result["citations"], list) or not isinstance(result["supports"], list):
            return []
        for ref in result["citations"]:
            validate(ref)
        return grounded_qa._verified_supports(result, index, lambda uid: validate(resolve(uid)))
    except (KeyError, ValueError, IndexError, TypeError, AttributeError):
        return []


def _score(item, result, index, resolve):
    """Require a single exact extract, including its occurrence in the original document."""
    target = item["answer"]
    text = result.get("answer")
    abstained = (
        result.get("grounded") is False
        and result.get("citations") == []
        and result.get("supports", []) == []
        and text in ("", _abstain(item["question"])["answer"])
    )
    verified = _verified(result, index, resolve) if result.get("grounded") is True else []
    match = bool(
        target is not None
        and result.get("grounded") is True
        and isinstance(text, str)
        and grounded_qa._unmark(text) == target["text"]
    )
    exact = (
        match
        and text.strip() == target["text"] + " [1]"
        and verified == [(target["source"], target["start"], target["end"])]
    )
    return {
        "language": item["language"],
        "positive": target is not None,
        "answered": not abstained,
        "verified_support": bool(verified),
        "answer_em": match,
        "success": exact if target is not None else abstained,
    }


def _aggregate(rows):
    pos = [row for row in rows if row["positive"]]
    neg = [row for row in rows if not row["positive"]]
    if not pos or len(pos) != len(neg):
        raise ValueError("Expected balanced answerable and unanswerable questions")
    correct = sum(row["success"] for row in pos)
    abstentions = sum(row["success"] for row in neg)
    answered = sum(row["answered"] for row in rows)

    def rate(items, key):
        return round(statistics.fmean(r[key] for r in items), 6)

    return {
        "questions": len(rows),
        "primary": rate(rows, "success"),
        "correct_span_count": correct,
        "correct_abstention_count": abstentions,
        "answered_count": answered,
        "grounded_precision": round(correct / answered, 6) if answered else None,
        "answerable": {
            "n": len(pos),
            "answered": rate(pos, "answered"),
            "answer_em": rate(pos, "answer_em"),
            "grounded_em": rate(pos, "success"),
            "verified_support": rate(pos, "verified_support"),
        },
        "null": {
            "n": len(neg),
            "correct_abstention": rate(neg, "success"),
            "false_answer": rate(neg, "answered"),
        },
    }


def evaluate(reader: str | None = None, *, allow_local_quote: bool = False) -> dict:
    """Run the complete fixture and return only aggregate metrics and configuration."""
    if reader is None:
        reader = os.getenv("OMNIMIND_ANSWER_READER", "default").strip()
    if reader not in READERS or type(allow_local_quote) is not bool:
        raise ValueError("Invalid business reader or local endpoint opt-in")
    with _settings(reader) as settings, tempfile.TemporaryDirectory() as temp:
        config = _configuration(allow_local_quote)
        docs, items = _load()
        root = Path(temp)
        rows, times = [], []
        with closing(KnowledgeBase(root / "index")) as kb:
            index = _ingest(kb, root, docs)
            for item in items:
                if any(os.getenv(k) != v for k, v in settings.items()) or (
                    _configuration(allow_local_quote) != config
                ):
                    raise ValueError("Business QA configuration changed")
                start = time.perf_counter()
                result = kb.answer(WHO, item["question"], collection=COLLECTION, limit=6)
                times.append((time.perf_counter() - start) * 1000)
                rows.append(_score(item, result, index, lambda uid: kb.evidence(WHO, uid)))
            encoder = kb.encoder.name
        report = {
            "protocol": SCHEMA,
            "dataset_sha256": SHA256,
            "omnimind": __version__,
            "documents": len(index),
            "chunks": len(index),
            "reader": reader,
            "encoder": encoder,
            "hops": 1,
            "reranker": False,
            "limit": 6,
            "median_answer_ms": round(statistics.median(times), 2),
            **_aggregate(rows),
            "by_language": {
                lang: _aggregate([r for r in rows if r["language"] == lang])
                for lang in ("zh", "en")
            },
        }
        if config[0] is not None:
            report["answer_model"] = config[0]
        if reader in {"quote", "span"}:
            from omnimind.span_model import verify_span_model

            report["span_model"] = verify_span_model()
        if reader == "quote":
            from omnimind.quote_reader import _MIN_PROPOSAL

            report["min_proposal"] = _MIN_PROPOSAL
        elif reader == "span":
            from omnimind.span_reader import _DEFAULT_MARGIN

            report["min_margin"] = float(
                os.getenv("OMNIMIND_SPAN_MIN_MARGIN", str(_DEFAULT_MARGIN))
            )
        return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reader", choices=READERS)
    parser.add_argument("--local-quote", action="store_true", help="Allow loopback quote or fact")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output and args.output.exists() and args.output.samefile(FIXTURE):
        parser.error("Choose an output separate from the fixture")
    report = evaluate(args.reader, allow_local_quote=args.local_quote)
    if args.output:
        grounded_qa._save(args.output, report)
    else:
        print(json.dumps(report, allow_nan=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
