from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from force.expressions import evaluate, problem_with

SUPPORTED_EXECUTORS = {"script", "agent", "human"}
INLINE_RUNTIMES = {"python", "bash", "javascript", "r"}


class Verdict(BaseModel):
    model_config = ConfigDict(extra="ignore")

    target: str
    label: str | None = None
    intent: str | None = None
    requiresComment: bool = False


class ScriptConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    command: str | None = None
    inlineScript: str | None = None
    runtime: str | None = None


class AgentConfig(BaseModel):
    model_config = ConfigDict(extra="ignore")

    prompt: str
    model: str | None = None
    outputSchema: dict[str, Any] | None = None
    skills: list[Any] = Field(default_factory=list)
    image: str | None = None
    timeoutMinutes: int | None = None
    tools: bool | None = None


class Step(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    name: str
    type: Literal["creation", "review", "decision", "terminal"] = "creation"
    executor: str
    description: str = ""
    script: ScriptConfig | None = None
    agent: AgentConfig | None = None
    verdicts: dict[str, Verdict] = Field(default_factory=dict)
    agentId: str | None = None
    ui: dict[str, Any] | None = None

    @property
    def is_upload(self) -> bool:
        """A human step that only hands over files. Force asks for their paths when the run starts."""
        return self.executor == "human" and len(self.verdicts) == 0 and (self.ui or {}).get("component") == "file-upload"

    @property
    def upload_input(self) -> str:
        return self.id.replace("-", "_")


class InputField(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    type: str = "string"
    required: bool = False
    description: str = ""
    options: list[str] = Field(default_factory=list)


class Transition(BaseModel):
    model_config = ConfigDict(extra="ignore", populate_by_name=True)

    source: str = Field(alias="from")
    target: str = Field(alias="to")
    when: str | None = None


class WorkflowDefinition(BaseModel):
    model_config = ConfigDict(extra="ignore")

    name: str
    title: str = ""
    description: str = ""
    triggerInput: list[InputField] = Field(default_factory=list)
    steps: list[Step]
    transitions: list[Transition] = Field(default_factory=list)
    env: dict[str, str] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _ask_for_uploads(self) -> WorkflowDefinition:
        asked = {entry.name for entry in self.triggerInput}
        for step in self.steps:
            if step.is_upload and step.upload_input not in asked:
                hint = f"{step.description} " if step.description != "" else ""
                self.triggerInput.append(InputField(name=step.upload_input, required=True, description=f"{hint}Give a folder, or file paths separated by spaces."))
        return self

    def step(self, step_id: str) -> Step:
        for candidate in self.steps:
            if candidate.id == step_id:
                return candidate
        raise KeyError(f"Unknown step: {step_id}")

    def outgoing(self, step_id: str) -> list[Transition]:
        return [transition for transition in self.transitions if transition.source == step_id]

    def next_step_id(self, step_id: str, context: dict[str, Any]) -> str | None:
        fallback: str | None = None
        for transition in self.outgoing(step_id):
            if transition.when is None:
                return transition.target
            if transition.when.strip() == "else":
                fallback = fallback or transition.target
                continue
            if evaluate(transition.when, context) is True:
                return transition.target
        return fallback


def load_definition(path: Path) -> tuple[WorkflowDefinition, str]:
    raw = path.read_bytes()
    definition = WorkflowDefinition.model_validate(json.loads(raw))
    return definition, hashlib.sha256(raw).hexdigest()


def _script_problem(step: Step) -> str | None:
    if step.script is None:
        return "a script step needs 'script.command' or 'script.inlineScript'"
    has_command = step.script.command is not None
    has_inline = step.script.inlineScript is not None
    if has_command == has_inline:
        return "a script step needs exactly one of 'command' or 'inlineScript'"
    if has_inline and step.script.runtime not in INLINE_RUNTIMES:
        return f"an inline script needs a 'runtime' ({', '.join(sorted(INLINE_RUNTIMES))})"
    return None


def find_problems(definition: WorkflowDefinition) -> list[str]:
    problems: list[str] = []
    step_ids = {step.id for step in definition.steps}

    for step in definition.steps:
        if step.type == "terminal":
            continue
        if step.executor not in SUPPORTED_EXECUTORS:
            problems.append(
                f"{step.id}: executor '{step.executor}' is not supported by Force "
                f"(supported: {', '.join(sorted(SUPPORTED_EXECUTORS))}). Try 'force import'."
            )
        if step.executor == "script":
            script_problem = _script_problem(step)
            if script_problem is not None:
                problems.append(f"{step.id}: {script_problem}")
        if step.executor == "agent" and step.agent is None:
            problems.append(f"{step.id}: an agent step needs an 'agent.prompt'")
        if step.executor == "human" and len(step.verdicts) == 0 and step.is_upload is False:
            problems.append(f"{step.id}: a human step needs 'verdicts' to choose from. Try 'force import'.")
        for verdict_name, verdict in step.verdicts.items():
            if verdict.target not in step_ids:
                problems.append(f"{step.id}: verdict '{verdict_name}' points at unknown step '{verdict.target}'")
        if len(step.verdicts) == 0 and len(definition.outgoing(step.id)) == 0:
            problems.append(f"{step.id}: no transition leaves this step")

    for transition in definition.transitions:
        if transition.source not in step_ids:
            problems.append(f"transition from unknown step '{transition.source}'")
        if transition.target not in step_ids:
            problems.append(f"transition to unknown step '{transition.target}'")
        if transition.when is not None and transition.when.strip() != "else":
            expression_problem = problem_with(transition.when)
            if expression_problem is not None:
                problems.append(
                    f"transition {transition.source} -> {transition.target}: cannot read 'when' ({expression_problem})"
                )

    return problems
