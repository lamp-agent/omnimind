"""Frozen English and Chinese ESC-50 text retrieval probes. No network access."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sqlite3
import statistics
import tempfile
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from .adapters import _key, esc50, esc50_taxonomy
from .metrics import Document, Query, paired_delta
from .run import _fingerprint, run

# Original short descriptions, independently phrased in each language. The English
# label in each tuple is used only for matching the official relevance judgements.
SCENES = (
    ("dog", "A dog barks at the gate.", "院子里传来几声狗叫。"),
    ("rooster", "A rooster crows at dawn.", "清早公鸡在打鸣。"),
    ("pig", "Pigs grunt in a pen.", "猪在食槽边哼哼。"),
    ("cow", "A cow moos out in the field.", "牛棚里响起一声低沉的哞叫。"),
    ("frog", "Frogs are croaking by the pond.", "水田里有青蛙在叫。"),
    ("cat", "A cat meows by the door.", "小猫喵喵地叫个不停。"),
    ("hen", "A hen clucks in the farmyard.", "鸡窝里母鸡咯咯叫。"),
    ("insects", "Insects buzz in the long grass.", "草丛里有虫子嗡嗡作响。"),
    ("sheep", "Sheep bleat across a pasture.", "羊圈里传来咩咩声。"),
    ("crow", "A crow caws from a tree.", "屋顶上乌鸦在哑着嗓子叫。"),
    ("rain", "Rain patters against the window.", "雨点密密地落在屋檐上。"),
    ("sea_waves", "Waves roll in and break on the beach.", "海浪一阵阵拍打礁石。"),
    ("crackling_fire", "Logs crackle as they burn.", "柴火烧得噼啪作响。"),
    ("crickets", "Crickets chirp on a warm night.", "夜里有蟋蟀在草地上鸣叫。"),
    ("chirping_birds", "Birds sing in the trees.", "窗外传来清脆的鸟叫。"),
    ("water_drops", "Water drips slowly from a leaky tap.", "水珠一滴一滴落进盆里。"),
    ("wind", "Wind blows through the branches.", "听到一阵风从耳边呼啸而过。"),
    ("pouring_water", "Someone pours water into a glass.", "拎起水壶往杯子里倒水。"),
    ("toilet_flush", "A toilet is flushed in the bathroom.", "按下马桶冲水键后水哗地涌下去。"),
    ("thunderstorm", "Thunder rumbles during a storm.", "暴雨中响起一阵闷雷。"),
    ("crying_baby", "A baby starts crying in the next room.", "婴儿哇哇大哭。"),
    ("sneezing", "Someone lets out a sudden sneeze.", "身旁有人打了个喷嚏。"),
    ("clapping", "People clap their hands in applause.", "台下响起一片掌声。"),
    ("breathing", "A person breathes in and out near the microphone.", "近处能听到人的呼吸声。"),
    ("coughing", "Someone coughs into their sleeve.", "有人在旁边咳嗽了几声。"),
    ("footsteps", "Footsteps sound along a hallway.", "鞋底踩在地上，一步步走近。"),
    ("laughing", "Someone bursts out laughing.", "人群里传来哈哈大笑的声音。"),
    ("brushing_teeth", "A toothbrush scrubs back and forth over teeth.", "早上在洗手池边刷牙。"),
    ("snoring", "A sleeping person snores loudly.", "隔壁床的人睡着后开始打呼噜。"),
    ("drinking_sipping", "Someone takes a sip from a cup.", "端起饮料吸溜地喝了一口。"),
    ("door_wood_knock", "A visitor knocks on a wooden door.", "有人用指节敲了敲木门。"),
    ("mouse_click", "Someone clicks a computer mouse.", "用鼠标点选文件时发出咔嗒声。"),
    ("keyboard_typing", "Fingers type on a computer keyboard.", "办公桌前有人在敲键盘打字。"),
    ("door_wood_creaks", "A wooden door creaks as it swings open.", "老木门推开时吱呀一响。"),
    ("can_opening", "Someone pulls the tab on a soda can.", "易拉罐被啪地拉开了。"),
    ("washing_machine", "Laundry spins inside a washing machine.", "洗衣机的滚筒转动起来。"),
    ("vacuum_cleaner", "A vacuum cleaner runs over the carpet.", "有人开着吸尘器打扫地板。"),
    ("clock_alarm", "An alarm clock goes off in the morning.", "床头的闹钟响了。"),
    ("clock_tick", "A clock ticks in a quiet room.", "墙上的钟一秒一秒地滴答响。"),
    ("glass_breaking", "Glass shatters as it hits the floor.", "玻璃杯摔在地上碎了。"),
    ("helicopter", "Helicopter blades thump overhead.", "一架直升机在上空盘旋。"),
    ("chainsaw", "A chainsaw revs while cutting a log.", "伐木用的链锯发出轰鸣。"),
    ("siren", "An emergency vehicle passes with its siren on.", "救护车拉着警笛驶过街道。"),
    ("car_horn", "A driver honks a car horn in traffic.", "路上有汽车在按喇叭。"),
    ("engine", "A motor engine runs and revs up.", "发动机运转时发出低沉的轰鸣。"),
    ("train", "A train rolls by on the tracks.", "列车沿着铁轨驶过。"),
    ("church_bells", "Church bells ring out across the square.", "远处教堂的钟声荡开来。"),
    ("airplane", "A plane roars past overhead.", "飞机从头顶飞过，声音越来越远。"),
    ("fireworks", "Fireworks burst in the night sky.", "庆典上烟花升空后接连炸响。"),
    ("hand_saw", "Someone saws a plank by hand.", "木工手握锯子来回锯木板。"),
)

PANEL_NAMES = ("text_to_audio", "en", "zh")
METRICS = ("hit@1", "precision@k", "recall@k", "mrr@k", "ndcg@k")
SEED = 42
SAMPLES = 10_000


def _qid(label: str, panel: str) -> str:
    return _key(label if panel == PANEL_NAMES[0] else f"{panel}/{label}")


def probes(taxonomy: list[Query]) -> list[Query]:
    """Reuse the unchanged v0.1 prompts and class judgements, hiding class names from the index."""
    classes = {q.key: q for q in taxonomy}
    if len(taxonomy) != 50 or classes.keys() != {_key(row[0]) for row in SCENES}:
        raise ValueError("Expected all 50 ESC-50 classes")
    targets = {t.doc for q in taxonomy for t in q.targets}
    if len(targets) != 1600 or any(len(q.targets) != 32 for q in taxonomy):
        raise ValueError("Expected 32 disjoint candidate files per class")
    queries = list(taxonomy)
    for i, lang in enumerate(PANEL_NAMES[1:], 1):
        for row in SCENES:
            source = classes[_key(row[0])]
            queries.append(replace(source, key=_qid(row[0], lang), group=lang, text=row[i]))
    return queries


def fingerprints(docs: list[Document], audio: list[Query], queries: list[Query]) -> dict:
    return {
        "queries": hashlib.sha256(
            json.dumps(SCENES, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest(),
        "index": _fingerprint(docs, audio),
        "full": _fingerprint(docs, queries),
        **{
            lang: _fingerprint(docs, [q for q in queries if q.group == lang])
            for lang in PANEL_NAMES
        },
    }


FROZEN = {
    "queries": "aa8b319d8c94a4cdf28291343d9560caca3151ec89c1a42959078239dc100346",
    "index": "9e104ba4b2f53be8c7318290d8f96f047d737a7a65e4e70e9c3dec84de8ef5d1",
    "full": "f664a7306658b55964992f7ba41d91e73251c37dbe4eaa8ead8eda41fa83d1e0",
    "text_to_audio": "129cc028be70dc9daaaeed86780e53bcd73b633e655935a9fa8f62c53764520d",
    "en": "1cc2804ce8b4d66d424832d3b23a6acca3994b1dfbac6a1d0df988d6cd8508b3",
    "zh": "737b7cd30e6cfe5181f87d35d94482187de53f4b02f606ff1dafbc19985bbd1e",
}


def evaluate(data: Path, index: Path | None) -> dict:
    with tempfile.TemporaryDirectory(prefix="audio-eval-") as temp:
        scratch = Path(temp)
        docs, audio = esc50(data, scratch, 1)
        queries = probes(esc50_taxonomy(data, docs))
        if fingerprints(docs, audio, queries) != FROZEN:
            raise ValueError("Unexpected ESC-50 source or query panel")
        if index is None:
            return FROZEN
        mode = os.getenv("OMNIMIND_AUDIO_MODE", "off")
        if mode not in {"off", "clap", "hybrid"}:
            raise ValueError("Unsupported audio mode")
        report = run(
            index,
            docs,
            queries,
            index_queries=audio,
            suite="esc50",
            modes=["hybrid"],
            k=10,
            threshold=0.5,
            seed=SEED,
            bootstrap=SAMPLES,
            qa=False,
            trace=True,
            details={
                "task": "text_to_audio_v2",
                "fold": 1,
                "audio_mode": mode,
                "translation_configured": bool(os.getenv("OMNIMIND_TRANSLATION_PATH")),
                "fingerprints": FROZEN,
            },
        )
        if report["index"]["segments"] != 1846 or report["fingerprint"] != FROZEN["full"]:
            raise ValueError("Unexpected segmentation or query set")
        if mode != "off":
            uri = (index / "catalog.sqlite3").resolve().as_uri() + "?mode=ro"
            with closing(sqlite3.connect(uri, uri=True)) as db:
                rows = db.execute(
                    "SELECT encoder, count(*), count(vec) FROM audio_vectors GROUP BY encoder"
                ).fetchall()
            if len(rows) != 1 or rows[0][1] != 1846:
                raise ValueError("Incomplete or mixed sound index")
            report["index"].update(sound_encoder=rows[0][0], sound_vectors=rows[0][2])
        return report


def _breakdown(report: dict) -> dict:
    """Order every panel by the same 50 class IDs before class-level resampling."""
    if (
        report.get("fingerprint") != FROZEN["full"]
        or report.get("details", {}).get("fingerprints") != FROZEN
        or report.get("index", {}).get("segments") != 1846
        or report.get("rank_unit") != "document"
        or report.get("documents") != 1600
        or report.get("k") != 10
        or report.get("candidates") != 50
        or report.get("seed") != SEED
    ):
        raise ValueError("Incompatible audio evaluation protocol")
    records = report.get("trace", {}).get("retrieval", {}).get("hybrid", [])
    by_id = {r["id"]: r for r in records}
    if len(records) != 150 or len(by_id) != 150:
        raise ValueError("Need a complete --trace report")
    panels = {}
    for panel in PANEL_NAMES:
        ordered = [by_id.get(_qid(label, panel)) for label, _, _ in SCENES]
        if any(row is None or row["group"] != panel for row in ordered):
            raise ValueError("Missing or misplaced query")
        panels[panel] = {metric: [row["scores"][metric] for row in ordered] for metric in METRICS}
    panels["natural"] = {
        metric: [
            (en + zh) * 0.5
            for en, zh in zip(panels["en"][metric], panels["zh"][metric], strict=True)
        ]
        for metric in METRICS
    }
    return panels


def summary(report: dict) -> dict:
    """Export aggregate metrics only. Keep local ranked IDs out of version control."""
    panels = _breakdown(report)
    return {
        "fingerprint": FROZEN["full"],
        "index": report["index"],
        "system": report["system"],
        "details": report["details"],
        "documents": report["documents"],
        "classes": len(SCENES),
        "queries": 150,
        "k": 10,
        "candidates": 50,
        "rank_unit": "document",
        "seed": SEED,
        "primary": "natural/ndcg@k",
        "scores": {
            panel: {m: round(statistics.fmean(values), 6) for m, values in scores.items()}
            for panel, scores in panels.items()
        },
    }


def contrast(candidate: dict, reference: dict) -> dict:
    a, b = _breakdown(candidate), _breakdown(reference)

    def rankings(report):
        return {
            row["id"]: tuple(hit["doc"] for hit in row["top"])
            for row in report["trace"]["retrieval"]["hybrid"]
        }

    left, right = rankings(candidate), rankings(reference)
    changed = {}
    for panel in a:
        groups = ("en", "zh") if panel == "natural" else (panel,)
        ids = [_qid(label, group) for label, _, _ in SCENES for group in groups]
        changed[panel] = {
            "queries": len(ids),
            "different_first_doc": sum(left[key][:1] != right[key][:1] for key in ids),
            "different_top10_order_or_content": sum(left[key] != right[key] for key in ids),
            "different_top10_set": sum(set(left[key]) != set(right[key]) for key in ids),
        }
    return {
        "fingerprint": FROZEN["full"],
        "classes": len(SCENES),
        "ranking_changes": changed,
        "resampling_unit": "class",
        "bootstrap_samples": SAMPLES,
        "seed": SEED,
        "candidate_minus_reference": {
            panel: {
                metric: paired_delta(values, b[panel][metric], SAMPLES, SEED)
                for metric, values in scores.items()
            }
            for panel, scores in a.items()
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--data", type=Path, help="ESC-50 root. Omit --index-dir to verify only.")
    source.add_argument("--report", type=Path, help="Existing --trace report")
    parser.add_argument("--reference", type=Path, help="Compare against another --trace report")
    parser.add_argument("--index-dir", type=Path, help="Dedicated benchmark-only index")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--trace", action="store_true", help="Include rankings in local output")
    args = parser.parse_args()
    if args.report and (args.index_dir or args.trace):
        parser.error("Use --index-dir and --trace only for fresh runs")
    if args.reference and not args.report:
        parser.error("Use --reference with --report")
    if args.trace and not (args.output and args.index_dir):
        parser.error("--trace requires --output and --index-dir")
    if args.output and args.output.resolve() in {
        p.resolve() for p in (args.reference, args.report) if p
    }:
        parser.error("Do not overwrite a trace with a summary")
    result = (
        json.loads(args.report.read_text(encoding="utf-8"))
        if args.report
        else evaluate(args.data, args.index_dir)
    )
    if args.reference:
        payload = contrast(result, json.loads(args.reference.read_text(encoding="utf-8")))
    elif args.report or args.index_dir:
        payload = summary(result)
    else:
        payload = result
    print(json.dumps(payload, indent=2, sort_keys=True))
    if args.output:
        args.output.parent.mkdir(exist_ok=True, parents=True)
        args.output.write_text(
            json.dumps(result if args.trace else payload, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )


if __name__ == "__main__":
    main()
