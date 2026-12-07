import csv
import json
import os
from collections import Counter
from pathlib import Path

LISTING = Path("data/adverse_events.csv")


def describe(event: dict[str, str]) -> dict[str, str | int | bool]:
    return {
        "subject": event["USUBJID"],
        "term": event["AETERM"],
        "grade": int(event["AETOXGR"]),
        "serious": event["AESER"] == "Y",
        "relatedness": event["AEREL"],
        "outcome": event["AEOUT"],
    }


def main() -> None:
    with LISTING.open(newline="", encoding="utf-8") as handle:
        events = [describe(row) for row in csv.DictReader(handle)]

    grade_counts = Counter(event["grade"] for event in events)
    summary = {
        "source": str(LISTING),
        "totalEvents": len(events),
        "subjects": len({event["subject"] for event in events}),
        "eventsByGrade": {f"Grade {grade}": grade_counts[grade] for grade in sorted(grade_counts)},
        "seriousEvents": [event for event in events if event["serious"] is True],
        "gradeThreeOrHigher": [event for event in events if event["grade"] >= 3],
        "fatalEvents": [event for event in events if event["grade"] == 5],
    }

    output_dir = Path(os.environ["FORCE_OUTPUT_DIR"])
    (output_dir / "result.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
