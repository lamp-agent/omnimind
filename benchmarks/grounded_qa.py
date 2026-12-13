"""End-to-end, fixed-corpus Natural Questions retrieval, span, citation and abstention test."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import random
import re
import statistics
import sys
import time
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Callable
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from omnimind.core import KnowledgeBase
from omnimind.types import Principal

SHARD = "validation-00000-of-00007.parquet"
SHA256 = "348fb27f787e68e1c6389d0fdc3453a41fc66321ec30a2f3c451f1ef82d07c20"
SHARD_B = "validation-00001-of-00007.parquet"
SHA256_B = "5be65bc20b859c5ca6041043507fbc8f34224192a70e5e767dcb2876f04468a4"
SHARD_C = "validation-00002-of-00007.parquet"
SHA256_C = "d639409b817ceceacf3b2538fed27065ff296793c158707e9e07f3ab2f737a9d"
PANEL = {"dev": 25, "test": 175}  # per answerability class
COLLECTION = "benchmark"
WHO = Principal("nq-bench", frozenset({COLLECTION}), True)
_TAG = re.compile(rb"<[^>]*>")
_SPLIT = re.compile(r"<\s*/?(?:p|li|tr|h[1-6]|table|br|ul|ol)\b", re.I)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _canonical(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def _dump(data) -> str:
    return json.dumps(data, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _save(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )


def annotations(a: dict):
    """Return accepted token/byte offsets, [] for unanimous null, None for excluded questions."""
    short, long, yes = a["short_answers"], a["long_answer"], a["yes_no_answer"]
    if not len(short) == len(long) == len(yes) == 5 or any(i != -1 for i in yes):
        return None
    if all(item["start_token"] == -1 for item in long) and all(not s["start_token"] for s in short):
        return []
    votes = Counter()
    for s in short:
        if len(s["start_token"]) == 1:
            votes[
                tuple(s[k][0] for k in ("start_token", "end_token", "start_byte", "end_byte"))
            ] += 1
    return sorted(span for span, vote in votes.items() if vote >= 2) or None


def render(document: dict, spans: list[tuple[int, ...]]) -> tuple[str, list[dict]]:
    """Preserve visible NQ tokens and build offsets in an explicitly defined text rendering."""
    d = document["tokens"]
    html = document["html"].encode()
    parts = []
    positions = {}
    size, last = 0, 0
    pending = ""
    for index, (token, markup, lo, hi) in enumerate(
        zip(d["token"], d["is_html"], d["start_byte"], d["end_byte"], strict=True)
    ):
        if markup:
            pending = "\n" if _SPLIT.match(token) or pending == "\n" else " "
            continue
        if size:
            space = pending or (" " if lo > last and _TAG.sub(b"", html[last:lo]) else "")
            parts.append(space)
            size += len(space)
        parts.append(token)
        positions[index] = (size, size + len(token))
        size += len(token)
        last, pending = hi, ""
    body = "".join(parts)
    gold = []
    for i, j, lo, hi in spans:
        if not 0 <= i < j <= len(d["token"]) or any(d["is_html"][i:j]):
            continue
        if (d["start_byte"][i], d["end_byte"][j - 1]) != (lo, hi):
            continue
        start, end = positions[i][0], positions[j - 1][1]
        if start < end and body[start:end].strip():
            gold.append(
                {
                    "start": start,
                    "end": end,
                    "text": body[start:end],
                    "nq_tokens": [i, j],
                    "nq_html_bytes": [lo, hi],
                }
            )
    return body, gold


def _manifest(docs, panels):
    return {
        "corpus": _sha(_dump(sorted(docs))),
        "panels": {k: _sha(_dump(v)) for k, v in panels.items()},
    }


def _page(url: str) -> str:
    parsed = urlsplit(url)
    title = parse_qs(parsed.query).get("title", [unquote(parsed.path.rsplit("/", 1)[-1])])[0]
    return _canonical(title.replace("_", " "))


def _select(source: Path, expected: str, excluded: set[tuple[str, str]]):
    import pyarrow.parquet as pq

    with source.open("rb") as fp:
        if hashlib.file_digest(fp, "sha256").hexdigest() != expected:
            raise ValueError("Wrong Natural Questions shard")
    parquet = pq.ParquetFile(source)
    items = []
    for batch in parquet.iter_batches(
        batch_size=32,
        columns=["id", "question.text", "document.title", "document.url", "annotations"],
    ):
        for raw in batch.to_pylist():
            spans = annotations(raw["annotations"])
            if spans is not None:
                items.append(
                    (
                        _sha("nq-v1/" + raw["id"]),
                        raw["id"],
                        _canonical(raw["document"]["title"]),
                        raw["question"]["text"].strip(),
                        spans,
                        _page(raw["document"]["url"]),
                    )
                )
    # Choose unique titles/questions before reading any passage. A small reserve
    # handles token offsets which cannot be mapped to contiguous visible text.
    used_pages, used_questions = set(), set()
    take = Counter()
    wanted = {}
    identities = {}
    for key, qid, page, text, spans, url_title in sorted(items):
        label = bool(spans)
        identities[key] = {("page", page), ("page", url_title), ("question", _canonical(text))}
        if (
            page in used_pages
            or _canonical(text) in used_questions
            or identities[key] & excluded
            or take[label] >= sum(PANEL.values()) + 25
        ):
            continue
        used_pages.add(page)
        used_questions.add(_canonical(text))
        take[label] += 1
        wanted[qid] = (key, text, spans)
    pool = defaultdict(list)
    for batch in parquet.iter_batches(batch_size=8, columns=["id", "document"]):
        for pos, qid in enumerate(batch.column(0).to_pylist()):
            if qid not in wanted:
                continue
            key, text, spans = wanted[qid]
            body, gold = render(batch.column(1)[pos].as_py(), spans)
            if (spans and not gold) or not body:
                continue
            pool[bool(gold)].append((key, body, text, gold))
    docs = {}
    splits = defaultdict(list)
    for label in (True, False):
        candidates = iter(sorted(pool[label]))
        for split, n in PANEL.items():
            for _ in range(n):
                for key, body, text, gold in candidates:
                    digest = _sha(body)
                    if digest in docs or ("body", _sha(_canonical(body))) in excluded:
                        continue
                    docs[digest] = body
                    splits[split].append(
                        {"key": key, "question": text, "document": digest, "answers": gold}
                    )
                    break
                else:
                    raise ValueError("Insufficient disjoint questions")
    selected = {("body", _sha(_canonical(body))) for body in docs.values()}
    for rows in splits.values():
        for row in rows:
            selected.update(identities[row["key"]])
    return docs, {k: sorted(v, key=lambda row: row["key"]) for k, v in splits.items()}, selected


def select(
    source: Path,
    *,
    panel: str = "A",
    source_a: Path | None = None,
    source_b: Path | None = None,
):
    if panel == "A":
        docs, panels, _ = _select(source, SHA256, set())
        return docs, panels
    if panel not in {"B", "C"}:
        raise ValueError("Choose panel A, B or C")

    a_docs, a_panels, excluded = _select(source_a or source.with_name(SHARD), SHA256, set())
    if _manifest(a_docs, a_panels) != PIN:
        raise ValueError("Panel A exclusion set changed")
    b_source = source if panel == "B" else source_b or source.with_name(SHARD_B)
    b_docs, b_panels, b_keys = _select(b_source, SHA256_B, excluded)
    if b_keys & excluded or b_docs.keys() & a_docs.keys():
        raise ValueError("Cross-panel overlap")
    if panel == "B":
        return b_docs, b_panels
    if _manifest(b_docs, b_panels) != PIN_B:
        raise ValueError("Panel B exclusion set changed")

    # C follows the same selection rule as B, with both earlier panels excluded.
    excluded = excluded | b_keys
    docs, panels, keys = _select(source, SHA256_C, excluded)
    earlier_ids = {
        r["key"] for splits in (a_panels, b_panels) for rows in splits.values() for r in rows
    }
    if (
        keys & excluded
        or docs.keys() & (a_docs.keys() | b_docs.keys())
        or any(r["key"] in earlier_ids for rows in panels.values() for r in rows)
    ):
        raise ValueError("Cross-panel overlap")
    return docs, panels


def prepare(
    source: Path,
    work: Path,
    split: str | None = "dev",
    *,
    panel: str = "A",
    source_a: Path | None = None,
    source_b: Path | None = None,
):
    docs, panels = select(source, panel=panel, source_a=source_a, source_b=source_b)
    manifest = _manifest(docs, panels)
    if manifest != _pin(panel):
        raise ValueError("Source rendering, candidate set or question selection changed")
    previous = work / "manifest.json"
    if previous.exists() and json.loads(previous.read_text(encoding="utf-8")) != manifest:
        raise ValueError("Use a separate work directory per panel")
    folder = work / "corpus"
    folder.mkdir(parents=True, exist_ok=True)
    for key, text in sorted(docs.items()):
        (folder / (key + ".txt")).write_bytes(text.encode())
    if split is not None and panel == "A":
        _save(work / (split + ".json"), panels[split])
    _save(work / "manifest.json", manifest)
    print(manifest, flush=True)
    print("docs", len(docs), "characters", sum(map(len, docs.values())), flush=True)


PIN = {
    "corpus": "a54b29746427791d2595ea55eb885a44bc655dc00b48cbd4b9d6050785ac5d64",
    "panels": {
        "dev": "9ba81d7b29b44d5953e05566161967afeb68e89eaf925853d1f13e97af975c4c",
        "test": "417b47c3c7fb68c8271b4d0c55f048b36e19e0b6a6120a5f35f156b17d411cc3",
    },
}
PIN_B = {
    "corpus": "5dc0f11922ea02da1441544d943d5cdb084896445865f845dd890d6ca7025149",
    "panels": {
        "dev": "58f3f3bcafbae16abf019b72aca1a9f3f01cb388e0346884dd91421ddbf353b5",
        "test": "fb64f867e784f74d270ae07d6a42ec0878bba4748ad70880c88c1ac7b9981de8",
    },
}


PIN_C = {
    "corpus": "2ed17dfc1251d13aa16a00a52252f3b6b9d93b961bd5e23934f7127c766db172",
    "panels": {
        "dev": "0b1fd535cf353dfb08bf38a58252615b7d5356c0acdbad13cac2ab30121ddb38",
        "test": "f4cc42ed81f26c14d44ed6e0f63eaa692e7bbdf18fa1d048d2b994ac2cdce75a",
    },
}


def _pin(panel: str) -> dict:
    if panel not in {"A", "B", "C"}:
        raise ValueError("Choose panel A, B or C")
    return {"A": PIN, "B": PIN_B, "C": PIN_C}[panel]


class ObservedKB(KnowledgeBase):
    """Observe the first real retrieval inside kb.answer without running a gold-aware query."""

    first_hits = None

    def search(self, *args, **kwargs):
        hits = super().search(*args, **kwargs)
        if self.first_hits is None:
            self.first_hits = list(hits)
        return hits


def build_index(work: Path, root: Path, *, panel: str = "A"):
    pin = _pin(panel)
    files = sorted((work / "corpus").glob("*.txt"))
    if _sha(_dump([p.stem for p in files])) != pin["corpus"]:
        raise ValueError("Wrong corpus")
    marker = root / ".nq-benchmark"
    if root.exists():
        if not marker.is_file() or marker.read_text() != pin["corpus"]:
            raise ValueError("Use an empty, dedicated benchmark index")
    else:
        root.mkdir(parents=True)
        marker.write_text(pin["corpus"])
    kb = ObservedKB(root)
    cached = {doc["source"]: doc for doc in kb.documents(WHO, COLLECTION)}
    if cached.keys() - {p.name for p in files}:
        raise ValueError("Unexpected documents in benchmark")
    index = {}
    segments = 0
    with kb.connection():
        for i, path in enumerate(files, 1):
            raw = path.read_bytes()
            if hashlib.sha256(raw).hexdigest() != path.stem:
                raise ValueError("Source changed")
            doc = cached.get(path.name) or kb.ingest(
                WHO, path, COLLECTION, source=path.name, title=path.name
            )
            if doc["sha256"] != path.stem or doc["title"] != path.name or doc["id"] in index:
                raise ValueError("Changed, merged or mislabeled source")
            index[doc["id"]] = (path.stem, raw.decode("utf-8"))
            segments += doc["segments"]
            if i % 50 == 0:
                print("Indexed", i, "documents,", segments, "chunks", file=sys.stderr, flush=True)
    return kb, index, segments


_MARKERS = re.compile(r"(?:\s*\[\d+\])+\s*$")
_TOKEN = re.compile(r"\w+|[^\w\s]", re.UNICODE)


def _unmark(answer: str) -> str:
    return "\n".join(_MARKERS.sub("", line) for line in answer.splitlines()).strip()


def token_f1(prediction: str, reference: str) -> float:
    left = Counter(_TOKEN.findall(_canonical(prediction)))
    right = Counter(_TOKEN.findall(_canonical(reference)))
    return 2 * (left & right).total() / max(1, left.total() + right.total())


def _contains(prediction: str, reference: str) -> bool:
    tokens = _TOKEN.findall(_canonical(prediction))
    answer = _TOKEN.findall(_canonical(reference))
    return bool(answer) and any(
        tokens[i : i + len(answer)] == answer for i in range(len(tokens) - len(answer) + 1)
    )


def _locate(hit: dict, index: dict) -> tuple[str, int, int]:
    digest, body = index[hit["document_id"]]
    lo, hi = hit["meta"]["char_start"], hit["meta"]["char_end"]
    if not 0 <= lo < hi <= len(body) or hit["text"] != body[lo:hi]:
        raise ValueError("Inconsistent indexed text coordinates")
    return digest, lo, hi


def _verified_supports(result: dict, index: dict, resolve) -> list[tuple[str, int, int]]:
    """Reject broken IDs, swapped evidence, stale offsets and partial citation markers."""
    refs = result.get("citations", [])
    markers = {
        int(n)
        for line in result["answer"].splitlines()
        if (match := _MARKERS.search(line))
        for n in re.findall(r"\[(\d+)\]", match.group())
    }
    if not refs or markers != set(range(1, len(refs) + 1)):
        return []
    locations = []
    for ref in refs:
        actual = resolve(ref["id"])
        if any(
            actual[k] != ref[k] for k in ("id", "document_id", "version", "text", "source", "meta")
        ):
            return []
        locations.append(_locate(actual, index))
    anchored = set()
    verified = []
    for s in result.get("supports", []):
        i, a, b = s["citation"], s["start"], s["end"]
        if any(type(v) is not int for v in (i, a, b)) or not 1 <= i <= len(refs):
            return []
        text = refs[i - 1]["text"]
        if not 0 <= a < b <= len(text) or s["quote"] != text[a:b]:
            return []
        doc, lo, _ = locations[i - 1]
        verified.append((doc, lo + a, lo + b))
        anchored.add(i)
    return verified if anchored == markers else []


def score(item: dict, hits: list[dict], result: dict, index: dict, resolve) -> dict:
    answers = item["answers"]
    answered = bool(result["grounded"])
    abstained = not answered and not result["citations"] and not result.get("supports")
    supports = _verified_supports(result, index, resolve) if answered else []
    common = {"answered": int(answered), "verified_support": int(bool(supports))}
    if not answers:
        return {
            **common,
            "false_answer": int(answered),
            "correct_abstention": int(abstained),
            "success": int(abstained),
        }
    source = item["document"]
    prediction = _unmark(result["answer"]) if answered else ""
    match = [a for a in answers if _canonical(prediction) == _canonical(a["text"])]

    def covers(location):
        doc, lo, hi = location
        return doc == source and any(lo <= a["start"] and hi >= a["end"] for a in answers)

    ranked = [_locate(h, index) for h in hits[:10]]
    span_rank = next((r for r, loc in enumerate(ranked, 1) if covers(loc)), 0)
    exact = any((source, a["start"], a["end"]) in supports for a in match)
    cited = [_locate(c, index) for c in result["citations"]] if supports else []
    contained = [a for a in answers if _contains(prediction, a["text"])]
    broad = any(
        doc == source and lo <= a["start"] and hi >= a["end"]
        for a in contained
        for doc, lo, hi in cited
    )
    return {
        **common,
        "doc_hit@1": int(bool(ranked) and ranked[0][0] == source),
        "doc_hit@10": int(any(d == source for d, _, _ in ranked)),
        "span_hit@1": int(span_rank == 1),
        "span_hit@5": int(0 < span_rank <= 5),
        "span_hit@10": int(bool(span_rank)),
        "span_mrr@10": 1 / span_rank if span_rank else 0.0,
        "answer_em": int(bool(match)),
        "wrong_answer": int(answered and not match),
        "answered_without_grounded_em": int(answered and not exact),
        "answer_contains_gold": int(bool(contained)),
        "citation_covers_gold": int(any(covers(loc) for loc in cited)),
        "contains_with_gold_citation": int(broad),
        "token_f1": max(token_f1(prediction, a["text"]) for a in answers),
        "support_covers_gold": int(any(covers(loc) for loc in supports)),
        "grounded_em": int(exact),
        "success": int(exact),
    }


def _mean(rows):
    return {key: round(statistics.fmean(row[key] for row in rows), 6) for key in rows[0]}


def aggregate(positive: list[dict], negative: list[dict]) -> dict:
    """The two panels are equally weighted. Resample pages within each class."""
    if not positive or len(positive) != len(negative):
        raise ValueError("Expected balanced nonempty panels")
    n = len(positive)
    rng = random.Random(42)
    pos = [item["success"] for item in positive]
    neg = [item["success"] for item in negative]
    samples = sorted(
        (sum(rng.choices(pos, k=n)) + sum(rng.choices(neg, k=n))) / (2 * n) for _ in range(10_000)
    )
    answers = sum(item["answered"] for item in positive + negative)
    return {
        "answerable": {"n": n, **_mean(positive)},
        "null": {"n": n, **_mean(negative)},
        "primary": round((sum(pos) + sum(neg)) / (2 * n), 6),
        "primary_bootstrap": {
            "samples": 10_000,
            "seed": 42,
            "low": round(samples[250], 6),
            "high": round(samples[9750], 6),
        },
        "grounded_precision": round(sum(pos) / answers, 6) if answers else None,
        "answered_count": answers,
        "correct_span_count": sum(pos),
        "correct_abstention_count": sum(neg),
    }


def _quote_config(allow_local_quote: bool) -> str | None:
    """The production transport disables redirects and environment proxies."""
    reader = os.getenv("OMNIMIND_ANSWER_READER", "default").strip()
    url = os.getenv("OMNIMIND_ANSWER_URL", "")
    if not allow_local_quote:
        if reader in {"quote", "fact"} or url:
            raise ValueError(
                "Only explicitly enabled local quote and fact readers may use an endpoint"
            )
        return None
    match = re.fullmatch(r"http://127\.0\.0\.1:([1-9][0-9]{0,4})/v1/chat/completions", url)
    if reader not in {"quote", "fact"} or not match or int(match[1]) > 65535:
        raise ValueError(
            "Expected a local quote or fact reader and the exact loopback chat endpoint"
        )
    model = os.getenv("OMNIMIND_ANSWER_MODEL", "")
    if (
        not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,95}", model)
        or model.startswith(("sk-", "hf_"))
        or model == os.getenv("OMNIMIND_ANSWER_API_KEY")
    ):
        raise ValueError("Use a short public model alias")
    return model


def evaluate(
    work: Path,
    root: Path,
    split: str,
    private_trace: Path | None = None,
    allow_local_quote: bool = False,
    *,
    panel: str = "A",
    source: Path | None = None,
    source_a: Path | None = None,
    source_b: Path | None = None,
    _on_outcome: Callable[[bool, int], None] | None = None,
):
    pin = _pin(panel)
    if (split != "dev" or panel != "A") and private_trace is not None:
        raise ValueError("Local traces are limited to panel A development")
    if os.getenv("OMNIMIND_AUDIO_MODE", "off") != "off":
        raise ValueError("Use offline text models only")
    alias = _quote_config(allow_local_quote)
    reader = os.getenv("OMNIMIND_ANSWER_READER", "default").strip()
    if panel in {"B", "C"}:
        # Keep B and C questions in memory only. Do not emit gold or excerpts.
        _, sets = select(
            source or work / (SHARD_C if panel == "C" else SHARD_B),
            panel=panel,
            source_a=source_a or work.parent / "grounded-qa" / SHARD,
            source_b=source_b or work.parent / "grounded-qa-b" / SHARD_B,
        )
        items = sets[split]
    else:
        items = json.loads((work / (split + ".json")).read_text(encoding="utf-8"))
    if _sha(_dump(items)) != pin["panels"][split]:
        raise ValueError("Wrong evaluation panel")
    kb, index, n = build_index(work, root, panel=panel)
    positive = []
    negative = []
    trace = []
    durations = []
    for i, item in enumerate(items, 1):
        if (
            _quote_config(allow_local_quote) != alias
            or os.getenv("OMNIMIND_ANSWER_READER", "default").strip() != reader
        ):
            raise ValueError("Model configuration changed during evaluation")
        kb.first_hits = None
        started = time.perf_counter()
        answer = kb.answer(WHO, item["question"], collection=COLLECTION, limit=6)
        durations.append((time.perf_counter() - started) * 1000)
        if kb.first_hits is None:
            raise ValueError("Missing retrieval stage")
        metrics = score(item, kb.first_hits, answer, index, lambda uid: kb.evidence(WHO, uid))
        (positive if item["answers"] else negative).append(metrics)
        if _on_outcome is not None:
            # Only two bits for the in-memory paired analysis. No query or document identifiers.
            _on_outcome(bool(item["answers"]), metrics["success"])
        if private_trace:
            trace.append(
                {
                    "key": item["key"],
                    "scores": metrics,
                    "result": answer,
                    "hits": kb.first_hits[:10],
                }
            )
        if i % 25 == 0:
            print("Evaluated", i, "of", len(items), file=sys.stderr, flush=True)
    if private_trace:
        _save(private_trace, trace)
    report = {
        "protocol": 1,
        "dataset_sha256": {"A": SHA256, "B": SHA256_B, "C": SHA256_C}[panel],
        "corpus_sha256": pin["corpus"],
        "split": split,
        "questions_sha256": pin["panels"][split],
        "documents": len(index),
        "chunks": n,
        "questions": len(items),
        "encoder": kb.encoder.name,
        "reader": reader,
        "reranker": bool(os.getenv("OMNIMIND_RERANK_MODEL")),
        "hops": int(os.getenv("OMNIMIND_ANSWER_HOPS", "1")),
        **aggregate(positive, negative),
        "cache_mb": int(os.getenv("OMNIMIND_CACHE_MB", "64")),
        "median_answer_ms": round(statistics.median(durations), 2),
    }
    if panel in {"B", "C"}:
        report.update(panel=panel, excluded_panel_a_sha256=PIN["corpus"])
    if panel == "C":
        report["excluded_panel_b_sha256"] = PIN_B["corpus"]
    if alias is not None:
        report["answer_model"] = alias
    if reader == "quote":
        from omnimind.quote_reader import _MIN_PROPOSAL
        from omnimind.span_model import verify_span_model

        report["span_model"] = verify_span_model()
        report["min_proposal"] = _MIN_PROPOSAL
    if reader == "span":
        from omnimind.span_model import verify_span_model
        from omnimind.span_reader import _DEFAULT_MARGIN

        report["span_model"] = verify_span_model()
        report["min_margin"] = float(os.getenv("OMNIMIND_SPAN_MIN_MARGIN", str(_DEFAULT_MARGIN)))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel", choices=["A", "B", "C"], default="A")
    parser.add_argument("--work", type=Path)
    parser.add_argument("--data", type=Path, help="Original local Parquet shard")
    parser.add_argument("--source-a", type=Path, help="Panel A source for cross-panel exclusions")
    parser.add_argument("--source-b", type=Path, help="Panel B source for panel C exclusions")
    parser.add_argument("--split", choices=PANEL, default="dev")
    parser.add_argument("--index-dir", type=Path)
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--prepare", action="store_true")
    action.add_argument(
        "--index-only", action="store_true", help="Prepare and index without asking any questions"
    )
    parser.add_argument(
        "--local-quote",
        action="store_true",
        help="Allow an explicitly configured loopback quote or fact reader",
    )
    parser.add_argument(
        "--private-trace", action="store_true", help="Panel A dev only. Save locally under --work"
    )
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.private_trace and (args.split != "dev" or args.panel != "A"):
        parser.error("Traces are limited to panel A development questions")
    if not (args.index_only or args.prepare):
        _quote_config(args.local_quote)
    folders = {"A": "grounded-qa", "B": "grounded-qa-b", "C": "nq-panelc"}
    work = args.work or Path("work") / folders[args.panel]
    source = args.data or work / {"A": SHARD, "B": SHARD_B, "C": SHARD_C}[args.panel]
    source_a = args.source_a or work.parent / "grounded-qa" / SHARD
    source_b = args.source_b or work.parent / "grounded-qa-b" / SHARD_B
    root = args.index_dir or work / "index-local"
    prepared = work / ("manifest.json" if args.panel in {"B", "C"} else args.split + ".json")
    if args.prepare or args.index_only or not prepared.is_file():
        prepare(
            source,
            work,
            None if args.index_only else args.split,
            panel=args.panel,
            source_a=source_a,
            source_b=source_b,
        )
    if args.index_only:
        build_index(work, root, panel=args.panel)
    if args.prepare or args.index_only:
        return
    trace = work / "dev-trace.json" if args.private_trace else None
    report = evaluate(
        work,
        root,
        args.split,
        trace,
        allow_local_quote=args.local_quote,
        panel=args.panel,
        source=source,
        source_a=source_a,
        source_b=source_b,
    )
    print(json.dumps(report, indent=2))
    if args.output:
        _save(args.output, report)


if __name__ == "__main__":
    main()
