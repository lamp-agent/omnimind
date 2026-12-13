"""Fuse three frozen page rankings. The rank command reads no judgments."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np

from omnimind.page_fusion import DOCUMENT_WEIGHT, MAX_DEPTH, RANK_CONSTANT, fuse

from .vidore_data import SPLITS, read_columns
from .vidore_gemma import PROTOCOL as GEMMA_PROTOCOL
from .vidore_gemma import _digest, _rank
from .vidore_lexical import _paired
from .vidore_score import unique_object

ENCODER = "gemma2:768:v1:bfloat16:2a23fb7c122e76b4d88de935"
PROTOCOL = {
    "encoder": ENCODER,
    "name": "vidore-v3-triple-page-en-v1",
    "signals": ["hybrid", "whole", "equal"],
    "rank_constant": RANK_CONSTANT,
    "depth": MAX_DEPTH,
    "document_weight": DOCUMENT_WEIGHT,
    "support_depth": 10,
    "language": "english",
    "primary": "fusion",
    "primary_comparator": "equal",
    "primary_metric": "ndcg_cut_10",
}
METHODS = ("hybrid", "whole", "equal", "rrf", "fusion")


def _read(blob):
    return json.loads(blob, object_pairs_hook=unique_object)


def _json(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, indent=2).encode() + b"\n"


def _load_pages(data_dir):
    pages = read_columns(
        data_dir, "corpus", ["corpus_id", "doc_id", "page_number_in_doc"]
    ).to_pylist()
    parents = {str(p["corpus_id"]): str(p["doc_id"]) for p in pages}
    locations = {(p["doc_id"], p["page_number_in_doc"]) for p in pages}
    if (
        len(parents) != len(pages)
        or len(locations) != len(pages)
        or any(p["doc_id"] is None for p in pages)
    ):
        raise ValueError("Missing or duplicate page identity")
    rows = read_columns(data_dir, "queries", ["query_id", "language"]).to_pylist()
    english = [str(q["query_id"]) for q in rows if q["language"] == "english"]
    if not english or len(english) != len(set(english)):
        raise ValueError("Expected unique English queries")
    return parents, english


def _validate(run, parents, queries, depth):
    if not isinstance(run, dict) or set(run) != set(queries):
        raise ValueError("Query population mismatch")
    for row in run.values():
        if (
            not isinstance(row, list)
            or len(row) > depth
            or any(not isinstance(p, str) or p not in parents for p in row)
            or len(row) != len(set(row))
        ):
            raise ValueError("Invalid ordered page list")


def _load_runs(data_dir, lexical, gemma, parents, queries):
    a, b = (_read((p / "manifest.json").read_bytes()) for p in (lexical, gemma))
    revision = SPLITS[data_dir.name]["revision"]
    if (
        a["revision"] != revision
        or b["revision"] != revision
        or b["domain"] != data_dir.name
        or b["protocol"] != GEMMA_PROTOCOL
        or b["model"].get("encoder") != ENCODER
        or a["language"] != "english"
        or a["split"] != "test"
        or a["dataset"] != "vidore/vidore_v3_" + data_dir.name
        or a["pages"] != len(parents)
        or a["queries"] != len(queries)
    ):
        raise ValueError("Unexpected input split")
    rankings = {}
    hashes = {}
    for name in ("hybrid", "whole"):
        payload = (lexical / f"{name}-ranks.json").read_bytes()
        hashes[name] = hashlib.sha256(payload).hexdigest()
        if hashes[name] != a["rankings_sha256"][name]:
            raise ValueError("Input ranking changed")
        rankings[name] = _read(payload)
    cache = gemma / "scores.npz"
    hashes["cosines"] = _digest(cache)
    if hashes["cosines"] != b["scores_sha256"]:
        raise ValueError("Input matrix changed")
    with np.load(cache, allow_pickle=False) as src:
        scores = dict(src)
    ids = scores["corpus_id"]
    mask = scores["has_text"]
    if (
        mask.shape != (len(parents),)
        or mask.dtype != np.bool_
        or b["blank_markdown"] != int((~mask).sum())
        or not np.issubdtype(scores["query_id"].dtype, np.integer)
    ):
        raise ValueError("Invalid text coverage or query identifier type")
    for name in ("image", "markdown", "joint", "equal"):
        matrix = scores[name]
        if (
            matrix.shape != (len(queries), len(parents))
            or not np.issubdtype(matrix.dtype, np.floating)
            or not np.isfinite(matrix).all()
            or (np.abs(matrix) > 1.0001).any()
        ):
            raise ValueError("Invalid page cosine matrix")
    if (
        ids.ndim != 1
        or set(map(str, ids)) != set(parents)
        or np.any(scores["markdown"][:, ~mask] != 0)
        or not np.issubdtype(ids.dtype, np.integer)
        or not np.array_equal(scores["equal"], 0.5 * (scores["image"] + scores["markdown"]))
    ):
        raise ValueError("Expected equal mean of raw page cosines")
    _, details = _rank(scores)
    if details != b["rankings"]:
        raise ValueError("Dense rankings changed")
    rankings["equal"] = {
        str(q): [str(ids[j]) for j in np.lexsort((ids, -values))[:MAX_DEPTH]]
        for q, values in zip(scores["query_id"], scores["equal"], strict=True)
    }
    for run in rankings.values():
        _validate(run, parents, queries, MAX_DEPTH)
    return rankings, hashes


def _combine(rankings, parents, queries):
    output = {key: {} for key in METHODS}
    for qid in queries:
        orders = []
        for key in PROTOCOL["signals"]:
            row = rankings[key][qid]
            orders.append(row)
            output[key][qid] = row[:10]
        for name, boost in (("rrf", False), ("fusion", True)):
            predicted = fuse(orders, parents, document_support=boost)
            output[name][qid] = [key for key, _ in predicted[:10]]
    return output


def rank(data_dir, lexical, gemma, out):
    parents, queries = _load_pages(data_dir)
    rankings, hashes = _load_runs(data_dir, lexical, gemma, parents, queries)
    results = _combine(rankings, parents, queries)
    out.mkdir(parents=True, exist_ok=False)
    payload = _json(results)
    (out / "private.json").write_bytes(payload)
    meta = {
        "protocol": PROTOCOL,
        "domain": data_dir.name,
        "revision": SPLITS[data_dir.name]["revision"],
        "input_sha256": hashes,
        "predictions_sha256": hashlib.sha256(payload).hexdigest(),
        "questions": len(queries),
        "pages": len(parents),
    }
    (out / "manifest.json").write_bytes(_json(meta))
    return meta


def score(data_dir, out, verify_trec=False):
    from .vidore_score import evaluate, load_judgments, metrics_for_query

    parents, queries = _load_pages(data_dir)
    meta = _read((out / "manifest.json").read_bytes())
    payload = (out / "private.json").read_bytes()
    if (
        meta["protocol"] != PROTOCOL
        or meta["revision"] != SPLITS[data_dir.name]["revision"]
        or meta["domain"] != data_dir.name
        or meta["questions"] != len(queries)
        or meta["pages"] != len(parents)
        or hashlib.sha256(payload).hexdigest() != meta["predictions_sha256"]
    ):
        raise ValueError("Unexpected manifest, method or prediction checksum")
    runs = _read(payload)
    if set(runs) != set(METHODS):
        raise ValueError("Missing method")
    for run in runs.values():
        _validate(run, parents, queries, 10)
    _, _, gold = load_judgments(data_dir, ("english",))
    per_query = {}
    metrics = {}
    for name, run in runs.items():
        result = evaluate(run, data_dir, require_complete=True, verify_trec=verify_trec)
        metrics[name] = dict(result["overall"])
        if verify_trec:
            metrics[name]["trec_max_abs_error"] = result["trec_max_abs_error"]
        per_query[name] = {q: metrics_for_query(run[q], gold[q])["ndcg_cut_10"] for q in queries}
    differences = {
        name: _paired(gold, per_query["fusion"], other)
        for name, other in per_query.items()
        if name != "fusion"
    }
    return dict(meta, metrics=metrics, fusion_minus=differences)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["rank", "score"])
    parser.add_argument("data_dir", type=Path)
    parser.add_argument("run", type=Path)
    parser.add_argument("--lexical", type=Path)
    parser.add_argument("--gemma", type=Path)
    parser.add_argument("--verify-trec", action="store_true")
    args = parser.parse_args()
    if args.command == "rank":
        if args.lexical is None or args.gemma is None or args.verify_trec:
            parser.error("rank requires --lexical and --gemma and does not read labels")
        result = rank(args.data_dir, args.lexical, args.gemma, args.run)
    else:
        result = score(args.data_dir, args.run, args.verify_trec)
    print(_json(result).decode().strip())


if __name__ == "__main__":
    main()
