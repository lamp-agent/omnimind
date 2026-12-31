"""Independent synthetic Chinese support tickets for an actor-scoped transfer run."""

from __future__ import annotations

from pathlib import Path

TAGS = ("Nivor-L6", "v4.8.2")

CASES = {
    "current": ("customer-42", "JP-63", "consistent", ("feed-station",), "重新配对纸卷传感器"),
    "missing": ("customer-42", "JP-68", "insufficient", ("feed-station",), "证据不足"),
    "conflict": ("customer-42", "JP-52", "conflict", ("bench-note", "service-leaflet"), "冲突"),
    "absent": ("customer-42", "JP-47", "empty", (), "未找到"),
    "other_actor": ("customer-84", "JP-63", "consistent", ("branch-checklist",), "校准走纸标尺"),
}

QUESTIONS = {
    "current": "换了一卷标签纸，Nivor-L6 上就出现了 JP-63。固件还是 v4.8.2，该怎么处理？",
    "missing": "屏幕显示 JP-68，机器是 Nivor-L6，固件版本 v4.8.2。手册里写的处理办法是什么？",
    "conflict": "固件 v4.8.2 的 Nivor-L6 打完一张就停，提示 JP-52，我该怎么排查？",
    "absent": "帮我查一下，Nivor-L6 在 v4.8.2 下报 JP-47 时应该怎么做？",
    "other_actor": "这边的 Nivor-L6 用的是 v4.8.2，换纸后报错 JP-63，怎么办？",
}

ACTIONS = {
    "feed-station": "重新配对纸卷传感器",
    "bench-note": "关闭逐张确认",
    "service-leaflet": "启用逐张确认",
    "branch-checklist": "校准走纸标尺",
}


def seed(library, home: Path, support):
    """Index the synthetic documents and bind independent expectations to evidence IDs."""
    from omnimind.types import Principal

    primary, secondary = "customer-42", "customer-84"
    field = support.FIELD

    def publish(title, body, *, actor=primary, tags=TAGS):
        owner = Principal(support.ACTORS[actor], frozenset({"*"}), True)
        path = home / "transfer-entry.txt"
        path.write_text(body, encoding="utf8", newline="\n")
        doc = library.ingest(
            owner,
            path,
            support.COLLECTION,
            source=title + ".txt",
            title=title,
            tags=list(tags),
        )
        (hit,) = library.segments(owner, doc["id"])
        return hit

    def record(code, symptom, action=None, *, tags=TAGS):
        lines = [
            f"型号: {tags[0]}",
            f"固件版本: {tags[1]}",
            f"故障码: {code}",
            f"现象: {symptom}",
        ]
        if action is not None:
            lines.append(f"{field}: {action}")
        return "\n".join(lines)

    excluded = []

    def distractor(title, code, symptom, action, *, actor=primary, tags=TAGS):
        hit = publish(title, record(code, symptom, action, tags=tags), actor=actor, tags=tags)
        excluded.extend([hit["id"], hit["document_id"], action])

    # Replace a previously published revision under exactly the same source and tags.
    distractor("feed-station", "JP-63", "换卷后纸张未识别", "切换卷芯规格")
    distractor("roller-offset", "JP-630", "送纸辊偏移", "复位导纸挡板")
    distractor("buffer-alert", "JP-470", "任务队列已满", "查看队列明细")
    distractor(
        "indicator-change",
        "JP-47",
        "进纸指示灯闪烁",
        "重选进纸托盘",
        tags=("Nivor-L6", "v4.8.3"),
    )
    distractor("branch-batch", "JP-47", "批次显示异常", "更新批次模板", actor=secondary)

    # The first record on this page has a symptom only. Its neighbour owns the remedy.
    main = "\n\n".join(
        [
            record("JP-68", "进纸时标签边缘有褶皱"),
            record("JP-63", "换卷后纸张未识别", "重新配对纸卷传感器"),
        ]
    )
    passages = {
        "feed-station": publish("feed-station", main),
        "bench-note": publish("bench-note", record("JP-52", "每张打印后暂停", "关闭逐张确认")),
        "service-leaflet": publish(
            "service-leaflet", record("JP-52", "每张打印后暂停", "启用逐张确认")
        ),
        "branch-checklist": publish(
            "branch-checklist", record("JP-63", "换卷后纸张未识别", "校准走纸标尺"), actor=secondary
        ),
    }

    tickets = []
    for name, (actor, code, status, entries, decision) in CASES.items():
        forbidden = list(excluded)
        for title, hit in passages.items():
            owner = secondary if title == "branch-checklist" else primary
            if support.ACTORS[actor] != support.ACTORS[owner]:
                forbidden.extend([hit["id"], hit["document_id"], ACTIONS[title]])
        refs = {passages[title]["id"]: passages[title] for title in entries}
        tickets.append(
            support.Ticket(
                name,
                actor,
                code,
                status,
                decision,
                refs,
                forbidden,
                question=QUESTIONS[name],
                tags=TAGS,
                actions=ACTIONS.copy(),
            )
        )
    return tickets
