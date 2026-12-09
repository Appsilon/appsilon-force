from __future__ import annotations

import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from force.contract import ContractError, check_reply, reply_schema
from force import llm
from force.agentic import AgentStop, run_with_tools, skills_for, uses_tools
from force.definition import Step
from force.models import MODEL_KEYS, MODEL_SETTINGS
from force.files import show_named

INLINE_INTERPRETERS = {
    "python": ("python", ".py"),
    "bash": ("bash", ".sh"),
    "javascript": ("node", ".js"),
    "r": ("Rscript", ".R"),
}

AGENT_SYSTEM_PROMPT = (
    "You are an agent step in an audited workflow. Do exactly what the step asks, using only the input provided. "
    "Reply with a single JSON object and nothing else. It must include 'confidence' (a number from 0 to 1) and "
    "'confidence_rationale' (one sentence) next to the fields the step asks for."
)


REPLY_ATTEMPTS = 2


class StepFailure(Exception):
    pass


class Paused(Exception):
    """Raised by a reviewer callback to leave the run waiting at its human step."""


@dataclass
class StepContext:
    workflow_dir: Path
    step_dir: Path
    attempt: int
    inputs: dict[str, Any]
    reviewed_step_id: str | None
    simulate: bool
    reviewer: str
    model_override: str
    ask_verdict: Callable[[Step, dict[str, Any]], tuple[str, str]] | None = None
    env: dict[str, str] = field(default_factory=dict)
    on_action: Callable[[str], None] | None = None


@dataclass
class StepOutcome:
    result: dict[str, Any]
    details: dict[str, Any] = field(default_factory=dict)


def run_script(step: Step, context: StepContext) -> StepOutcome:
    if step.script is None:
        raise StepFailure(f"{step.id}: missing script configuration")
    input_path = context.step_dir / "input.json"
    result_path = context.step_dir / "result.json"
    environment = {name: value for name, value in os.environ.items() if name not in MODEL_SETTINGS}
    environment["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{environment.get('PATH', '')}"
    environment["FORCE_INPUT"] = str(input_path)
    environment["FORCE_OUTPUT_DIR"] = str(context.step_dir)
    command = step.script.command or _inline_command(step, context)
    completed = subprocess.run(
        command,
        shell=True,
        stdin=subprocess.DEVNULL,
        cwd=context.workflow_dir,
        env=environment,
        capture_output=True,
        text=True,
    )
    (context.step_dir / "stdout.log").write_text(completed.stdout, encoding="utf-8")
    (context.step_dir / "stderr.log").write_text(completed.stderr, encoding="utf-8")
    if completed.returncode != 0:
        raise StepFailure(f"{step.id}: command exited with {completed.returncode}: {completed.stderr.strip()}")
    if not result_path.exists():
        raise StepFailure(f"{step.id}: the script did not write result.json into FORCE_OUTPUT_DIR")
    result = json.loads(result_path.read_text(encoding="utf-8"))
    if not isinstance(result, dict):
        raise StepFailure(f"{step.id}: result.json must hold a JSON object")
    return StepOutcome(result=result, details={"command": command})


# /output as a path of its own: not the tail of data/output.csv, nor part of a web address or a longer name.
CONTAINER_OUTPUT = re.compile(r"(?<![\w.:/-])/output(?![\w.-])")
CONTAINER_INPUT = re.compile(r"(?<![\w.:/-])/output/input\.json(?![\w.-])")


def _at_home(script: str, context: StepContext) -> str:
    """Point a script written for Mediforce's container at this run's folder.

    There, a script reads /output/input.json, which holds the step before's result (or what the run was given, for
    the first step), and writes to /output. Here both live in the step's own folder.
    """
    handed_path = context.step_dir / "mediforce-input.json"
    if CONTAINER_OUTPUT.search(script) is None:
        return script
    if "/output/input.json" in script:
        earlier = context.inputs.get("steps", {})
        handed = {**context.inputs.get("input", {}), **earlier.get(context.reviewed_step_id or "", {}), "steps": earlier}
        handed_path.write_text(json.dumps(handed, indent=2), encoding="utf-8")
    script = CONTAINER_INPUT.sub(lambda found: handed_path.as_posix(), script)
    return CONTAINER_OUTPUT.sub(lambda found: context.step_dir.as_posix(), script)


def _inline_command(step: Step, context: StepContext) -> str:
    if step.script is None or step.script.inlineScript is None:
        raise StepFailure(f"{step.id}: missing script configuration")
    interpreter, extension = INLINE_INTERPRETERS.get(step.script.runtime or "", ("", ""))
    if interpreter == "":
        raise StepFailure(f"{step.id}: unknown runtime '{step.script.runtime}'")
    program = sys.executable if interpreter == "python" else shutil.which(interpreter)
    if program is None:
        raise StepFailure(f"{step.id}: '{interpreter}' is not installed on this machine")
    script_path = context.step_dir / f"script{extension}"
    script_path.write_text(_at_home(step.script.inlineScript, context), encoding="utf-8")
    if sys.platform == "win32":
        return subprocess.list2cmdline([program, str(script_path)])
    return f"{shlex.quote(program)} {shlex.quote(str(script_path))}"


def _parse_json_object(text: str) -> dict[str, Any]:
    decoder = json.JSONDecoder()
    start = text.find("{")
    while start != -1:
        try:
            parsed, _ = decoder.raw_decode(text, start)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            return parsed
        start = text.find("{", start + 1)
    raise StepFailure("the model did not return a JSON object")


def _model_key_is_available(model: str) -> bool:
    provider = model.split("/", 1)[0]
    if provider == "ollama":
        return True
    key_name = MODEL_KEYS.get(provider)
    return key_name is not None and os.environ.get(key_name, "") != ""


def _split_envelope(raw: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    envelope = {
        "confidence": raw.get("confidence"),
        "confidence_rationale": raw.get("confidence_rationale"),
    }
    result = {key: value for key, value in raw.items() if key not in envelope}
    return result, envelope


def run_agent(step: Step, context: StepContext) -> StepOutcome:
    if step.agent is None:
        raise StepFailure(f"{step.id}: missing agent configuration")
    model = os.environ.get("FORCE_MODEL", "") or context.model_override or step.agent.model or ""
    use_simulation = context.simulate or model == "" or not _model_key_is_available(model)

    if use_simulation:
        simulated_dir = context.workflow_dir / "simulated"
        simulated_path = simulated_dir / f"{step.id}-{context.attempt}.json"
        if not simulated_path.exists():
            simulated_path = simulated_dir / f"{step.id}.json"
        if not simulated_path.exists():
            raise StepFailure(
                f"{step.id}: no model key is available for '{model}' and there is no simulated output at {simulated_path}"
            )
        raw = json.loads(simulated_path.read_text(encoding="utf-8"))
        result, envelope = _split_envelope(raw)
        return StepOutcome(result=result, details={**envelope, "model": model, "simulated": True})

    if uses_tools(step):
        try:
            result, details = run_with_tools(
                step, model, skills_for(step, context.workflow_dir), context.inputs, context.step_dir, context.env,
                context.on_action or (lambda text: None), llm.complete,
            )
        except (AgentStop, llm.ModelError) as stop:
            raise StepFailure(str(stop) if isinstance(stop, AgentStop) else f"{step.id}: {stop}") from stop
        return StepOutcome(result=result, details={**details, "model": model, "simulated": False})
    output_schema = step.agent.outputSchema
    schema = reply_schema(output_schema)
    messages = [
        {"role": "system", "content": f"{AGENT_SYSTEM_PROMPT}\n\nThe JSON object must fit this schema:\n{json.dumps(schema)}"},
        {"role": "user", "content": f"{step.agent.prompt}\n\nInput:\n{json.dumps(context.inputs, indent=2)}"},
    ]
    named = [step.agent.prompt, *[value for value in context.inputs.get("input", {}).values() if isinstance(value, str)]]
    file_text, files_shown = show_named(named, [Path.cwd(), context.workflow_dir])
    if file_text != "":
        messages[1]["content"] += f"\n\nFiles and folders named above, as they are on disk:\n\n{file_text}"
    sampling = {"temperature": 0}
    problem = ""
    for attempt in range(1, REPLY_ATTEMPTS + 1):
        try:
            reply = llm.complete(model, messages).get("content") or ""
        except llm.ModelError as error:
            raise StepFailure(f"{step.id}: {error}") from error
        try:
            checked = check_reply(_parse_json_object(reply), output_schema)
        except (StepFailure, ContractError) as error:
            problem = str(error)
            messages += [
                {"role": "assistant", "content": reply},
                {"role": "user", "content": f"That reply does not fit the schema: {problem}. Reply again with one JSON object that does."},
            ]
            continue
        result, envelope = _split_envelope(checked)
        details = {**envelope, "model": model, "sampling": sampling, "simulated": False, "reply_attempts": attempt}
        if len(files_shown) > 0:
            details["files"] = files_shown
        return StepOutcome(result=result, details=details)
    raise StepFailure(f"{step.id}: the model's reply did not fit the step's output contract ({problem})")


def run_human(step: Step, context: StepContext) -> StepOutcome:
    from force.review import ask_for_verdict

    reviewed = context.inputs["steps"].get(context.reviewed_step_id or "", {})
    if context.ask_verdict is not None:
        verdict_name, comment = context.ask_verdict(step, reviewed)
    else:
        verdict_name, comment = ask_for_verdict(step, reviewed)
    return StepOutcome(
        result={"verdict": verdict_name, "comment": comment},
        details={"reviewer": context.reviewer, "reviewedStep": context.reviewed_step_id},
    )


def run_upload(step: Step, context: StepContext) -> StepOutcome:
    """Take the files the person named for a file-upload step and copy them into the run."""
    given = str(context.inputs.get("input", {}).get(step.upload_input, "")).strip()
    bases = [Path.cwd(), context.workflow_dir]

    def locate(text: str) -> Path | None:
        path = Path(text).expanduser()
        return next((found for found in ([path] if path.is_absolute() else [base / path for base in bases]) if found.exists()), None)

    whole = locate(given) if given != "" else None
    named = [whole] if whole is not None else [locate(part.strip('"')) for part in shlex.split(given, posix=sys.platform != "win32")]
    if given == "" or any(path is None for path in named):
        raise StepFailure(f"{step.id}: could not find '{given}'. Give a folder, or file paths separated by spaces.")
    files: list[Path] = []
    for path in named:
        files += sorted(entry for entry in path.iterdir() if entry.is_file() and not entry.name.startswith(".")) if path.is_dir() else [path]  # type: ignore[union-attr]
    config = (step.ui or {}).get("config", {})
    accepted = [kind.lower() for kind in config.get("acceptedTypes", []) if kind.startswith(".")]
    kept = [path for path in files if len(accepted) == 0 or path.suffix.lower() in accepted]
    if len(kept) < int(config.get("minFiles", 1)):
        raise StepFailure(f"{step.id}: no usable files in '{given}'. Accepted: {', '.join(accepted) or 'any file'}.")
    names = [path.name for path in kept]
    repeated = sorted({name for name in names if names.count(name) > 1})
    if len(repeated) > 0:
        raise StepFailure(f"{step.id}: more than one file is called {', '.join(repeated)}. Give each file a different name.")
    folder = context.step_dir / "files"
    folder.mkdir(exist_ok=True)
    listed = []
    for path in kept:
        shutil.copy2(path, folder / path.name)
        listed.append({"name": path.name, "bytes": path.stat().st_size, "sha256": hashlib.sha256(path.read_bytes()).hexdigest()})
    skipped = [path.name for path in files if path not in kept]
    return StepOutcome(result={"files": listed, "skipped": skipped, "from": given, "uploadFolder": str(folder)}, details={"uploadedBy": context.reviewer})


Executor = Callable[[Step, StepContext], StepOutcome]


def load_executors() -> dict[str, Executor]:
    return {"script": run_script, "agent": run_agent, "human": run_human, "upload": run_upload}
