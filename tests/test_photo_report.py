"""Check the public photo comparison across independently emitted reports."""

import json
import math
from pathlib import Path

REPORTS = Path(__file__).resolve().parents[1] / "benchmarks" / "results"


def _read(name):
    return json.loads((REPORTS / f"xm3600-zh-{name}.json").read_text(encoding="utf-8"))


def test_same_gallery_and_predictions_across_replays():
    gemma, single, dual, run = map(_read, ("gemma", "e5-catalog", "dual-catalog", "fusion"))
    assert gemma["ranking"] == run["rankings"]["gemma"]
    assert gemma["protocol"] == single["protocol"] == dual["protocol"] == run["protocol"]
    assert single["fusion_seal_sha256"] == dual["fusion_seal_sha256"]
    assert single["inputs_sha256"] == dual["inputs_sha256"]
    assert single["vectors_sha256"] == dual["vectors_sha256"]["e5"] == run["vectors_sha256"]
    assert dual["method"]["channels"] == [run["model"]["encoder"], gemma["model"]["encoder"]]
    images, queries = run["images"], run["queries"]
    for channel in ("e5", "gemma", "dual"):
        assert dual["coverage"][channel] == {"images": images, "queries": queries}
    assert dual["coverage"]["scored_pairs"] == images * queries
    assert dual["coverage"]["full_gallery_queries"] == queries
    for catalog, name in ((single, "challenger"), (dual, "fusion")):
        assert catalog["gemma_seal_sha256"] == run["gemma_seal_sha256"]
        assert catalog["raw_rank"] == run["rankings"][name]
        for metric, value in catalog["metrics"]["rgb"].items():
            assert value == round(run["systems"][name][metric], 5)
    assert dual["rgb_sha256"] == run["rankings"]["fusion"]["top10_sha256"]
    assert dual["rgb_vs_raw_different_top_ten"] == 0


def test_published_photo_comparisons_match_protocol_and_counts():
    run, refs = map(_read, ("fusion", "references"))
    assert all(run["protocol"][k] == v for k, v in refs["protocol"].items())
    counts = refs["counts"]
    assert len(refs["results"]) == counts["included"] == 12
    assert counts["included"] + counts["excluded"] == counts["task_files"] == 53
    assert max(r["ndcg_at_10"] for r in refs["results"]) == 0.86535
    scores = run["systems"]
    fusion = scores["fusion"]
    assert round(fusion["ndcg_at_10"], 5) == 0.88217
    assert round(fusion["recall_at_1"] * run["queries"]) == 5659
    assert round(fusion["recall_at_10"] * run["queries"]) == 6951
    for name in ("gemma", "challenger"):
        delta = run["comparisons"][f"fusion_minus_{name}"]
        assert math.isclose(delta["mean"], fusion["ndcg_at_10"] - scores[name]["ndcg_at_10"])
        assert delta["mean"] >= 0.005 and delta["ci97_5"][0] > 0
        assert sum(delta[f"{k}_photos"] for k in ("improved", "regressed", "tied")) == run["images"]
