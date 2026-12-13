"""Compare reranked and original passage inputs to the same page rank fusion.

The original three-list method and its score files are unchanged. The new
primary comparison changes only the ordering of the first 24 passage hits.
"""

from __future__ import annotations

import argparse
import hashlib
from pathlib import Path

from omnimind.page_fusion import DOCUMENT_WEIGHT, MAX_DEPTH, RANK_CONSTANT, fuse

from . import vidore_fusion as vf
from .vidore_lexical import RERANKER, _paired

# The first two are the paired comparison. The remaining three are exploratory
# controls from HR. Repeating the CE signal gives it twice the vote.
ORDERS = {
    "original": ["hybrid", "whole", "equal"],
    "reranked": ["ce", "whole", "equal"],
    "two": ["ce", "equal"],
    "four": ["ce", "hybrid", "whole", "equal"],
    "double": ["ce", "whole", "equal", "ce"],
}
PROTOCOL = {
    "name": "vidore-v3-reranked-page-en-v1",
    "language": "english",
    "encoder": vf.ENCODER,
    "reranker": RERANKER,
    "orders": ORDERS,
    "document_weight": DOCUMENT_WEIGHT,
    "support_depth": 10,
    "depth": MAX_DEPTH,
    "rank_constant": RANK_CONSTANT,
    "reranked_window": 24,
    "primary": "reranked",
    "primary_comparator": "original",
    "primary_metric": "ndcg_cut_10",
}


def _run(data, lexical, gemma):
    parents, queries = vf._load_pages(data)
    ranks, hashes = vf._load_runs(data, lexical, gemma, parents, queries)
    meta = vf._read((lexical / "manifest.json").read_bytes())
    raw = (lexical / "ce-ranks.json").read_bytes()
    hashes["ce"] = hashlib.sha256(raw).hexdigest()
    if meta.get("reranker_sha256") != RERANKER or meta["rankings_sha256"].get("ce") != hashes["ce"]:
        raise ValueError("Changed CE ranking or unrecognized model")
    ranks["ce"] = vf._read(raw)
    vf._validate(ranks["ce"], parents, queries, MAX_DEPTH)
    window = PROTOCOL["reranked_window"]
    for qid in queries:
        before, after = ranks["hybrid"][qid], ranks["ce"][qid]
        if set(before[:window]) != set(after[:window]) or before[window:] != after[window:]:
            raise ValueError("CE changed candidates outside its ranking window")
    rankings = {"ce": {q: ranks["ce"][q][:10] for q in queries}}
    for name, keys in ORDERS.items():
        for flag in (True, False):
            run = rankings[name if flag else name + "_no_support"] = {}
            for q in queries:
                orders = [ranks[k][q] for k in keys]
                result = fuse(orders, parents, document_support=flag)
                run[q] = [pid for pid, _ in result[:10]]
    report = {
        "domain": data.name,
        "revision": vf.SPLITS[data.name]["revision"],
        "questions": len(queries),
        "pages": len(parents),
        "protocol": PROTOCOL,
        "input_sha256": hashes,
        "rankings_sha256": {
            k: hashlib.sha256(vf._json(r)).hexdigest() for k, r in rankings.items()
        },
    }
    return report, rankings


def rank(data, lexical, gemma, output):
    report, _ = _run(data, lexical, gemma)
    output.parent.mkdir(exist_ok=True, parents=True)
    with output.open("xb") as fp:
        fp.write(vf._json(report))
    return report


def score(data, lexical, gemma, output, *, verify_trec=False):
    from .vidore_score import evaluate, load_judgments, metrics_for_query

    report, ranks = _run(data, lexical, gemma)
    if output.read_bytes() != vf._json(report):
        raise ValueError("Expected a matching precomputed ranking seal")
    _, _, gold = load_judgments(data, ("english",))
    metrics, primary_scores = {}, {}
    for key, run in ranks.items():
        result = evaluate(run, data, require_complete=True, verify_trec=verify_trec)
        metrics[key] = dict(result["overall"])
        if verify_trec:
            metrics[key]["trec_max_abs_error"] = result["trec_max_abs_error"]
        if key in (PROTOCOL["primary"], PROTOCOL["primary_comparator"]):
            primary_scores[key] = {
                q: metrics_for_query(order, gold[q])["ndcg_cut_10"] for q, order in run.items()
            }
    delta = _paired(
        gold, primary_scores[PROTOCOL["primary"]], primary_scores[PROTOCOL["primary_comparator"]]
    )
    return dict(report, metrics=metrics, reranked_minus_original=delta)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["rank", "score"])
    parser.add_argument("data", type=Path)
    parser.add_argument("seal", type=Path)
    parser.add_argument("--lexical", type=Path, required=True)
    parser.add_argument("--gemma", type=Path, required=True)
    parser.add_argument("--verify-trec", action="store_true")
    args = parser.parse_args()
    inputs = args.data, args.lexical, args.gemma, args.seal
    if args.command == "rank":
        if args.verify_trec:
            parser.error("--verify-trec requires score")
        report = rank(*inputs)
    else:
        report = score(*inputs, verify_trec=args.verify_trec)
    print(vf._json(report).decode().strip())


if __name__ == "__main__":
    main()
