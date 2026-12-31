"""Reopen every public development ticket and check the portable table fixtures."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from . import pdf_tables, tickets


def failures(support: dict, pdf: dict) -> list[str]:
    errors = []
    bound = support["methods"]["bound"]
    if not (
        support["protocol"] == tickets.PROTOCOL
        and support["input"] == "example"
        and support["split"] == "dev"
        and support["fixture_sha256"] == tickets.SHA256
        and support["groups"] == 2
        and bound["passed"] == bound["questions"] == 19
        and bound["questions_requiring_evidence"] == bound["questions_with_both_spans"] > 0
        and bound["false_answers"] == 0
        and bound["conflicts_with_evidence"] == bound["conflicts"] > 0
        and bound["correct_refusals"] == bound["nulls"] > 0
        and bound["answered_with_correct_evidence"] == bound["positives"] > 0
    ):
        errors.append("Check the development tickets, decisions and reopened evidence spans.")
    checks = support["revision_and_scope"]
    if not (
        checks["retired_readable"] == checks["retired_review_rejections"] > 0
        and checks["hidden_read_rejections"] == checks["hidden_review_rejections"] > 0
    ):
        errors.append("Recheck retired revisions and grants.")
    review = pdf["methods"]["review"]
    if not (
        pdf["protocol"] == "omnimind-pdf-tables-v1-embedded"
        and pdf["base_sha256"] == pdf_tables.DIGEST
        and pdf["font_sha256"] == pdf_tables.EMBEDDED_SHA256
        and pdf["correct_with_source_offsets_and_geometry"] == pdf["positive_queries"] == 48
        and review["correct"] == 48
        and review["rejected"] == pdf["controls"] == 48
        and review["false_answers"] == review["incorrect"] == review["missed"] == 0
    ):
        errors.append("Check the Chinese and English tables, refusals and citation coordinates.")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    dest = parser.parse_args().output_dir
    dest.mkdir(exist_ok=True, parents=True)
    results = {
        "tickets-dev": tickets.evaluate(split="dev"),
        "pdf-embedded": pdf_tables.evaluate(embed=True),
    }
    for name, panel in results.items():
        data = json.dumps(panel, sort_keys=True, allow_nan=False, indent=2)
        (dest / f"{name}.json").write_text(data + "\n", encoding="utf8", newline="\n")
    problems = failures(*results.values())
    if problems:
        parser.exit(1, "\n".join(problems) + "\n")
    print("Passed 19 development tickets, 48 PDF field and location checks and 48 refusals.")


if __name__ == "__main__":
    main()
