"""Local fixtures for the native media ranking comparison."""

import json
import os
from pathlib import Path

import pytest
from PIL import Image

from benchmarks import attachment_ranking as rank
from benchmarks import mosaic, mosaic_media
from omnimind.core import KnowledgeBase


@pytest.fixture(autouse=True)
def _offline(monkeypatch):
    for key in os.environ.copy():
        if key.startswith("OMNIMIND_"):
            monkeypatch.delenv(key)


def _hit(i, doc):
    return {"id": i, "document_id": doc}


def test_distinct_is_strictly_a_reordering_of_same_pages():
    seeds = [_hit(0, "a"), _hit(1, "b")]
    pages = [
        [_hit(2, "c"), _hit(3, "c"), _hit(4, "c"), _hit(5, "e")],
        [_hit(0, "a"), _hit(6, "d"), _hit(7, "d"), _hit(2, "c")],
    ]
    original = rank._merge(seeds, pages)
    diverse = rank._merge(seeds, pages, distinct=True)
    assert [h["id"] for h in original] == [2, 3, 6, 4, 7]
    assert [h["id"] for h in diverse] == [2, 6, 5, 3, 4]
    files = rank._merge(seeds, pages, distinct=True, backfill=False)
    assert [h["id"] for h in files] == [2, 6, 5]
    with pytest.raises(ValueError, match="page budget"):
        rank._merge(seeds, [pages[0] * 2, pages[1]])


def _item(dataset):
    media = dataset / "media/image"
    media.mkdir(parents=True)
    messages = []
    for j in range(6):
        name = f"file-{6 - j}.png"
        Image.new("RGB", (30, 30), (0, j * 30, 0)).save(media / name)
        messages.append(
            {
                "role": "user",
                "content": f"Harbor chart number {j}",
                "has_answer": j == 0,
                "multimodal_content": {
                    "fact_key": f"secret-{j}",
                    "modality": "image",
                    "media_path": f"unused/clean_output/media/image/{name}",
                    "_tier": "required" if j == 0 else "other",
                },
            }
        )
    return {
        "question": "Harbor chart",
        "answerability": "answerable",
        "answer_session_ids": ["sid"],
        "evidence_plan": [{"fact_key": "secret-0", "required_for_answer": True}],
        "haystack_sessions": [
            {"session_id": "sid", "timestamp": "2026/07/01 13:00", "messages": messages}
        ],
    }


def test_offline_uses_product_api_and_scores_after_ranking(tmp_path, monkeypatch):
    kb = KnowledgeBase(tmp_path / "index")
    item = _item(tmp_path)
    called = []
    real = kb.search_with_attachments

    def record(who, query, **kwargs):
        assert kwargs == {"limit": 5, "attachment_limit": 5}
        response = real(who, query, **kwargs)
        called.append([h["scores"]["anchor_text"] for h in response["attachments"]])
        return response

    monkeypatch.setattr(kb, "search_with_attachments", record)
    load = rank.mosaic_links_full.prepare_labels

    def after(data):
        assert len(called) == 1
        return load(data)

    monkeypatch.setattr(rank.mosaic_links_full, "prepare_labels", after)
    try:
        explicit, answerable, stats, scores = rank._question(kb, tmp_path, item)
    finally:
        kb.close()
    assert called == [[f"Harbor chart number {i}" for i in range(5)]]
    assert explicit and answerable and stats["checked_anchor_pairs"] == 6
    assert set(scores) == set(rank.MODES)
    assert scores["source"]["all_covered"]
    assert not scores["reverse"]["all_required"]
    assert all(s["attachments"] <= 5 and s["chunks"] <= 10 for s in scores.values())
    assert not any(w in json.dumps(scores) for w in ("Harbor", "file-", "secret-"))


def test_bootstrap_keeps_each_persona_intact_and_weights_by_denominator():
    def row(required, source, control):
        scores = {}
        for mode in rank.MODES:
            found = source if mode == "source" else control
            scores[mode] = {
                "required_found": found,
                "all_required": found == required,
                "all_gold_sessions": True,
                "all_covered": found == required,
            }
        return True, True, {"required_image": required}, scores

    batches = [[row(1, 1, 0), row(1, 0, 1)], [row(3, 3, 0)]]
    result = rank._paired(batches, draws=1000)
    assert result == rank._paired(batches, draws=1000)
    comparison = result["evidence"]
    assert comparison["required_found"] == {
        "improved_questions": 2,
        "regressed_questions": 1,
        "delta_pp": 60,
        "ci95_pp": [0, 100],
    }
    assert comparison["all_required"]["delta_pp"] == pytest.approx(33.3333)
    assert comparison["all_gold_sessions"]["ci95_pp"] == [0, 0]


def test_reversed_media_import_keeps_message_order(tmp_path):
    item = _item(tmp_path)
    first = rank._pilot_order(tmp_path, item, False)
    reversed_files = rank._pilot_order(tmp_path, item, True)
    for policy in ("source", *rank.ORDERS):
        assert first[policy] == reversed_files[policy]
    assert first["evidence"] != reversed_files["evidence"]


def test_refuse_changed_benchmark(tmp_path, monkeypatch):
    with pytest.raises(ValueError, match="workers"):
        rank.evaluate(tmp_path, workers=5)
    monkeypatch.setenv("OMNIMIND_ANN", "other")
    with pytest.raises(ValueError, match="local"):
        rank.evaluate(tmp_path)
    with pytest.raises(ValueError, match="inventory"):
        rank.report([])


def test_public_summary_has_no_inputs_and_reconciles_with_v040():
    base = Path(__file__).resolve().parents[1] / "benchmarks/results"
    raw = (base / "attachment-ranking.json").read_text(encoding="utf8")
    for key in ("media_path", "session_id", "question_id", "persona_uuid", "fact_key", "work/"):
        assert key not in raw
    result = json.loads(raw)
    previous = json.loads((base / "mosaic-links-full.json").read_bytes())
    assert result["questions"] == 895 and result["personas"] == 68
    assert result["content_sha256"] == mosaic_media.SCOPES["all"].content
    assert result["split_inventory_sha256"] == mosaic.UNSEEN_INVENTORY
    assert result["media_in_seeds"] == 0 and not result["reader_evaluated"]
    assert result["seed_limit"] == result["extra_limit"] == result["page_limit_per_seed"] == 5
    sections = ("all_895", "explicit_tiers_only", "missing_tier_subset")
    for section in sections:
        current = result[section]
        old = previous[section]
        counts = current["counts"]
        required = rank._required(counts)
        for key, value in counts.items():
            if key != "checked_anchor_pairs":
                assert value == old["counts"][key]
        for kind in ("answerable", "unanswerable"):
            group = current[kind]
            assert group["questions"] == old[kind]["questions"]
            for mode in rank.links.MODES:
                assert old[kind][mode]["search"]["media_windows"] == 0
                for key, value in group[mode].items():
                    if key != "all_covered":
                        assert value == old[kind][mode]["bound"][key]
            for mode in rank.MODES:
                metrics = group[mode]
                assert metrics["chunks"] <= 10 * group["questions"]
                assert metrics["attachments"] <= metrics["media_windows"] <= 5 * group["questions"]
                if kind == "answerable":
                    assert metrics["all_covered"] <= min(
                        metrics["all_required"], metrics["all_gold_sessions"]
                    )
                    assert metrics["required_found"] == rank._required(metrics)
                    assert metrics["attachment_recall"] == metrics["required_found"] / required
        assert 0 < counts["checked_anchor_pairs"] <= counts["edges"]
    for mode in rank.MODES:
        total, strict, missing = [result[s]["answerable"][mode] for s in sections]
        for k in rank.MEASURES:
            assert total[k] == strict[k] + missing[k]
    paired = result["bootstrap"]["source_minus_control"]
    assert set(paired) == set(rank.MODES) - {"source"}
    yes = result["all_895"]["answerable"]
    for mode, measures in paired.items():
        for key, data in measures.items():
            denom = 1539 if key == "required_found" else 760
            diff = yes["source"][key] - yes[mode][key]
            assert round(100 * diff / denom, 4) == data["delta_pp"]
            if key != "required_found":
                assert data["improved_questions"] - data["regressed_questions"] == diff
