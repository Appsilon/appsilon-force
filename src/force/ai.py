from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from force.draft import STARTER_SCRIPT, Draft
from force.agentic import find_skills
from force.examples import EXAMPLES, find_example
from force.files import show_named
from force.executors import _model_key_is_available, _parse_json_object

DESIGNER_SYSTEM_PROMPT = f"""You design workflows for Force, a tool that runs a workflow on one person's machine.
A workflow is a short ordered list of steps. There are four kinds of step:

- "files": asks the person for files or a folder when the run starts and copies them into the run.
  Use it as the first step when the work is done on files the person hands over, such as datasets.
  Optionally list the file types to take in "accepted", for example [".xpt", ".csv"]. An agent step
  with a skill can then work on those files.
- "script": deterministic Python that prepares or checks data. Give the full code in "script".
  It must write a JSON object to result.json in the folder named by the FORCE_OUTPUT_DIR
  environment variable. It can read earlier results from the JSON file named by FORCE_INPUT,
  under the key "steps". Use only the Python standard library. Follow this shape:

{STARTER_SCRIPT}
- "agent": a language model does the work. Give its instructions in "prompt". The agent sees the
  results of all earlier steps. List every field it must return in "returns", each with a "name"
  (letters, digits, underscores), a "type" (string, number, integer, boolean, array or object) and
  a short "description". Force checks the reply against that list. Do not list confidence fields.
- "review": a person approves the previous work, sends it back, or rejects it. Set "send_back_to"
  to the exact name of the earlier step that should redo its work.

Inputs: if the workflow needs anything from the person running it (some words, a file path,
a study id), declare each one in "inputs" with a one-word "name" (letters, digits, underscores)
and a short "description". Force asks the person for them when the run starts. Never hardcode,
guess or leave placeholders for these values.
- A script reads them with: json.load(open(os.environ["FORCE_INPUT"]))["input"]["<name>"]
- An agent sees them under "input" in the JSON it is given; tell it which input to use.
- Values arrive as text. If one input holds several items, split it in a script.

Files and folders: when the request names a file or folder, you are shown what is in it below the
request. Declare an input for that path and give the path you were shown as the example in its
description. An agent step is shown the contents of any file or folder whose path is an input, or
is written in its prompt, so it can read the data directly. A script must open the path itself.

Branching: steps run in the order listed unless a step says otherwise. To branch, give a script or
agent step "routes", a list of {{"when": "<condition>", "to": "<exact step name>"}}. Conditions are
checked after the step finishes; if it is not true the next step in the list runs. A step may
have at most ONE route with a "when", so every fork has exactly two branches. For a three-way
decision, fork once and put the second decision on a later step. A route with no "when" always applies, which is how a branch skips ahead
to rejoin the main path. "to" can be "done" to finish the workflow. A condition can only use the
step's own result as output.<field> and the run's inputs as variables.<name>, with == != > >= < <=
&& || ! and brackets, for example: output.highest_grade >= 3 && variables.study == "FRC-101".
A review step may have one route with no "when": where to go after approval. Only branch when the
request calls for it.

Rules:
- Keep it small: usually two to five steps.
- Put a review after any agent step whose output matters.
- A review can never be the first step.
- Step names are short title-case labels and must be unique.
- Every step has a one-sentence "description" a non-engineer can understand.

Also write a "summary" for the person: two or three plain sentences saying what the workflow does
in order, where it forks and where a person reviews, and what it asks for when a run starts. When
you were asked to change an existing workflow, say what you changed instead. No markdown.

Reply with one JSON object and nothing else, in this shape:
{{"title": "...", "description": "...", "summary": "...",
"inputs": [{{"name": "...", "description": "...", "required": true}}], "steps": [{{"kind": "files|script|agent|review", "name": "...", "accepted": ["..."],
"description": "...", "prompt": "...", "returns": [{{"name": "...", "type": "string", "description": "..."}}],
"script": "...", "send_back_to": "...", "skills": ["..."], "routes": [{{"when": "...", "to": "..."}}]}}]}}
Leave out fields that do not apply to a step's kind."""


def generation_model(settings: dict[str, Any]) -> str | None:
    model = os.environ.get("FORCE_MODEL", "") or str(settings.get("model", ""))
    if model == "" or not _model_key_is_available(model):
        return None
    return model


def system_prompt(root: Path | None = None) -> str:
    """The designer's instructions, plus what is on this machine to draw on: the skills it can give a step and the bundled examples."""
    prompt = DESIGNER_SYSTEM_PROMPT
    skills = list(find_skills(root or Path.cwd()).values())[:40]
    if len(skills) > 0:
        listed = "\n".join(f"- {skill.name}: {skill.description[:200]}" for skill in skills)
        prompt += (
            "\n\nSkills: an agent step can be given skills, as \"skills\": [\"<name>\"]. A step with a skill does not just answer; it "
            "works with tools, running commands, using files and calling APIs on the person's machine, following the skill's "
            "instructions. Give a step a skill only when the request clearly needs what that skill does, and only from this list:\n"
            f"{listed}"
        )
    examples = "\n".join(f"- {example.slug}: {example.draft.title}. {example.summary}" for example in EXAMPLES)
    prompt += (
        "\n\nBundled examples: Force ships these complete workflows with sample data. If the person asks to load, open, show or "
        "start from one of them, do not draw a workflow. Reply with only {\"example\": \"<name>\"} using a name from this list:\n"
        f"{examples}"
    )
    return prompt


def build_messages(request: str, previous: Draft | None, root: Path | None = None) -> list[dict[str, str]]:
    file_text, _ = show_named([request], [root or Path.cwd()])
    if file_text != "":
        request = f"{request}\n\nFiles and folders named above, as they are on disk:\n\n{file_text}"
    if previous is None or len(previous.steps) == 0:
        user_message = f"Design a workflow for this:\n\n{request}"
    else:
        user_message = (
            f"Here is the current workflow:\n\n{json.dumps(previous.model_dump(), indent=2)}\n\n"
            f"Change it as follows and return the whole workflow again:\n\n{request}"
        )
    return [{"role": "system", "content": system_prompt(root)}, {"role": "user", "content": user_message}]


def generate_draft(request: str, previous: Draft | None, model: str) -> Draft:
    import litellm

    litellm.drop_params = True
    response = litellm.completion(model=model, messages=build_messages(request, previous), temperature=0)
    reply = _parse_json_object(response.choices[0].message.content or "")
    example = find_example(str(reply.get("example", ""))) if "steps" not in reply else None
    if example is not None:
        return example.draft.model_copy(deep=True, update={"example": example.slug})
    return Draft.model_validate(reply)
