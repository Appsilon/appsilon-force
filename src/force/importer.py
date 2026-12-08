from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from force.models import MODEL_SETTINGS
from force.definition import INLINE_RUNTIMES, WorkflowDefinition, find_problems
from force.draft import from_workflow, to_workflow
from force.expressions import problem_with

RUNS = "runs as is"
REDUCED = "runs with less"
MANUAL = "becomes a manual step"
ADDED = "added by Force"

STOPPED_STEP_ID = "stopped"
CONTAINER_FIELDS = ("image", "dockerfile", "repo")
DROPPED_TOP_LEVEL = {
    "roles": "roles (Force has one reviewer)",
    "triggers": "triggers",
    "workspace": "the run workspace",
}


@dataclass
class ImportNote:
    step_id: str
    name: str
    outcome: str
    reason: str


@dataclass
class MigrationGuide:
    step_name: str
    summary: str
    actions: list[str]


@dataclass
class ImportResult:
    workflow: dict[str, Any]
    notes: list[ImportNote]
    warnings: list[str] = field(default_factory=list)
    guides: list[MigrationGuide] = field(default_factory=list)
    general: list[str] = field(default_factory=list)
    input_template: dict[str, str] = field(default_factory=dict)
    agent_models: list[str] = field(default_factory=list)
    skills: list[str] = field(default_factory=list)
    editable: bool = False


def _step_name(steps_by_id: dict[str, dict[str, Any]], step_id: str) -> str:
    return str(steps_by_id.get(step_id, {}).get("name", step_id))


def _base(step: dict[str, Any]) -> dict[str, Any]:
    kept = {"id": step["id"], "name": step.get("name", step["id"]), "type": step.get("type", "creation")}
    if step.get("description", "") != "":
        kept["description"] = step["description"]
    return kept


class _Importer:
    def __init__(self, source: dict[str, Any], skills_beside: list[str] | None = None) -> None:
        self.source = source
        self.skills_beside = skills_beside or []
        self.skills_used: list[str] = []
        self.upload_limits_dropped = False
        self.steps: list[dict[str, Any]] = list(source.get("steps", []))
        self.steps_by_id = {step["id"]: step for step in self.steps}
        self.transitions: list[dict[str, Any]] = [dict(entry) for entry in source.get("transitions", [])]
        self.notes: list[ImportNote] = []
        self.output_steps: list[dict[str, Any]] = []
        self.needs_stopped_step = False
        self.warnings: list[str] = []
        self.guides: list[MigrationGuide] = []
        self.input_template: dict[str, str] = {}
        self.agent_models: list[str] = []

    def _outgoing(self, step_id: str) -> list[dict[str, Any]]:
        return [transition for transition in self.transitions if transition["from"] == step_id]

    def _note(self, step: dict[str, Any], outcome: str, reason: str) -> None:
        self.notes.append(ImportNote(step["id"], str(step.get("name", step["id"])), outcome, reason))

    def _as_choice(self, step: dict[str, Any], instruction: str, reason: str) -> None:
        targets: list[str] = []
        for transition in self._outgoing(step["id"]):
            if transition["to"] not in targets:
                targets.append(transition["to"])
        self.transitions = [transition for transition in self.transitions if transition["from"] != step["id"]]

        verdicts: dict[str, dict[str, Any]] = {}
        if len(targets) == 1:
            verdicts["done"] = {"target": targets[0], "label": "Done", "intent": "success"}
        for target in targets if len(targets) > 1 else []:
            verdicts[target] = {"target": target, "label": f"Go to: {_step_name(self.steps_by_id, target)}"}
        verdicts["stop"] = {"target": STOPPED_STEP_ID, "label": "Stop the run", "intent": "danger", "requiresComment": True}
        self.needs_stopped_step = True

        original = str(step.get("description", "")).strip()
        description = f"{instruction} {original}".strip()
        self.output_steps.append(
            {
                "id": step["id"],
                "name": step.get("name", step["id"]),
                "type": "review",
                "executor": "human",
                "description": description,
                "verdicts": verdicts,
            }
        )
        self._note(step, MANUAL, reason)

    def _script(self, step: dict[str, Any]) -> None:
        config = step.get("script")
        plugin = step.get("plugin", "script-container")
        if config is None or plugin != "script-container":
            self._as_choice(
                step,
                "Manual step: run this outside Force, then choose Done.",
                f"it runs through the '{plugin}' plugin, which Force does not have",
            )
            return
        inline = config.get("inlineScript")
        if inline is not None and config.get("runtime") in INLINE_RUNTIMES:
            self.output_steps.append(
                {**_base(step), "executor": "script", "script": {"inlineScript": inline, "runtime": config["runtime"]}}
            )
            if "/output" in inline:
                self._note(step, RUNS, "an inline script runs on this machine; its /output paths are pointed at the run's own folder")
            else:
                self._note(step, RUNS, "an inline script runs on this machine")
            return
        container = [field for field in CONTAINER_FIELDS if field in config]
        if config.get("command") is not None and len(container) == 0:
            self.output_steps.append({**_base(step), "executor": "script", "script": {"command": config["command"]}})
            self._note(step, RUNS, "the command runs on this machine")
            return
        self._as_choice(
            step,
            "Manual step: run this outside Force, then choose Done.",
            f"its command runs inside a container image ({config.get('image', 'built from a Dockerfile')})",
        )
        source_lines = [f"Original command: {config.get('command')}"]
        if config.get("image") is not None:
            source_lines.append(f"Container image: {config['image']}")
        if config.get("repo") is not None:
            source_lines.append(f"Code lives in: {config['repo']} at commit {config.get('commit', 'unknown')}")
        self.guides.append(
            MigrationGuide(
                str(step.get("name", step["id"])),
                "Force has no containers, so this script has to run on your machine.",
                [
                    *source_lines,
                    "Copy the script out of that image or repository into a 'scripts' folder beside the workflow file.",
                    "Install whatever the script imports into the Python that runs Force.",
                    f"In the workflow file, change step '{step['id']}' to executor 'script' with "
                    "'script': {'command': 'python scripts/<file>.py'}, and remove its 'verdicts'.",
                    f"Add a transition from '{step['id']}' to the step its Done choice pointed at.",
                    "Make the script write its result to result.json in the folder named by FORCE_OUTPUT_DIR, "
                    "where it used to write to /output.",
                ],
            )
        )

    def _agent(self, step: dict[str, Any]) -> None:
        config = step.get("agent") or {}
        if config.get("prompt") in (None, ""):
            self._as_choice(
                step,
                "Manual step: do this agent's work outside Force, then choose Done.",
                "it uses a catalogued agent with no prompt of its own in the file",
            )
            return
        agent_config = {"prompt": config["prompt"]}
        if isinstance(config.get("outputSchema"), dict):
            agent_config["outputSchema"] = config["outputSchema"]
        if config.get("model") is not None:
            agent_config["model"] = config["model"]
        if config.get("timeoutMinutes") is not None:
            agent_config["timeoutMinutes"] = config["timeoutMinutes"]
        kept = {**_base(step), "executor": "agent", "agent": agent_config}
        if step.get("autonomyLevel") is not None:
            kept["autonomyLevel"] = step["autonomyLevel"]
        self.output_steps.append(kept)
        self.agent_models.append(str(config.get("model", "")))

        named = [entry if isinstance(entry, str) else str(entry.get("id", "")) for entry in config.get("skills", [])]
        skills = named if len(named) > 0 else list(self.skills_beside) if step.get("agentId") is not None else []
        if len(skills) > 0:
            agent_config["skills"] = skills
            self.skills_used += [name for name in skills if name not in self.skills_used]
        elif step.get("agentId") is not None:
            self.warnings.append(
                f"'{step.get('name', step['id'])}' uses a registered agent, and no skills were found beside the file. "
                "Put its skills in a skills/ folder next to the workflow and import again, or it will only answer from its prompt."
            )
        lost: list[str] = []
        if step.get("mcp") is not None or step.get("mcpRestrictions") is not None or config.get("mcp") is not None:
            lost.append("tool servers")
        if any(field in config for field in CONTAINER_FIELDS):
            lost.append("its container image")
        with_skills = f", with the skill{'s' if len(skills) != 1 else ''} {', '.join(skills)}" if len(skills) > 0 else ""
        if len(lost) > 0:
            where = "; its commands run on this machine, so the skill's tools must be installed here" if "its container image" in lost and len(skills) > 0 else ""
            self._note(step, REDUCED, f"the agent runs{with_skills}, without {', '.join(lost)}{where}")
        else:
            self._note(step, RUNS, f"the prompt carries over{with_skills}")

        if step.get("autonomyLevel") == "L3":
            self._add_review_after(step)

    def _add_review_after(self, step: dict[str, Any]) -> None:
        outgoing = self._outgoing(step["id"])
        if len(outgoing) != 1 or outgoing[0].get("when") is not None:
            self.notes.append(
                ImportNote(step["id"], str(step.get("name", step["id"])), REDUCED,
                           "its human review was not added because the step branches; add a review step by hand")
            )
            return
        review_id = f"{step['id']}-review"
        next_target = outgoing[0]["to"]
        outgoing[0]["to"] = review_id
        self.output_steps.append(
            {
                "id": review_id,
                "name": f"Review: {step.get('name', step['id'])}",
                "type": "review",
                "executor": "human",
                "description": "Review the agent's work before the run continues.",
                "verdicts": {
                    "approve": {"target": next_target, "label": "Approve", "intent": "success"},
                    "revise": {"target": step["id"], "label": "Send back", "intent": "warning", "requiresComment": True},
                },
            }
        )
        self.notes.append(
            ImportNote(review_id, f"Review: {step.get('name', step['id'])}", ADDED,
                       "Mediforce reviews this agent's work before continuing; Force needs that as its own step")
        )

    def _human(self, step: dict[str, Any]) -> None:
        verdicts = step.get("verdicts") or {}
        if len(verdicts) > 0:
            kept_verdicts = {
                name: {key: value for key, value in verdict.items() if key in ("target", "label", "intent", "requiresComment")}
                for name, verdict in verdicts.items()
            }
            self.output_steps.append({**_base(step), "type": "review", "executor": "human", "verdicts": kept_verdicts})
            self._note(step, RUNS, "the decisions carry over; whoever runs Force is the reviewer")
            return
        if (step.get("ui") or {}).get("component") == "file-upload":
            config = {key: value for key, value in ((step["ui"].get("config") or {}).items()) if key in ("minFiles", "acceptedTypes")}
            self.output_steps.append({**_base(step), "executor": "human", "ui": {"component": "file-upload", "config": config}})
            self._note(step, RUNS, "Force asks for the files, as a folder or file paths, when the run starts")
            original = step["ui"].get("config") or {}
            media_types = [kind for kind in original.get("acceptedTypes", []) if not str(kind).startswith(".")]
            if "maxFiles" in original or len(media_types) > 0:
                self.upload_limits_dropped = True
            return
        if len(step.get("params", [])) > 0:
            fields = ", ".join(str(param.get("name")) for param in step["params"])
            self._as_choice(
                step,
                f"Manual step: collect these values outside Force ({fields}), then choose Done.",
                "it is a form, and Force cannot collect form fields yet",
            )
            for param in step["params"]:
                options = param.get("options")
                hint = f"one of: {', '.join(options)}" if options else str(param.get("description", param.get("type", "")))
                self.input_template[str(param.get("name"))] = hint
            self.guides.append(
                MigrationGuide(
                    str(step.get("name", step["id"])),
                    "Force cannot show a form, so give these values when you start the run.",
                    [
                        f"Fields the form asked for: {fields}.",
                        "Fill them into the example input file written beside the workflow.",
                        "Start the run with: force run <workflow> --input <that file>.",
                        "Script steps find the values under 'input' in the file named by FORCE_INPUT; "
                        "agent steps see them under 'input' as well.",
                        "The manual step stays as a reminder; choose Done to continue.",
                    ],
                )
            )
            return
        self._as_choice(
            step,
            "Manual step: decide where the run goes next.",
            "it is a routing decision, which becomes a choice you make",
        )

    def run(self) -> ImportResult:
        for step in self.steps:
            executor = step.get("executor")
            if step.get("type") == "terminal":
                self.output_steps.append({**_base(step), "type": "terminal", "executor": "human"})
            elif executor == "script":
                self._script(step)
            elif executor == "agent":
                self._agent(step)
            elif executor == "human":
                self._human(step)
            elif executor == "cowork":
                self._as_choice(
                    step,
                    "Manual step: work this through outside Force, then choose Done.",
                    "live cowork sessions with an agent need the Mediforce platform",
                )
            elif executor == "action":
                kind = (step.get("action") or {}).get("kind", "action")
                self._as_choice(
                    step,
                    f"Manual step: do the '{kind}' action outside Force, then choose Done.",
                    f"built-in '{kind}' actions need the Mediforce platform",
                )
            else:
                self._as_choice(step, "Manual step: do this outside Force, then choose Done.", f"unknown executor '{executor}'")

        if self.needs_stopped_step and STOPPED_STEP_ID not in self.steps_by_id:
            self.output_steps.append({"id": STOPPED_STEP_ID, "name": "Stopped", "type": "terminal", "executor": "human"})

        general: list[str] = []
        kept_transitions: list[dict[str, Any]] = []
        unconditional_sources: set[str] = set()
        for transition in self.transitions:
            condition = transition.get("when")
            decided_by_a_person = len(self.steps_by_id.get(transition["from"], {}).get("verdicts") or {}) > 0
            if condition is None:
                if decided_by_a_person is False and transition["from"] in unconditional_sources:
                    self.warnings.append(
                        f"Fan-out is not supported on Force. In Mediforce, '{transition['from']}' starts several "
                        f"steps at once; Force follows only the first, so the branch to '{transition['to']}' was dropped."
                    )
                    continue
                unconditional_sources.add(transition["from"])
            elif condition.strip() != "else" and problem_with(condition) is not None:
                general.append(
                    f"The condition on {transition['from']} -> {transition['to']} could not be read and was dropped: {condition}"
                )
                continue
            kept = {"from": transition["from"], "to": transition["to"]}
            if condition is not None:
                kept["when"] = condition
            kept_transitions.append(kept)

        dropped = [label for key, label in DROPPED_TOP_LEVEL.items() if key in self.source]
        if len(dropped) > 0:
            general.append(f"Left out, because Force has no use for them: {', '.join(dropped)}.")

        result: dict[str, Any] = {"name": self.source.get("name", "imported-workflow")}
        for key in ("namespace", "title", "description", "triggerInput"):
            if key in self.source:
                result[key] = self.source[key]
        env = {key: value for key, value in (self.source.get("env") or {}).items() if key not in MODEL_SETTINGS}
        if len(env) > 0:
            result["env"] = env
            general.append(f"Kept for the workflow's commands, filled from your shell when you run: {', '.join(env)}.")
        if len(env) < len(self.source.get("env") or {}):
            general.append("Model settings in the workflow's environment were left out; Force uses the model and key in your settings.")
        result["steps"] = self.output_steps
        result["transitions"] = kept_transitions

        if self.upload_limits_dropped:
            general.append("Upload limits Force does not use were left out: the most files allowed, and file types given as media types.")
        draft = from_workflow(result, exact=False)
        editable = draft is not None
        if draft is not None:
            two_choice = any(len(step.get("verdicts") or {}) == 2 for step in self.output_steps)
            result = {**{key: result[key] for key in ("namespace",) if key in result}, **to_workflow(draft)}
            general.append("It opens in Force's designer, so you can edit its steps there.")
            if two_choice:
                general.append("Reviews now offer Approve, Send back and Reject; the original had no Reject.")
            if any((step.get("agent") or {}).get("model") for step in self.steps):
                general.append("Steps no longer name their own model; Force uses the one in your settings.")
        else:
            general.append("It can be run in Force but not edited in the designer, because it has steps the designer has no form for.")

        for problem in find_problems(WorkflowDefinition.model_validate(result)):
            self.warnings.append(f"Still needs fixing by hand: {problem}")
        return ImportResult(
            workflow=result,
            notes=self.notes,
            warnings=self.warnings,
            guides=self.guides,
            general=general,
            input_template=self.input_template,
            agent_models=self.agent_models,
            skills=self.skills_used,
            editable=editable,
        )


def import_workflow(source: dict[str, Any], skills_beside: list[str] | None = None) -> ImportResult:
    """Convert a Mediforce workflow. skills_beside names the skills found next to the file, for steps that use a registered agent."""
    return _Importer(source, skills_beside).run()


def report_markdown(title: str, result: ImportResult) -> str:
    lines = [f"# Import report: {title}", "", "| Step | What happens on Force | Why |", "|---|---|---|"]
    lines.extend(f"| {note.name} | {note.outcome} | {note.reason} |" for note in result.notes)
    if len(result.warnings) > 0:
        lines.extend(["", "## Warnings", ""])
        lines.extend(f"- {entry}" for entry in result.warnings)
    if len(result.guides) > 0:
        lines.extend(["", "## Migration guide", ""])
        for guide in result.guides:
            lines.extend([f"### {guide.step_name}", "", guide.summary, ""])
            lines.extend(f"{position}. {action}" for position, action in enumerate(guide.actions, start=1))
            lines.append("")
    if len(result.general) > 0:
        lines.extend(["", "## Also", ""])
        lines.extend(f"- {entry}" for entry in result.general)
    return "\n".join(lines) + "\n"
