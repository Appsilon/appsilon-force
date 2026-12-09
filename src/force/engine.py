from __future__ import annotations

import hashlib
import json
import platform
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any, Callable

from force.agentic import workflow_env
from force.audit import AuditTrail, read_events
from force.definition import Step, WorkflowDefinition
from force.executors import Paused, StepContext, load_executors

MAX_VISITS_PER_STEP = 5
PINNED_PACKAGES = ["appsilon-force", "pydantic", "textual", "typer", "jinja2"]

ProgressCallback = Callable[[str, Step, dict[str, Any]], None]


@dataclass
class RunOptions:
    simulate: bool
    reviewer: str
    model_override: str
    on_progress: ProgressCallback
    ask_verdict: Any = None


def _package_versions() -> dict[str, str]:
    versions: dict[str, str] = {}
    for package in PINNED_PACKAGES:
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = "not installed"
    return versions


def _write_json(path: Path, payload: Any) -> None:
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")


def _located(value: Any, workflow_dir: Path) -> Any:
    """A file or folder named from where Force was started, as a full path, so a script running in the workflow's folder finds it."""
    if not isinstance(value, str) or value.strip() == "":
        return value
    try:
        here = Path.cwd() / Path(value).expanduser()
        return str(here.resolve()) if here.exists() and not (workflow_dir / value).exists() else value
    except OSError:
        return value


def new_run_dir(runs_dir: Path, workflow_name: str) -> Path:
    """Make a run's folder, named for the time and the workflow, with a number added when two start in the same second."""
    base_id = f"{datetime.now(timezone.utc).strftime('%Y%m%d-%H%M%S')}-{workflow_name}"
    run_dir = runs_dir.resolve() / base_id
    number = 2
    while run_dir.exists():
        run_dir = runs_dir.resolve() / f"{base_id}-{number}"
        number += 1
    run_dir.mkdir(parents=True)
    return run_dir


def run_workflow(
    definition: WorkflowDefinition,
    definition_hash: str,
    workflow_path: Path,
    runs_dir: Path,
    workflow_input: dict[str, Any],
    simulate: bool,
    reviewer: str,
    model_override: str,
    on_progress: ProgressCallback,
    ask_verdict: Any = None,
    run_dir: Path | None = None,
) -> Path:
    workflow_input = {name: _located(value, workflow_path.resolve().parent) for name, value in workflow_input.items()}
    started_at = datetime.now(timezone.utc)
    run_dir = run_dir or new_run_dir(runs_dir, definition.name)
    run_id = run_dir.name
    (run_dir / "steps").mkdir()

    manifest: dict[str, Any] = {
        "runId": run_id,
        "workflow": {"name": definition.name, "title": definition.title, "sha256": definition_hash},
        "workflowFile": str(workflow_path.resolve()),
        "input": workflow_input,
        "inputSha256": hashlib.sha256(json.dumps(workflow_input, sort_keys=True).encode("utf-8")).hexdigest(),
        "startedAt": started_at.isoformat(timespec="seconds"),
        "runBy": reviewer,
        "python": platform.python_version(),
        "platform": platform.platform(),
        "packages": _package_versions(),
        "models": [],
        "status": "running",
    }
    _write_json(run_dir / "manifest.json", manifest)

    (run_dir / "workflow.wd.json").write_bytes(workflow_path.read_bytes())
    audit = AuditTrail(run_dir / "audit.jsonl")
    audit.append("run.started", data={"workflowSha256": definition_hash, "runBy": reviewer})
    state = {"current": definition.steps[0].id, "previous": None, "outputs": {}, "visits": {}, "pending": False}
    options = RunOptions(simulate, reviewer, model_override, on_progress, ask_verdict)
    return _drive(run_dir, definition, workflow_path, workflow_input, manifest, audit, state, options)


def resume_workflow(
    run_dir: Path,
    simulate: bool,
    reviewer: str,
    model_override: str,
    on_progress: ProgressCallback,
    ask_verdict: Any = None,
) -> Path:
    """Carry on a run left waiting at a human step. Nothing already done is run again, and the same audit trail is added to."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    definition = WorkflowDefinition.model_validate(json.loads((run_dir / "workflow.wd.json").read_text(encoding="utf-8")))
    audit = AuditTrail(run_dir / "audit.jsonl")
    audit.append("run.resumed", state["current"], {"resumedBy": reviewer})
    options = RunOptions(simulate, reviewer, model_override, on_progress, ask_verdict)
    return _drive(run_dir, definition, Path(manifest["workflowFile"]), manifest["input"], manifest, audit, state, options)


def waiting_runs(runs_dir: Path) -> list[Path]:
    return sorted(path.parent for path in runs_dir.glob("*/state.json"))


def _drive(
    run_dir: Path,
    definition: WorkflowDefinition,
    workflow_path: Path,
    workflow_input: dict[str, Any],
    manifest: dict[str, Any],
    audit: AuditTrail,
    state: dict[str, Any],
    options: RunOptions,
) -> Path:
    executors = load_executors()
    outputs: dict[str, Any] = state["outputs"]
    visits: dict[str, int] = state["visits"]
    current_step_id: str | None = state["current"]
    previous_step_id: str | None = state["previous"]
    resuming: bool = state["pending"]
    on_progress = options.on_progress
    status = "completed"

    while current_step_id is not None:
        step = definition.step(current_step_id)
        if step.type == "terminal":
            audit.append("run.reached-terminal", step.id)
            status = step.id
            break

        if resuming is True:
            resuming = False
            attempt = visits[step.id]
            step_dir = run_dir / "steps" / f"{step.id}-{attempt}"
            inputs = json.loads((step_dir / "input.json").read_text(encoding="utf-8"))
        else:
            visits[step.id] = visits.get(step.id, 0) + 1
            if visits[step.id] > MAX_VISITS_PER_STEP:
                audit.append("run.failed", step.id, {"error": "too many visits to one step"})
                status = "failed"
                break

            attempt = visits[step.id]
            step_dir = run_dir / "steps" / f"{step.id}-{attempt}"
            step_dir.mkdir()
            inputs = {"input": workflow_input, "steps": outputs}
            _write_json(step_dir / "input.json", inputs)

            on_progress("started", step, {"attempt": attempt})
            audit.append("step.started", step.id, {"executor": step.executor, "attempt": attempt})
        kind = "upload" if step.is_upload else step.executor
        if kind == "human":
            waiting = {"current": step.id, "previous": previous_step_id, "outputs": outputs, "visits": visits, "pending": True}
            _write_json(run_dir / "state.json", waiting)
            _write_json(run_dir / "manifest.json", {**manifest, "status": "waiting"})
        context = StepContext(
            workflow_dir=workflow_path.resolve().parent,
            step_dir=step_dir,
            attempt=attempt,
            inputs=inputs,
            reviewed_step_id=previous_step_id,
            simulate=options.simulate,
            reviewer=options.reviewer,
            model_override=options.model_override,
            ask_verdict=options.ask_verdict,
            env=workflow_env(definition.env),
            on_action=lambda text, step=step: on_progress("action", step, {"text": text}),
        )
        clock_start = time.monotonic()
        try:
            outcome = executors[kind](step, context)
        except Paused:
            audit.append("run.paused", step.id)
            return run_dir
        except KeyboardInterrupt:
            audit.append("step.stopped", step.id, {"reason": "closed without a decision"})
            on_progress("stopped", step, {})
            status = "stopped"
            break
        except Exception as failure:
            audit.append("step.failed", step.id, {"error": str(failure)})
            on_progress("failed", step, {"error": str(failure)})
            status = "failed"
            break
        if kind == "human" and read_events(audit.path)[-1]["hash"] != audit.last_hash:
            on_progress("failed", step, {"error": "this run was carried forward somewhere else while it waited here, so this decision was not used"})
            return run_dir
        duration_seconds = round(time.monotonic() - clock_start, 2)
        (run_dir / "state.json").unlink(missing_ok=True)

        _write_json(step_dir / "result.json", outcome.result)
        outputs[step.id] = outcome.result
        details = {**outcome.details, "attempt": attempt, "durationSeconds": duration_seconds}
        if step.executor == "agent":
            manifest["models"].append({"step": step.id, "model": details.get("model"), "simulated": details.get("simulated")})
        audit.append("step.completed", step.id, {"result": outcome.result, **details})
        on_progress("completed", step, {"result": outcome.result, **details})

        previous_step_id = step.id
        verdict_name = outcome.result.get("verdict") if len(step.verdicts) > 0 else None
        if verdict_name is not None:
            current_step_id = step.verdicts[verdict_name].target
        else:
            route_context = {"output": outcome.result, "variables": workflow_input, "verdict": verdict_name}
            current_step_id = definition.next_step_id(step.id, route_context)
            if current_step_id is None:
                audit.append("run.failed", step.id, {"error": "no transition matched this step's output"})
                on_progress("failed", step, {"error": "no transition matched this step's output"})
                status = "failed"
                break

    (run_dir / "state.json").unlink(missing_ok=True)
    manifest["status"] = status
    manifest["finishedAt"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    audit.append("run.finished", data={"status": status})
    manifest["auditHeadHash"] = audit.last_hash
    _write_json(run_dir / "manifest.json", manifest)
    return run_dir
