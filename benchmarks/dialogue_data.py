"""Offline loader for MultiDoc2Dial v1.0 validation (Feng et al., EMNLP 2021).

Place the original multidoc2dial.zip in a private directory and pass it as --root.
The archive is linked by both the project and the IBM Hugging Face builder.
Neither an external dataset script nor a network connection is needed to load it.

https://doc2dial.github.io/multidoc2dial/data_readme.html
https://huggingface.co/datasets/IBM/multidoc2dial/tree/1108a969d076f04c7367f0c2427d1c5d6d6bdaa0

The card's metadata says Apache-2.0, while its Licensing Information says CC BY
3.0. Check the original terms before use. Only aggregate counts are printed.

Annotation limits
-----------------
The previous agent's reference is an oracle supplied by the dataset. There is
no guarantee that a user saw a citation. This is an idealized prior answer
with known grounding. Pass only question and previous to a retrieval system.
Use gold, transition and the comparison properties only during scoring. A
document change is observable from the annotations. It need not indicate a
change of topic. A grounded agent turn can itself ask a follow-up question.
The transition compares adjacent agent turns. The switch counts also track
whether any new target document has already appeared in the same dialogue's
earlier grounded agent turns.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

URL = "https://doc2dial.github.io/multidoc2dial/file/multidoc2dial.zip"
REVISION = "6b7565989ad14858ee2c7498b605dc6d32ffe9e0"  # doc2dial/multidoc2dial
ARCHIVE_BYTES = 6_868_509
ARCHIVE_SHA256 = "f0c034c249663d7b3cb08b19cf2cc2c3d101372485be982621d4711931a1ce00"
MEMBERS = {
    "multidoc2dial/multidoc2dial_doc.json": (
        46_216_321,
        "7205be05b7c260fd3c0eda4d98a4abddf7af66c364238f1be509aa139414012d",
    ),
    "multidoc2dial/multidoc2dial_dial_validation.json": (
        6_940_151,
        "ce063938b53d96f6128275d76c0ba967a435e3d865d011aaeb6461c2538b2ce4",
    ),
}
TRANSITIONS = (
    "first",
    "no_previous",
    "same_document",
    "switched_document",
    "mixed",
    "no_reply",
    "no_solution",
    "no_gold",
)


@dataclass(frozen=True, slots=True)
class Span:
    """Half-open Unicode offsets into Dataset.documents[doc_id]."""

    doc_id: str
    start: int
    end: int


@dataclass(frozen=True, slots=True)
class Turn:
    """One original user turn. Gold and all comparison fields are scoring-only."""

    dialogue_id: str
    turn_id: int
    question: str
    previous: tuple[Span, ...]
    gold: tuple[Span, ...]
    transition: str

    @property
    def same_span(self) -> bool:
        """True if any exact span occurs in both adjacent agent turns."""
        return not set(self.previous).isdisjoint(self.gold)

    @property
    def new_document(self) -> bool:
        """True if a grounded follow-up introduces a document absent from its predecessor."""
        before = {span.doc_id for span in self.previous}
        return bool(before) and any(span.doc_id not in before for span in self.gold)


@dataclass(frozen=True, slots=True)
class Dataset:
    documents: dict[str, str]
    turns: tuple[Turn, ...]
    counts: dict[str, int]


def _document(row):
    """Release HTML and repeated section text while decoding the document inventory."""
    if "doc_text" not in row:
        return row
    key, body = row["doc_id"], row["doc_text"]
    spans = {}
    for sid, item in row["spans"].items():
        start, end = item["start_sp"], item["end_sp"]
        if (
            sid != item["id_sp"]
            or type(start) is not int
            or type(end) is not int
            or not 0 <= start < end <= len(body)
            or body[start:end] != item["text_sp"]
        ):
            raise ValueError("Document span ID, bounds or source text mismatch")
        spans[sid] = Span(key, start, end)
    return key, row["domain"], body, spans


def _grounding(turn, domain, anchors):
    """Keep each original span separately. Never fill gaps between references."""
    spans = []
    for ref in turn["references"]:
        try:
            spans.append(anchors[domain, ref["doc_id"]][ref["id_sp"]])
        except KeyError as exc:
            raise ValueError("Unresolved source reference") from exc
    # The annotations for no-solution responses can still point at a document.
    # Match the official default exclusion even when a reference is present.
    if turn["role"] != "agent" or turn["da"] == "respond_no_solution":
        return ()
    return tuple(spans)


def _transition(index, reply, previous, gold):
    if not reply or reply["role"] != "agent":
        return "no_reply"
    if reply["da"] == "respond_no_solution":
        return "no_solution"
    if not gold:
        return "no_gold"
    if index == 0:
        return "first"
    if not previous:
        return "no_previous"
    old = {span.doc_id for span in previous}
    new = {span.doc_id for span in gold}
    if new == old:
        return "same_document"
    return "switched_document" if old.isdisjoint(new) else "mixed"


def _parse(documents: bytes, dialogues: bytes) -> Dataset:
    texts, anchors, turns = {}, {}, []
    counts = Counter(dict.fromkeys(TRANSITIONS, 0))
    raw = json.loads(documents, object_hook=_document)["doc_data"]
    for domain, group in raw.items():
        for doc_id, (key, source, body, spans) in group.items():
            if not doc_id or key != doc_id or source != domain or doc_id in texts:
                raise ValueError("Duplicate or inconsistent document identity")
            texts[doc_id] = body
            anchors[domain, doc_id] = spans
            counts["spans"] += len(spans)
    counts.update(
        documents=len(texts),
        document_chars=sum(map(len, texts.values())),
        domains=len(raw),
    )
    seen = set()
    for domain, group in json.loads(dialogues)["dial_data"].items():
        for dialogue in group:
            did, rows = dialogue["dial_id"], dialogue["turns"]
            if not did or did in seen or not rows:
                raise ValueError("Duplicate or empty dialogue")
            seen.add(did)
            grounded = []
            for i, row in enumerate(rows, 1):
                if (
                    type(row["turn_id"]) is not int
                    or row["turn_id"] != i
                    or row["role"] not in ("user", "agent")
                ):
                    raise ValueError("Invalid dialogue order or role")
                grounded.append(_grounding(row, domain, anchors))
                counts[row["role"] + "_turns"] += 1
            earlier_docs = set()
            for i, user in enumerate(rows):
                if user["role"] != "user":
                    earlier_docs.update(span.doc_id for span in grounded[i])
                    continue
                # Never skip over a user, a missing answer or a failed agent reply.
                previous = grounded[i - 1] if i else ()
                reply = rows[i + 1] if i + 1 < len(rows) else None
                gold = grounded[i + 1] if reply else ()
                label = _transition(i, reply, previous, gold)
                question = user["utterance"]
                item = Turn(did, user["turn_id"], question, previous, gold, label)
                turns.append(item)
                counts[label] += 1
                counts["user_chars"] += len(question)
                if label == "no_reply":
                    counts["next_user" if reply else "end_of_dialogue"] += 1
                elif label == "no_previous":
                    prior = rows[i - 1]
                    if prior["role"] == "user":
                        counts["previous_user"] += 1
                    elif prior["da"] == "respond_no_solution":
                        counts["previous_no_solution"] += 1
                    else:
                        counts["previous_without_references"] += 1
                elif label == "switched_document":
                    revisited = any(span.doc_id in earlier_docs for span in gold)
                    counts["switch_to_seen" if revisited else "switch_to_unseen"] += 1
                if not gold:
                    counts["excluded"] += 1
                    continue
                counts["scorable"] += 1
                counts["gold_spans"] += len(gold)
                counts["gold_chars"] += sum(span.end - span.start for span in gold)
                counts["multiple_gold_spans"] += len(gold) > 1
                counts["agent_questions"] += reply["da"].startswith("query_")
                counts["user_questions"] += user["da"].startswith("query_")
                counts["with_previous"] += bool(previous)
                counts["same_span"] += item.same_span
                counts["same_document_new_spans"] += label == "same_document" and not item.same_span
    counts["dialogues"] = len(seen)
    return Dataset(texts, tuple(turns), dict(sorted(counts.items())))


def load(root: Path) -> Dataset:
    """Verify the pinned archive, then decode only the corpus and validation dialogues."""
    path = Path(root) / "multidoc2dial.zip"
    with path.open("rb") as source:
        if (
            path.stat().st_size != ARCHIVE_BYTES
            or hashlib.file_digest(source, "sha256").hexdigest() != ARCHIVE_SHA256
        ):
            raise ValueError("Unexpected MultiDoc2Dial archive size or SHA-256")
        source.seek(0)
        with zipfile.ZipFile(source) as archive:
            parts = []
            for name, (size, expected) in MEMBERS.items():
                info = archive.getinfo(name)
                if info.file_size != size:
                    raise ValueError("Unexpected MultiDoc2Dial member size")
                data = archive.read(info)
                if hashlib.sha256(data).hexdigest() != expected:
                    raise ValueError("Unexpected MultiDoc2Dial member SHA-256")
                parts.append(data)
    result = _parse(*parts)
    expected = {
        "documents": 488,
        "spans": 35_659,
        "dialogues": 661,
        "user_turns": 4_496,
        "agent_turns": 4_699,
        "scorable": 4_201,
        "excluded": 295,
    }
    if any(result.counts.get(key) != n for key, n in expected.items()):
        raise ValueError("Unexpected MultiDoc2Dial validation inventory")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(load(args.root).counts, indent=2))


if __name__ == "__main__":
    main()
