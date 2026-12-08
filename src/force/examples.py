from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from force.draft import KIND_LABELS, Draft, DraftReturn, DraftStep, inputs_from_text, routes_from_text, slugify, to_workflow
from force.new import write_workflow

HEADER = '''import csv
import json
import os
from pathlib import Path

context = json.loads(Path(os.environ["FORCE_INPUT"]).read_text(encoding="utf-8"))
given = context.get("input", {})
steps = context.get("steps", {})


def finish(result):
    (Path(os.environ["FORCE_OUTPUT_DIR"]) / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")


'''


def _script(body: str) -> str:
    return HEADER + body.strip() + "\n"


def _returns(*fields: tuple[str, str, str]) -> list[DraftReturn]:
    return [DraftReturn(name=name, type=kind, description=description) for name, kind, description in fields]  # type: ignore[arg-type]


@dataclass
class Example:
    summary: str
    prompt: str
    draft: Draft
    try_with: dict[str, str]
    files: dict[str, str] = field(default_factory=dict)
    prepared: dict[str, dict[str, Any]] = field(default_factory=dict)

    @property
    def slug(self) -> str:
        return slugify(self.draft.title)


PREPARED = {"confidence": 0.8, "confidence_rationale": "Prepared example output; no model was called."}

EXAMPLES: list[Example] = [
    Example(
        summary="The simplest shape: a script prepares numbers, an agent writes about them, a person signs off.",
        prompt="Read the adverse event listing I give you, count events by CTCAE grade, draft a short safety narrative, and have a medic review it.",
        try_with={"listing": "events.csv"},
        files={"events.csv": "subject,event,grade\n001,Nausea,1\n002,Febrile neutropenia,4\n003,ALT increased,3\n004,Headache,1\n"},
        prepared={"Draft Safety Narrative": {
            "narrative": "Four adverse events were reported in four subjects. Two were Grade 3 or higher: febrile neutropenia (Grade 4) in subject 002 and ALT increased (Grade 3) in subject 003.",
            "events_requiring_attention": ["002 Febrile neutropenia (Grade 4)", "003 ALT increased (Grade 3)"],
        }},
        draft=Draft(
            title="Adverse Event Triage",
            description="Summarises an adverse event listing and drafts a safety narrative for medical review.",
            inputs=inputs_from_text("listing: path to a CSV with the columns subject, event, grade"),
            steps=[
                DraftStep(kind="script", name="Summarise Events", description="Counts the events by CTCAE grade.", script=_script('''
rows = list(csv.DictReader(open(given["listing"], encoding="utf-8")))
by_grade = {}
for row in rows:
    by_grade[row["grade"]] = by_grade.get(row["grade"], 0) + 1
finish({
    "total": len(rows),
    "by_grade": by_grade,
    "highest_grade": max(int(row["grade"]) for row in rows),
    "grade_3_or_higher": [row for row in rows if int(row["grade"]) >= 3],
})
''')),
                DraftStep(kind="agent", name="Draft Safety Narrative", description="Writes a short narrative of the events that matter.",
                          prompt="Write a factual safety narrative of three or four sentences from the summary in steps. Name every Grade 3 or higher event with its subject. Do not speculate about causes.",
                          returns=_returns(("narrative", "string", "the narrative"), ("events_requiring_attention", "array", "one line per Grade 3 or higher event"))),
                DraftStep(kind="review", name="Medical Review", description="A medic approves the narrative or sends it back.", send_back_to="Draft Safety Narrative"),
            ],
        ),
    ),
    Example(
        summary="A fork: the run takes one path when something needs a person, and a shorter one when nothing does.",
        prompt="Check the lab results I give you against their normal ranges. If any value is out of range, have an agent explain the flags and a clinician review them. Otherwise just record that all values were in range. Finish with a summary either way.",
        try_with={"labs": "labs.csv"},
        files={"labs.csv": "subject,test,value,low,high\n001,ALT,31,7,56\n002,ALT,212,7,56\n003,Neutrophils,0.4,1.5,8.0\n004,Creatinine,0.9,0.6,1.3\n"},
        prepared={"Explain Flags": {
            "explanation": "Two values are out of range. Subject 002 has ALT of 212, almost four times the upper limit. Subject 003 has neutrophils of 0.4, well below the lower limit.",
            "urgent": True,
        }},
        draft=Draft(
            title="Lab Value Check",
            description="Flags lab values outside their normal range and sends flagged results for clinical review.",
            inputs=inputs_from_text("labs: path to a CSV with the columns subject, test, value, low, high"),
            steps=[
                DraftStep(kind="script", name="Check Ranges", description="Finds the values outside their normal range.",
                          routes=routes_from_text("output.flagged > 0 -> Explain Flags\notherwise -> Record Clean Result"), script=_script('''
rows = list(csv.DictReader(open(given["labs"], encoding="utf-8")))
out_of_range = [row for row in rows if not float(row["low"]) <= float(row["value"]) <= float(row["high"])]
finish({"checked": len(rows), "flagged": len(out_of_range), "out_of_range": out_of_range})
''')),
                DraftStep(kind="agent", name="Explain Flags", description="Explains each flagged value in plain words.",
                          prompt="For each value in out_of_range, say in one sentence how far outside its range it is. Then say whether any of them looks urgent.",
                          returns=_returns(("explanation", "string", "what was flagged and by how much"), ("urgent", "boolean", "true if any value looks urgent"))),
                DraftStep(kind="review", name="Clinician Review", description="A clinician confirms the flags.", send_back_to="Explain Flags",
                          routes=routes_from_text("-> Final Summary")),
                DraftStep(kind="script", name="Record Clean Result", description="Records that every value was in range.", script=_script('''
finish({"note": "All values were within their normal range. No review was needed."})
''')),
                DraftStep(kind="script", name="Final Summary", description="Builds the closing summary for the report.", script=_script('''
checked = steps.get("check-ranges", {})
reviewed = "clinician-review" in steps
finish({
    "values_checked": checked.get("checked"),
    "values_flagged": checked.get("flagged"),
    "outcome": "Flags explained and reviewed by a clinician." if reviewed else "Nothing flagged.",
})
''')),
            ],
        ),
    ),
    Example(
        summary="An agent reads a file you point it at. No script is needed to load the data.",
        prompt="Read the document at the path I give you and write a short brief of it with the key points and any open questions. An editor reviews the brief.",
        try_with={"document": "protocol-notes.md"},
        files={"protocol-notes.md": "# Protocol amendment 3\n\nThe screening window moves from 14 to 21 days.\nECG is added at week 4.\nIt is not yet decided whether sites already enrolling need to re-consent subjects.\n"},
        prepared={"Write Brief": {
            "brief": "Amendment 3 widens the screening window to 21 days and adds an ECG at week 4.",
            "key_points": ["Screening window: 14 to 21 days", "New ECG at week 4"],
            "open_questions": ["Do enrolling sites need to re-consent subjects?"],
        }},
        draft=Draft(
            title="Document Brief",
            description="Turns one document into a reviewed brief.",
            inputs=inputs_from_text("document: path to a text or markdown file"),
            steps=[
                DraftStep(kind="agent", name="Write Brief", description="Reads the document and writes a brief.",
                          prompt="The input named document is a file path, and the file's contents are shown to you below. Write a brief of at most five sentences, list the key points, and list anything the document leaves undecided.",
                          returns=_returns(("brief", "string", "the brief"), ("key_points", "array", "the main points"), ("open_questions", "array", "what is left undecided"))),
                DraftStep(kind="review", name="Editor Review", description="An editor approves the brief or sends it back.", send_back_to="Write Brief"),
            ],
        ),
    ),
]


def find_example(name: str) -> Example | None:
    return next((example for example in EXAMPLES if name.lower() in {example.slug, example.draft.title.lower()}), None)


def write_example(example: Example, folder: Path) -> Path:
    """Write the example as a workflow you can run at once: its file, sample data and a prepared agent reply."""
    workflow = to_workflow(example.draft)
    ids = {step["name"]: step["id"] for step in workflow["steps"]}
    (folder / "simulated").mkdir(parents=True, exist_ok=True)
    for step_name, reply in example.prepared.items():
        (folder / "simulated" / f"{ids[step_name]}.json").write_text(json.dumps({**reply, **PREPARED}, indent=2) + "\n", encoding="utf-8")
    for name, content in example.files.items():
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(content, encoding="utf-8")
    return write_workflow(folder, workflow)


def _rule_text(step: DraftStep, route: Any) -> str:
    if route.when != "":
        return f"when `{route.when}` → {route.to}"
    has_condition = any(other.when != "" for other in step.routes)
    return f"otherwise → {route.to}" if has_condition else f"→ {route.to}"


def gallery_markdown() -> str:
    """The examples as a section of the guide, written from the same workflows 'force example' copies out."""
    parts = [
        "Each example is a complete workflow that ships with Force. Copy one into your Force folder and it runs at once, "
        "with sample data and a prepared agent reply, so you need no model key to try it. "
        "`force example` on its own lists them."
    ]
    for example in EXAMPLES:
        draft = example.draft
        values = " ".join(f'--set {name}="{value}"' for name, value in example.try_with.items())
        parts.append(f"### {draft.title}")
        parts.append(example.summary)
        parts.append(f"```bash\nforce example {example.slug}\n```")
        parts.append(f"Then open `force`, pick it and press `ctrl+r`. When it asks, give: {values.replace('--set ', '')}.")
        parts.append(f"**Or describe it to the AI:** {example.prompt}")
        asks = ", ".join(f"`{entry.name}` ({entry.description})" for entry in draft.inputs)
        parts.append(f"**Asks for:** {asks}")
        rows = ["| | Step | Kind | What it does | Where next |", "|---|---|---|---|---|"]
        for position, step in enumerate(draft.steps, start=1):
            following = draft.steps[position].name if position < len(draft.steps) else "done"
            rules = [_rule_text(step, route) for route in step.routes]
            if step.kind == "review":
                rules = [f"approve {rules[0] if len(rules) > 0 else '→ ' + following}", f"send back → {step.send_back_to}"]
            rows.append(f"| {position} | {step.name} | {KIND_LABELS[step.kind]} | {step.description} | {' · '.join(rules) or '→ ' + following} |")
        parts.append("\n".join(rows))
        if len(example.files) > 0:
            parts.append("**Sample data it comes with:** " + ", ".join(f"`{name}`" for name in example.files))
    return "\n\n".join(parts)
