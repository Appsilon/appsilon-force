from __future__ import annotations

import copy
import re
from typing import Any, Literal

from pydantic import BaseModel, Field

from force.expressions import problem_with

STARTER_SCRIPT = '''import json
import os
from pathlib import Path

# Force sets FORCE_OUTPUT_DIR; on Mediforce a step writes to /output.
output_dir = Path(os.environ.get("FORCE_OUTPUT_DIR", "/output"))

# What the person gave when starting the run, and what earlier steps produced.
context = json.loads(Path(os.environ["FORCE_INPUT"]).read_text(encoding="utf-8")) if "FORCE_INPUT" in os.environ else {}
given = context.get("input", {})

result = {
    "note": "Replace this with the data your workflow needs.",
    "given": given,
}

(output_dir / "result.json").write_text(json.dumps(result, indent=2), encoding="utf-8")
'''

KIND_LABELS = {"files": "Files", "script": "Script", "agent": "Agent", "review": "Review"}
RESERVED_IDS = {"done", "rejected"}
REVISE_NOTE = " If steps['{review}'] holds a reviewer comment, revise your work to address it."
REVISE_NOTE_PATTERN = re.compile(r" If steps\['[^']+'\] holds a reviewer comment, revise your work to address it\.$")
INPUT_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


MAX_CONDITIONS = 1
RETURN_TYPES = ("string", "number", "integer", "boolean", "array", "object")


class DraftReturn(BaseModel):
    name: str
    type: Literal["string", "number", "integer", "boolean", "array", "object"] = "string"
    description: str = ""


class DraftRoute(BaseModel):
    """Where to go after a step. An empty 'when' means always; 'to' is a step name, or 'done' to finish."""

    when: str = ""
    to: str


class DraftStep(BaseModel):
    kind: Literal["files", "script", "agent", "review"]
    name: str
    description: str = ""
    prompt: str = ""
    returns: list[DraftReturn] = Field(default_factory=list)
    script: str = ""
    send_back_to: str = ""
    accepted: list[str] = Field(default_factory=list)
    timeout_minutes: int | None = None
    skills: list[str] = Field(default_factory=list)
    routes: list[DraftRoute] = Field(default_factory=list)


class DraftInput(BaseModel):
    name: str
    description: str = ""
    required: bool = True


class Draft(BaseModel):
    title: str = ""
    description: str = ""
    summary: str = ""
    example: str = ""
    env: dict[str, str] = Field(default_factory=dict)
    inputs: list[DraftInput] = Field(default_factory=list)
    steps: list[DraftStep] = Field(default_factory=list)


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug if slug != "" else "workflow"


def step_ids(draft: Draft) -> list[str]:
    ids: list[str] = []
    for step in draft.steps:
        base = slugify(step.name)
        base = f"{base}-step" if base in RESERVED_IDS else base
        candidate = base
        suffix = 2
        while candidate in ids:
            candidate = f"{base}-{suffix}"
            suffix += 1
        ids.append(candidate)
    return ids


def send_back_index(draft: Draft, review_index: int) -> int:
    review = draft.steps[review_index]
    for index in range(review_index):
        if draft.steps[index].name == review.send_back_to:
            return index
    for index in range(review_index - 1, -1, -1):
        if draft.steps[index].kind == "agent":
            return index
    return max(review_index - 1, 0)


def draft_problems(draft: Draft) -> list[str]:
    problems: list[str] = []
    if draft.title.strip() == "":
        problems.append("Give the workflow a title.")
    if len(draft.steps) == 0:
        problems.append("Add at least one step.")

    input_names = [entry.name.strip() for entry in draft.inputs]
    if any(INPUT_NAME.fullmatch(name) is None for name in input_names):
        problems.append("Input names must be one word made of letters, digits or underscores.")
    if len(set(input_names)) != len(input_names):
        problems.append("Two inputs share a name.")

    for position, step in enumerate(draft.steps, start=1):
        label = step.name.strip() or f"Step {position}"
        if step.name.strip() == "":
            problems.append(f"Step {position} needs a name.")
        if step.kind == "agent" and step.prompt.strip() == "":
            problems.append(f"{label}: say what the agent should do.")
        if step.kind == "script" and step.script.strip() == "":
            problems.append(f"{label}: the script is empty.")
        if step.kind == "review" and position == 1:
            problems.append(f"{label}: a review cannot come first, because there is nothing to review yet.")
        others = {other.name for other in draft.steps if other is not step} | {"done"}
        if sum(1 for route in step.routes if route.when != "") > MAX_CONDITIONS:
            problems.append(f"{label}: a step can fork two ways at most, one condition and otherwise. Put a second decision on a later step.")
        for route in step.routes:
            if route.to not in others:
                problems.append(f"{label}: goes to '{route.to}', which is not another step. Use a step's exact name, or done.")
            if route.when != "" and step.kind == "review":
                problems.append(f"{label}: a review cannot have a condition. Put the condition on the step after it.")
            elif route.when != "" and problem_with(route.when) is not None:
                problems.append(f"{label}: cannot read the condition '{route.when}' ({problem_with(route.when)}).")
    return problems


def inputs_as_text(inputs: list[DraftInput]) -> str:
    return "\n".join(f"{entry.name}: {entry.description}" if entry.description != "" else entry.name for entry in inputs)


def inputs_from_text(text: str) -> list[DraftInput]:
    parsed: list[DraftInput] = []
    for line in text.splitlines():
        if line.strip() == "":
            continue
        name, _, description = line.partition(":")
        parsed.append(DraftInput(name=name.strip(), description=description.strip()))
    return parsed


def routes_as_text(routes: list[DraftRoute]) -> str:
    return "\n".join(f"{route.when} -> {route.to}".strip() for route in routes)


def routes_from_text(text: str) -> list[DraftRoute]:
    parsed: list[DraftRoute] = []
    for line in text.replace("→", "->").splitlines():
        when, arrow, target = line.rpartition("->")
        if target.strip() == "":
            continue
        when = when.strip() if arrow != "" else ""
        parsed.append(DraftRoute(when="" if when.lower() in {"else", "otherwise"} else when, to=target.strip()))
    return parsed


def rename_step(draft: Draft, old: str, new: str) -> None:
    for step in draft.steps:
        if step.send_back_to == old:
            step.send_back_to = new
        for route in step.routes:
            if route.to == old:
                route.to = new


def _step_index(draft: Draft, name: str) -> int:
    names = [step.name for step in draft.steps]
    if name == "done":
        return len(names)
    return names.index(name) if name in names else -1


def _default_next(draft: Draft, index: int) -> int:
    always = next((route.to for route in draft.steps[index].routes if route.when == ""), None)
    return index + 1 if always is None else _step_index(draft, always)


Column = tuple[str, list[int]]


def _branches(draft: Draft, index: int) -> tuple[list[Column], int, set[int]] | None:
    """The branches leaving a step, as columns of step positions, when they sit tidily between it and where they rejoin."""
    step = draft.steps[index]
    count = len(draft.steps)
    conditional = [route for route in step.routes if route.when != ""]
    if len(conditional) == 0 or step.kind == "review":
        return None
    labels: dict[int, list[str]] = {}
    for route in conditional:
        labels.setdefault(_step_index(draft, route.to), []).append(f"when {route.when}")
    labels.setdefault(_default_next(draft, index), []).append("otherwise")
    if any(start < 0 for start in labels):
        return None
    chains: dict[int, list[int]] = {}
    for start in labels:
        chain: list[int] = []
        current = start
        while 0 <= current < count and current not in chain:
            chain.append(current)
            current = _default_next(draft, current)
        chains[start] = chain
    first, *others = chains.values()
    join = next((position for position in first if all(position in other for other in others)), count)
    columns = [(" or ".join(labels[start]), chain[: chain.index(join)] if join in chain else chain) for start, chain in chains.items()]
    inside = [position for _, positions in columns for position in positions]
    tidy = (
        join > index + 1
        and sorted(inside) == list(range(index + 1, join))
        and all(positions == list(range(positions[0], positions[0] + len(positions))) for _, positions in columns if len(positions) > 0)
    )
    if tidy is False:
        return None
    columns.sort(key=lambda column: column[1][0] if len(column[1]) > 0 else count)
    return columns, join, {positions[-1] for _, positions in columns if len(positions) > 0}


def flow_rows(draft: Draft) -> tuple[list[list[Column]], set[int]]:
    """The workflow as rows to draw: a row is one step, or several branches side by side.

    Also returns the steps whose routes the columns already show, so their rules need not be spelled out.
    """
    rows: list[list[Column]] = []
    shown: set[int] = set()
    index = 0
    while index < len(draft.steps):
        rows.append([("", [index])])
        branches = _branches(draft, index)
        if branches is None:
            index += 1
            continue
        columns, join, ends = branches
        rows.append(columns)
        shown |= {index, *ends}
        index = join
    return rows, shown


def _leaving(step: DraftStep, step_id: str, next_id: str, id_of: dict[str, str]) -> list[dict[str, str]]:
    """Transitions out of a step: its conditions in order, then where it goes when none of them hold."""
    conditional = [route for route in step.routes if route.when != ""]
    always = [route for route in step.routes if route.when == ""]
    leaving = [{"from": step_id, "to": id_of.get(route.to, next_id), "when": route.when} for route in conditional]
    leaving.append({"from": step_id, "to": id_of.get(always[0].to, next_id) if len(always) > 0 else next_id})
    return leaving


def returns_as_text(returns: list[DraftReturn]) -> str:
    return "\n".join(f"{entry.name} ({entry.type}): {entry.description}".rstrip(": ") for entry in returns)


def returns_from_text(text: str) -> list[DraftReturn]:
    parsed: list[DraftReturn] = []
    for line in text.splitlines():
        match = re.match(r"\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\((\w+)\))?\s*:?\s*(.*)", line)
        if match is None:
            continue
        kind = match.group(2) if match.group(2) in RETURN_TYPES else "string"
        parsed.append(DraftReturn(name=match.group(1), type=kind, description=match.group(3).strip()))
    return parsed


def output_schema(returns: list[DraftReturn]) -> dict[str, Any]:
    properties = {
        entry.name: {"type": entry.type, **({"description": entry.description} if entry.description != "" else {})}
        for entry in returns
    }
    return {"type": "object", "required": [entry.name for entry in returns], "properties": properties}


def to_workflow(draft: Draft) -> dict[str, Any]:
    ids = step_ids(draft)
    has_review = any(step.kind == "review" for step in draft.steps)
    sent_back_to: dict[int, str] = {}
    for index, step in enumerate(draft.steps):
        if step.kind == "review":
            sent_back_to.setdefault(send_back_index(draft, index), ids[index])

    steps: list[dict[str, Any]] = []
    transitions: list[dict[str, str]] = []
    for index, step in enumerate(draft.steps):
        step_id = ids[index]
        next_id = ids[index + 1] if index + 1 < len(ids) else "done"
        id_of = {**{other.name: ids[position] for position, other in enumerate(draft.steps)}, "done": "done"}
        base: dict[str, Any] = {"id": step_id, "name": step.name}
        if step.description.strip() != "":
            base["description"] = step.description

        if step.kind == "files":
            config: dict[str, Any] = {"minFiles": 1}
            if len(step.accepted) > 0:
                config["acceptedTypes"] = step.accepted
            steps.append({**base, "type": "creation", "executor": "human", "ui": {"component": "file-upload", "config": config}})
            transitions += _leaving(step, step_id, next_id, id_of)
        elif step.kind == "script":
            steps.append({**base, "type": "creation", "executor": "script",
                          "script": {"inlineScript": step.script, "runtime": "python"}})
            transitions += _leaving(step, step_id, next_id, id_of)
        elif step.kind == "agent":
            prompt = step.prompt
            if index in sent_back_to:
                prompt += REVISE_NOTE.format(review=sent_back_to[index])
            agent: dict[str, Any] = {"prompt": prompt}
            if len(step.returns) > 0:
                agent["outputSchema"] = output_schema(step.returns)
            if len(step.skills) > 0:
                agent["skills"] = step.skills
            if step.timeout_minutes is not None:
                agent["timeoutMinutes"] = step.timeout_minutes
            steps.append({**base, "type": "creation", "executor": "agent", "autonomyLevel": "L4", "agent": agent})
            transitions += _leaving(step, step_id, next_id, id_of)
        else:
            steps.append(
                {
                    **base,
                    "type": "review",
                    "executor": "human",
                    "verdicts": {
                        "approve": {"target": _leaving(step, step_id, next_id, id_of)[-1]["to"], "label": "Approve", "intent": "success"},
                        "revise": {"target": ids[send_back_index(draft, index)], "label": "Send back",
                                   "intent": "warning", "requiresComment": True},
                        "reject": {"target": "rejected", "label": "Reject", "intent": "danger", "requiresComment": True},
                    },
                }
            )

    steps.append({"id": "done", "name": "Done", "type": "terminal", "executor": "human"})
    if has_review:
        steps.append({"id": "rejected", "name": "Rejected", "type": "terminal", "executor": "human"})

    workflow: dict[str, Any] = {"name": slugify(draft.title), "title": draft.title}
    if draft.description.strip() != "":
        workflow["description"] = draft.description
    if len(draft.inputs) > 0:
        workflow["triggerInput"] = [
            {"name": entry.name, "type": "string", "required": entry.required, "description": entry.description}
            for entry in draft.inputs
        ]
    if len(draft.env) > 0:
        workflow["env"] = draft.env
    workflow["steps"] = steps
    workflow["transitions"] = transitions
    return workflow


RUN_INLINE = {"bash": ["bash", "-c"], "javascript": ["node", "-e"], "r": ["Rscript", "-e"]}


def unlock(workflow: dict[str, Any]) -> tuple[Draft | None, list[str]]:
    """Rewrite a workflow from elsewhere so the designer can edit it. Returns the draft and what the rewrite changes.

    The draft is None when a step has no equivalent here at all.
    """
    workflow = copy.deepcopy(workflow)
    listed = [step for step in workflow.get("steps", []) if step.get("type") != "terminal"]
    order = [step["id"] for step in listed]
    names = {step["id"]: step.get("name", step["id"]) for step in listed}
    ends = {step["id"] for step in workflow.get("steps", []) if step.get("type") == "terminal"} | {"rejected", "done"}
    changes: list[str] = []
    for position, step in enumerate(listed):
        name = names[step["id"]]
        following = order[position + 1] if position + 1 < len(order) else "done"
        verdicts = step.get("verdicts") or {}
        script = step.get("script") or {}
        agent = step.get("agent") or {}
        leaving = [transition for transition in workflow.get("transitions", []) if transition.get("from") == step["id"] and transition.get("when")]
        if step.get("executor") == "human" and (step.get("ui") or {}).get("component") != "file-upload":
            targets = [choice.get("target") for choice in verdicts.values()]
            back = verdicts.get("revise", {}).get("target")
            back = back if back in order[:position] else next((target for target in targets if target in order[:position]), None)
            onward = verdicts.get("approve", {}).get("target") or next((target for target in targets if target not in order[:position + 1]), following)
            if set(verdicts) != {"approve", "revise", "reject"}:
                changes.append(f"{name}: its choices ({', '.join(verdicts) or 'none'}) become approve, send back and reject.")
            lost = [names.get(target, target) for target in dict.fromkeys(targets) if target not in {onward, back, *ends}]
            if len(lost) > 0:
                changes.append(f"{name}: the path to {', '.join(lost)} is no longer taken.")
            step["verdicts"] = {"approve": {"target": onward}, **({"revise": {"target": back}} if back else {}), "reject": {"target": "rejected"}}
        elif step.get("executor") == "script" and not (script.get("runtime") == "python" and "inlineScript" in script):
            if "inlineScript" in script and script.get("runtime") not in RUN_INLINE:
                continue
            run = [*RUN_INLINE[script["runtime"]], script["inlineScript"]] if "inlineScript" in script else script.get("command", "")
            step["script"] = {"runtime": "python", "inlineScript": f"import subprocess\n\nsubprocess.run({run!r}, shell={isinstance(run, str)}, check=True)\n"}
            changes.append(f"{name}: its command is wrapped in a Python script.")
        elif step.get("executor") == "agent" and agent.get("outputSchema") is not None:
            properties = agent["outputSchema"].get("properties", {})
            kept = [DraftReturn(name=field, type=spec.get("type", "string"), description=spec.get("description", ""))
                    for field, spec in properties.items() if spec.get("type", "string") in RETURN_TYPES]
            if output_schema(kept) != agent["outputSchema"]:
                dropped = [field for field in properties if field not in {entry.name for entry in kept}]
                agent["outputSchema"] = output_schema(kept)
                changes.append(f"{name}: what it must return is simplified" + (f", and {', '.join(dropped)} is no longer checked." if dropped else "."))
        if len(leaving) > MAX_CONDITIONS:
            workflow["transitions"] = [transition for transition in workflow["transitions"] if transition not in leaving[MAX_CONDITIONS:]]
            changes.append(f"{name}: only its first condition is kept, because a step forks two ways at most here.")
    return from_workflow(workflow, exact=False), changes


def from_workflow(workflow: dict[str, Any], exact: bool = True) -> Draft | None:
    """Read a workflow back into a draft. Returns None when it holds something the designer cannot show.

    With exact off, a workflow from elsewhere is accepted even though writing the draft back changes it:
    ids are regenerated, a review gets the standard three choices, and a step's own model, upload limits
    and anything else the designer has no field for are dropped. The importer reports those to the person.
    """
    listed = [step for step in workflow.get("steps", []) if step.get("type") != "terminal"]
    names = {step["id"]: step.get("name", step["id"]) for step in listed}
    names["done"] = "done"
    order = [step["id"] for step in listed] + ["done"]
    ends = {step["id"] for step in workflow.get("steps", []) if step.get("type") == "terminal"} | {"rejected"}
    steps: list[DraftStep] = []
    for position, step in enumerate(listed):
        following = order[position + 1]
        leaving = [transition for transition in workflow.get("transitions", []) if transition.get("from") == step["id"]]
        approve = (step.get("verdicts") or {}).get("approve", {}).get("target", following)
        routes = [DraftRoute(when=transition["when"], to=names.get(transition["to"], "")) for transition in leaving if transition.get("when")]
        decided_by_person = len(step.get("verdicts") or {}) > 0
        first_unconditional = next((transition["to"] for transition in leaving if not transition.get("when")), approve)
        fallback = approve if decided_by_person else first_unconditional
        if fallback != following:
            routes.append(DraftRoute(to=names.get(fallback, "")))
        common = {"name": step.get("name", step["id"]), "description": step.get("description", ""), "routes": routes}
        script = step.get("script") or {}
        agent = step.get("agent") or {}
        verdicts = step.get("verdicts") or {}
        upload = (step.get("ui") or {}).get("component") == "file-upload" and len(verdicts) == 0
        standard_choices = {"approve", "revise", "reject"}
        is_standard_review = set(verdicts) == standard_choices
        is_review_with_fewer_choices = exact is False and "approve" in verdicts and set(verdicts) <= standard_choices
        if step.get("executor") == "human" and upload:
            accepted = [str(kind) for kind in (step["ui"].get("config") or {}).get("acceptedTypes", []) if str(kind).startswith(".")]
            steps.append(DraftStep(kind="files", accepted=accepted, **common))
        elif step.get("executor") == "script" and script.get("runtime") == "python" and "inlineScript" in script:
            steps.append(DraftStep(kind="script", script=script["inlineScript"], **common))
        elif step.get("executor") == "agent" and "prompt" in agent:
            properties = (agent.get("outputSchema") or {}).get("properties", {})
            returns = [
                DraftReturn(name=name, type=spec.get("type", "string"), description=spec.get("description", ""))
                for name, spec in properties.items()
                if spec.get("type", "string") in RETURN_TYPES
            ]
            if agent.get("outputSchema") is not None and output_schema(returns) != agent["outputSchema"]:
                return None
            steps.append(DraftStep(kind="agent", prompt=REVISE_NOTE_PATTERN.sub("", agent["prompt"]), returns=returns,
                                   skills=[entry for entry in agent.get("skills", []) if isinstance(entry, str)],
                                   timeout_minutes=agent.get("timeoutMinutes"), **common))
        elif exact is False and (verdicts.get("reject", {}).get("target", "rejected") not in ends
                                 or verdicts.get("revise", {}).get("target", order[0]) not in order[:position]) and len(verdicts) > 0:
            return None
        elif step.get("executor") == "human" and (is_standard_review or is_review_with_fewer_choices):
            steps.append(DraftStep(kind="review", send_back_to=names.get(verdicts.get("revise", {}).get("target", ""), ""), **common))
        else:
            return None
    inputs = [
        DraftInput(name=entry["name"], description=entry.get("description", ""), required=entry.get("required", False))
        for entry in workflow.get("triggerInput", [])
    ]
    asked_by_files = {step["id"].replace("-", "_") for step in listed if (step.get("ui") or {}).get("component") == "file-upload"}
    inputs = [entry for entry in inputs if entry.name not in asked_by_files]
    draft = Draft(title=workflow.get("title", ""), description=workflow.get("description", ""), inputs=inputs, steps=steps,
                  env={str(key): str(value) for key, value in (workflow.get("env") or {}).items()})
    if exact is False:
        return draft if len(draft_problems(draft)) == 0 else None
    if any(sum(1 for route in step.routes if route.when != "") > MAX_CONDITIONS for step in steps):
        return None
    rebuilt = to_workflow(draft)
    same = rebuilt["steps"] == workflow.get("steps") and rebuilt["transitions"] == workflow.get("transitions", []) and rebuilt.get("env") == workflow.get("env")
    return draft if same else None
