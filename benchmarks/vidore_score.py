"""Page retrieval on full ViDoRe V3 test queries with linear-gain TREC nDCG."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
from collections import defaultdict
from collections.abc import Iterable, Mapping
from numbers import Integral, Real
from pathlib import Path

from .vidore_data import DEFAULT_DIR, SPLITS, read_columns, select_languages


def _id(value):
    if isinstance(value, bool) or not isinstance(value, (str, Integral)):
        raise ValueError(f"Expected int or string identifier, got {value!r}")
    return str(value)


def _rank(row):
    """Preserve explicit ordering or reproduce TREC descending score and docno ties."""
    if isinstance(row, Mapping):
        scores = {}
        for page, value in row.items():
            page = _id(page)
            if page in scores or isinstance(value, bool) or not isinstance(value, Real):
                raise ValueError(f"Invalid score or duplicate page {page}")
            if not math.isfinite(value):
                raise ValueError(f"Non-finite score for {page}")
            scores[page] = float(value)
        return sorted(scores, key=lambda page: (scores[page], page), reverse=True)
    if not isinstance(row, Iterable) or isinstance(row, (set, frozenset, bytes, str)):
        raise ValueError("A ranking must be an ordered iterable of page IDs")
    pages = [_id(page) for page in row]
    if len(set(pages)) != len(pages):
        raise ValueError("Repeated page ID in a query ranking")
    return pages


def _dcg(grades):
    return sum(value / math.log2(rank + 1) for rank, value in enumerate(grades, 1))


def metrics_for_query(ranked_pages, gold):
    """Unjudged pages get zero. TREC treats both grades 1 and 2 as binary hits."""
    ideal = sorted(gold.values(), reverse=True)
    n = sum(grade > 0 for grade in ideal)
    if not n:
        raise ValueError("Each official query must have a positive judgment")
    grades = [gold.get(str(page), 0) for page in ranked_pages[:10]]
    metrics = {}
    for k in (1, 5, 10):
        hits = sum(g > 0 for g in grades[:k])
        metrics[f"ndcg_cut_{k}"] = _dcg(grades[:k]) / _dcg(ideal[:k])
        metrics[f"P_{k}"] = hits / k
        metrics[f"recall_{k}"] = hits / n
    metrics["map_cut_10"] = (
        sum(
            sum(g > 0 for g in grades[:rank]) / rank
            for rank, grade in enumerate(grades, 1)
            if grade > 0
        )
        / n
    )
    return metrics


def load_judgments(data_dir, languages):
    queries = read_columns(data_dir, "queries", ["query_id", "language"]).to_pylist()
    selected = select_languages(queries, languages)
    qlang = {str(q["query_id"]): q["language"] for q in queries if q["language"] in selected}
    corpus = read_columns(data_dir, "corpus", ["corpus_id"])["corpus_id"].to_pylist()
    pages = set(map(str, corpus))
    if len(pages) != len(corpus) or len(qlang) != sum(q["language"] in selected for q in queries):
        raise ValueError("Duplicate input IDs")
    gold = defaultdict(dict)
    for r in read_columns(data_dir, "qrels", ["query_id", "corpus_id", "score"]).to_pylist():
        query, page, score = str(r["query_id"]), str(r["corpus_id"]), r["score"]
        if query not in qlang:
            continue
        if page not in pages or page in gold[query] or score < 0:
            raise ValueError("Invalid or repeated relevance judgment")
        gold[query][page] = score
    if set(gold) != set(qlang):
        raise ValueError("Missing query judgments")
    return qlang, pages, dict(gold)


def _mean(rows):
    return {key: sum(row[key] for row in rows) / len(rows) for key in rows[0]}


def _verify_trec(gold, run, qids, rows):
    """Use strictly decreasing scores so official TREC evaluates the supplied page order."""
    try:
        import pytrec_eval
    except ImportError as exc:
        raise RuntimeError("Install pytrec-eval-terrier to run the optional cross-check.") from exc

    ordinal = {
        qid: {page: float(10 - i) for i, page in enumerate(run.get(qid, []))} for qid in qids
    }
    reference = pytrec_eval.RelevanceEvaluator(gold, set(rows[0])).evaluate(ordinal)
    if reference.keys() != gold.keys():
        raise ValueError("TREC returned an incomplete query set")
    error = max(
        abs(row[key] - reference[qid][key])
        for qid, row in zip(qids, rows, strict=True)
        for key in row
    )
    if not math.isfinite(error) or error > 1e-12:
        raise ValueError(f"Unexpected discrepancy from TREC: {error}")
    return error


def evaluate(
    rankings,
    data_dir=DEFAULT_DIR,
    languages=("english",),
    *,
    require_complete=False,
    verify_trec=False,
):
    """Rankings map query IDs to ordered page IDs or to page ID / numeric score mappings.

    Supply only the selected query set. Missing queries score zero unless strict mode rejects them.
    Set languages=None to evaluate all six languages. All results are macro-averages over queries.
    """
    if not isinstance(rankings, Mapping):
        raise ValueError("Rankings must be a mapping")
    qlang, pages, gold = load_judgments(data_dir, languages)
    run = {}
    for key, row in rankings.items():
        qid = _id(key)
        if qid not in qlang or qid in run:
            raise ValueError(f"Unknown or repeated query {qid}")
        ranked = _rank(row)
        if not pages.issuperset(ranked):
            raise ValueError(f"Unknown corpus ID for query {qid}")
        run[qid] = ranked[:10]
    if require_complete and len(run) != len(qlang):
        raise ValueError(f"Expected {len(qlang)} query rankings and received {len(run)}")
    groups = defaultdict(list)
    scores = []
    for qid, lang in qlang.items():
        metrics = metrics_for_query(run.get(qid, []), gold[qid])
        scores.append(metrics)
        groups[lang].append(metrics)
    domain = Path(data_dir).name
    report = {
        "dataset": f"vidore/vidore_v3_{domain}",
        "revision": SPLITS[domain]["revision"],
        "split": "test",
        "overall": _mean(scores),
        "by_language": {
            lang: {**_mean(rows), "num_queries": len(rows)} for lang, rows in groups.items()
        },
        "coverage": {
            "queries": len(qlang),
            "submitted": len(run),
            "nonempty": sum(bool(ranked) for ranked in run.values()),
            "pages": len(pages),
        },
    }
    if verify_trec:
        report["trec_max_abs_error"] = _verify_trec(gold, run, qlang, scores)
    return report


def unique_object(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("Duplicate JSON key")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rankings", type=Path)
    parser.add_argument("--data-dir", type=Path, default=DEFAULT_DIR)
    parser.add_argument("--language", nargs="+", default=["english"], help="language(s) or all")
    parser.add_argument(
        "--allow-missing", action="store_true", help="score missing queries as zero"
    )
    parser.add_argument(
        "--verify-trec", action="store_true", help="cross-check every query with pytrec_eval"
    )
    args = parser.parse_args()
    raw = args.rankings.read_bytes()
    rows = json.loads(raw, object_pairs_hook=unique_object)
    lang = None if args.language == ["all"] else args.language
    report = evaluate(
        rows,
        args.data_dir,
        lang,
        require_complete=not args.allow_missing,
        verify_trec=args.verify_trec,
    )
    report["run_sha256"] = hashlib.sha256(raw).hexdigest()
    print(json.dumps(report, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
