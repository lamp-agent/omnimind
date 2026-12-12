"""Optional public speech diagnostic. See docs/enrich.md for a reproducible command."""

import argparse
import hashlib
import json
import re
import tempfile
import time
from pathlib import Path
from unittest.mock import patch


def words(value: str) -> list[str]:
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", value.lower())


def citation_query(reference: list[str]) -> str:
    """Take up to four middle words from the human transcript, preserving stop words."""
    first = max(0, (len(reference) - 4) // 2)
    return " ".join(reference[first : first + 4])


def test_middle_excerpt():
    assert citation_query(words("Those were my words!")) == "those were my words"
    assert citation_query(words("What's in it?")) == "what's in it"
    assert citation_query(words("red blue pink cyan white brown grey")) == "blue pink cyan white"


def evaluate(corpus: Path, model: Path, independent: bool) -> dict:
    with patch.dict(
        "os.environ",
        OMNIMIND_OCR="0",
        OMNIMIND_ASR_LANGUAGE="en",
        OMNIMIND_ENCODER="local",
        OMNIMIND_ASR_MODEL=str(model),
        OMNIMIND_VLM_MODEL="",
        OMNIMIND_VLM_URL="",
        OMNIMIND_RERANK_MODEL="",
    ):
        return _run(corpus, independent)


def _run(corpus: Path, independent: bool) -> dict:
    import duckdb
    from rapidfuzz.distance import Levenshtein

    from omnimind.core import KnowledgeBase
    from omnimind.enrich import Enricher
    from omnimind.types import Principal

    digest = hashlib.sha256(corpus.read_bytes()).hexdigest()
    if digest != "4e69a06fa5edc90921e5e7e39a7084881f8b3ed9c805c574f4f39c6fde27c603":
        raise ValueError("Expected the pinned 73-row Parquet in docs/enrich.md")
    with duckdb.connect() as db:
        rows = db.execute(
            "SELECT audio.bytes, text FROM read_parquet(?) ORDER BY id", [str(corpus)]
        ).fetchall()

    class IndependentWindows(Enricher):
        def enrich(self, segments):
            return [super(IndependentWindows, self).enrich([seg])[0] for seg in segments]

    engine = IndependentWindows() if independent else Enricher()
    owner = Principal("demo", frozenset({"validation"}), write=True)
    queries = []
    errors = 0
    count = 0
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        kb = KnowledgeBase(root / "index", enricher=engine)
        started = time.perf_counter()
        for i, (audio, text) in enumerate(rows):
            path = root / f"{i:03}.flac"
            if audio[:4] != b"fLaC":
                raise ValueError("Unexpected audio container")
            path.write_bytes(audio)
            doc = kb.ingest(owner, path, "validation")
            ref = words(text)
            queries.append((citation_query(ref), doc["id"]))
            with kb.connection() as conn:
                chunks = conn.execute(
                    "SELECT meta FROM chunks WHERE doc=? ORDER BY pos", (doc["id"],)
                ).fetchall()
            hyp = []
            for (meta,) in chunks:
                current = words(json.loads(meta).get("transcript", ""))
                # Audio windows overlap by half a second. Collapse exact boundary duplicates.
                for overlap in range(min(len(hyp), len(current), 5), 0, -1):
                    if hyp[-overlap:] == current[:overlap]:
                        current = current[overlap:]
                        break
                hyp.extend(current)
            errors += Levenshtein.distance(ref, hyp)
            count += len(ref)
        seconds = time.perf_counter() - started
        metrics = {}
        for mode in ["lexical", "dense", "hybrid"]:
            ranks = []
            for query, doc_id in queries:
                results = kb.search(owner, query, mode=mode, limit=5)
                rank = next(
                    (i for i, r in enumerate(results, start=1) if r["document_id"] == doc_id), 0
                )
                ranks.append(rank)
            metrics[mode] = {
                "hits_at_1": ranks.count(1),
                "hits_at_5": sum(r > 0 for r in ranks),
                "mrr_at_5": round(sum(1 / r for r in ranks if r) / len(ranks), 5),
            }
    return {
        "encoder": kb.encoder.name,
        "enricher": engine.name,
        "asr_context": "independent" if independent else "joint",
        "queries": len(queries),
        "ingest_seconds": round(seconds, 2),
        "word_edits": errors,
        "reference_words": count,
        "wer": round(errors / count, 5),
        "scores": metrics,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus", required=True, type=Path)
    parser.add_argument("--model", required=True, type=Path)
    parser.add_argument("--independent", action="store_true", help="Decode each window separately")
    args = parser.parse_args()
    print(json.dumps(evaluate(args.corpus, args.model, args.independent), indent=2))
