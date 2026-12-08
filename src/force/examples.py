from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from force.draft import KIND_LABELS, Draft, DraftReturn, DraftStep, inputs_from_text, routes_from_text, slugify, to_workflow
from force.new import write_workflow

SCREENSHOTS = Path(__file__).parent / "screenshots"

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
    Example(
        summary="An agent is shown a whole folder, with a script counting what is in it first.",
        prompt="Look at the folder I give you. Count the files by type, then have an agent describe what the folder holds and which files matter most. I review the description.",
        try_with={"folder": "study-files"},
        files={
            "study-files/readme.md": "Outputs for the interim analysis. Tables are final; listings are draft.\n",
            "study-files/tables/t14-1-1.txt": "Table 14.1.1 Demographics\nN=120, mean age 54.2\n",
            "study-files/listings/l16-2-7.txt": "Listing 16.2.7 Adverse Events (DRAFT)\n001 Nausea Grade 1\n",
        },
        prepared={"Describe Folder": {
            "overview": "Interim analysis outputs: one final demographics table and one draft adverse event listing, with a readme stating which is which.",
            "notable_files": ["readme.md", "tables/t14-1-1.txt"],
        }},
        draft=Draft(
            title="Folder Digest",
            description="Describes what a folder holds.",
            inputs=inputs_from_text("folder: path to a folder of text files"),
            steps=[
                DraftStep(kind="script", name="Count Files", description="Counts the files in the folder by type.", script=_script('''
files = [path for path in Path(given["folder"]).rglob("*") if path.is_file() and not path.name.startswith(".")]
by_type = {}
for path in files:
    kind = path.suffix or "no extension"
    by_type[kind] = by_type.get(kind, 0) + 1
finish({"files": len(files), "by_type": by_type, "bytes": sum(path.stat().st_size for path in files)})
''')),
                DraftStep(kind="agent", name="Describe Folder", description="Says what the folder holds and what matters in it.",
                          prompt="The input named folder is a folder path, and its listing and file contents are shown to you below. Say in two or three sentences what the folder holds, then name the files a newcomer should read first.",
                          returns=_returns(("overview", "string", "what the folder holds"), ("notable_files", "array", "files to read first"))),
                DraftStep(kind="review", name="Owner Review", description="You approve the description or send it back.", send_back_to="Describe Folder"),
            ],
        ),
    ),
    Example(
        summary="No files at all: a few words typed at the start, split by a script and handed to an agent.",
        prompt="Take three words I give you, trace where each one comes from, and say whether they share a root. I review the result.",
        try_with={"words": "kahwa coffee cafe"},
        prepared={"Trace Origins": {
            "origins": ["kahwa: Arabic qahwa", "coffee: via Turkish kahve and Dutch koffie, from Arabic qahwa", "cafe: French, from the same Turkish kahve"],
            "shared_root": "All three go back to Arabic qahwa.",
        }},
        draft=Draft(
            title="Word Origins",
            description="Traces the origins of a few words and whether they are related.",
            inputs=inputs_from_text("words: the words to compare, separated by spaces"),
            steps=[
                DraftStep(kind="script", name="Split Words", description="Separates the words you typed.", script=_script('''
words = [word.strip(",;") for word in given["words"].split() if word.strip(",;") != ""]
finish({"words": words, "count": len(words)})
''')),
                DraftStep(kind="agent", name="Trace Origins", description="Traces each word's origin and what they share.",
                          prompt="For each word in steps, give its origin in one line. Then say in one sentence whether the words share a root. Say so plainly when an origin is uncertain.",
                          returns=_returns(("origins", "array", "one line per word"), ("shared_root", "string", "whether and how the words are related"))),
                DraftStep(kind="review", name="Your Review", description="You approve the result or send it back.", send_back_to="Trace Origins"),
            ],
        ),
    ),
    Example(
        summary="An SDTM delivery checked by a script, summarised by an agent, and accepted or sent back for corrected datasets. The checks are a small illustrative set written in Python, not the CDISC CORE engine.",
        prompt="Check the SDTM datasets in the folder I give you for conformance problems: required variables, subjects missing from DM, ISO 8601 dates and controlled terminology. Have an agent write a conformance summary, then a reviewer accepts it or asks for corrected datasets, which runs the checks again.",
        try_with={"datasets": "sdtm"},
        files={
            "sdtm/dm.csv": "STUDYID,DOMAIN,USUBJID,SUBJID,SEX,RFSTDTC\nFRC-101,DM,FRC-101-001,001,F,2026-01-12\nFRC-101,DM,FRC-101-002,002,M,2026-01-14\nFRC-101,DM,FRC-101-003,003,X,2026-01-15\n",
            "sdtm/ae.csv": "STUDYID,DOMAIN,USUBJID,AESEQ,AETERM,AESEV,AESTDTC\nFRC-101,AE,FRC-101-001,1,Nausea,MILD,2026-02-01\nFRC-101,AE,FRC-101-002,1,Febrile neutropenia,SEVERE,14/02/2026\nFRC-101,AE,FRC-101-009,1,Headache,Moderate,2026-02-20\n",
        },
        prepared={"Write Conformance Summary": {
            "summary": "Two datasets were checked against a small set of SDTMIG 3.4 style rules and four issues were found: one subject in AE is missing from DM, one AE start date is not ISO 8601, and two values are outside controlled terminology (SEX and AESEV).",
            "blocking": ["AE subject FRC-101-009 is not in DM", "AESTDTC 14/02/2026 is not ISO 8601"],
            "recommendation": "Request corrected datasets.",
        }},
        draft=Draft(
            title="SDTM Conformance Check",
            description="Checks SDTM datasets for conformance problems and has a reviewer accept the report or ask for corrected data.",
            inputs=inputs_from_text("datasets: path to a folder with one CSV per SDTM domain, named after it (dm.csv, ae.csv)"),
            steps=[
                DraftStep(kind="script", name="Validate Datasets", description="Runs the conformance checks on every dataset in the folder.", script=_script('''
import re

REQUIRED = {
    "DM": ["STUDYID", "DOMAIN", "USUBJID", "SUBJID", "SEX"],
    "AE": ["STUDYID", "DOMAIN", "USUBJID", "AESEQ", "AETERM"],
}
TERMS = {"SEX": {"M", "F", "U", "UNDIFFERENTIATED"}, "AESEV": {"MILD", "MODERATE", "SEVERE"}}
ISO_DATE = re.compile(r"\\d{4}(-\\d{2}(-\\d{2}(T\\d{2}:\\d{2}(:\\d{2})?)?)?)?")

datasets = {}
for path in sorted(Path(given["datasets"]).glob("*.csv")):
    datasets[path.stem.upper()] = list(csv.DictReader(open(path, encoding="utf-8")))

issues = []


def issue(rule, dataset, row, message):
    issues.append({"rule": rule, "dataset": dataset, "row": row, "message": message})


subjects = {row.get("USUBJID") for row in datasets.get("DM", [])}
for domain, rows in datasets.items():
    columns = list(rows[0].keys()) if len(rows) > 0 else []
    for variable in REQUIRED.get(domain, ["STUDYID", "DOMAIN", "USUBJID"]):
        if variable not in columns:
            issue("required-variable", domain, None, f"{variable} is missing")
    seen = set()
    for number, row in enumerate(rows, start=2):
        if row.get("DOMAIN") not in (None, domain):
            issue("domain-matches-file", domain, number, f"DOMAIN is {row['DOMAIN']} in {domain.lower()}.csv")
        if domain != "DM" and "DM" in datasets and row.get("USUBJID") not in subjects:
            issue("subject-in-dm", domain, number, f"{row.get('USUBJID')} is not in DM")
        for variable, value in row.items():
            if variable.endswith("DTC") and value != "" and ISO_DATE.fullmatch(value) is None:
                issue("iso-8601-date", domain, number, f"{variable} is {value}")
            if variable in TERMS and value != "" and value not in TERMS[variable]:
                issue("controlled-terminology", domain, number, f"{variable} is {value}")
        sequence = next((name for name in row if name.endswith("SEQ")), None)
        if sequence is not None:
            key = (row.get("USUBJID"), row[sequence])
            if key in seen:
                issue("unique-sequence", domain, number, f"{sequence} {row[sequence]} repeats for {row.get('USUBJID')}")
            seen.add(key)

by_rule = {}
for found in issues:
    by_rule.setdefault((found["rule"], found["dataset"]), []).append(found["message"])
finish({
    "standard": "SDTMIG",
    "version": "3.4",
    "datasets": [{"name": name, "records": len(rows)} for name, rows in datasets.items()],
    "issueCount": len(issues),
    "issueSummary": [{"rule": rule, "dataset": dataset, "count": len(messages), "examples": messages[:3]} for (rule, dataset), messages in by_rule.items()],
    "issues": issues,
    "notes": ["Illustrative checks only. This is not the CDISC CORE rules engine."],
})
''')),
                DraftStep(kind="agent", name="Write Conformance Summary", description="Turns the issue list into a short conformance summary.",
                          prompt="Write a conformance summary from the validation result in steps: how many datasets were checked, how many issues were found, and what kinds. List the issues that would block a submission. Recommend either accepting the delivery or requesting corrected datasets. Use only what the result contains.",
                          returns=_returns(("summary", "string", "the conformance summary"), ("blocking", "array", "issues that block acceptance"), ("recommendation", "string", "accept, or request corrected datasets"))),
                DraftStep(kind="review", name="Review Conformance Report", description="Accept the delivery, or send it back once the datasets are corrected so the checks run again.",
                          send_back_to="Validate Datasets"),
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
        "Each example is a complete workflow that ships with Force. Copy one into your folder and it runs at once, "
        "with sample data and a prepared agent reply, so you need no model key to try it. "
        "`force example` on its own lists them."
    ]
    for example in EXAMPLES:
        draft = example.draft
        values = " ".join(f'--set {name}="{value}"' for name, value in example.try_with.items())
        parts.append(f"### {draft.title}")
        parts.append(example.summary)
        if (SCREENSHOTS / f"example-{example.slug}.svg").exists():
            parts.append(f"![{draft.title} on the home screen](screenshots/example-{example.slug}.svg)")
        parts.append(f"```bash\nforce example {example.slug}\n```")
        parts.append(f"```bash\nforce run {example.slug}/workflow.wd.json {values}\n```")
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
