from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from force.config import apply_credentials
from force.definition import Step, WorkflowDefinition, load_definition
from force.engine import resume_workflow, run_workflow
from force.executors import Paused
from force.report import write_report

PROGRESS = "progress.jsonl"


def start_worker(run_dir: Path) -> subprocess.Popen[bytes]:
    """Carry a run forward in a process of its own, so it keeps going when the home screen, or its terminal, is closed."""
    apart: dict[str, Any] = (
        {"creationflags": subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP}  # type: ignore[attr-defined]
        if sys.platform == "win32"
        else {"start_new_session": True}
    )
    quiet = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    return subprocess.Popen([sys.executable, "-m", "force.worker", str(run_dir)], **quiet, **apart)


def _note(run_dir: Path, event: str, **facts: Any) -> None:
    with (run_dir / PROGRESS).open("a", encoding="utf-8") as progress:
        progress.write(json.dumps({"event": event, **facts}, default=str) + "\n")


def work(run_dir: Path) -> None:
    """Start the run its start.json describes, or continue one stopped at a review with the choice in decision.json.

    Each step's progress is added to progress.jsonl for the home screen to read. The last line says how it ended:
    waiting at a review, or finished with a status and a report.
    """
    apply_credentials()

    def on_progress(event: str, step: Step, details: dict[str, Any]) -> None:
        _note(run_dir, event, name=step.name, executor=step.executor, decides=len(step.verdicts) > 0, details=details)

    def pause(step: Step, payload: dict[str, Any]) -> tuple[str, str]:
        raise Paused

    try:
        if (run_dir / "state.json").exists():
            order = json.loads((run_dir / "decision.json").read_text(encoding="utf-8"))
            (run_dir / "decision.json").unlink()
            decisions = [(str(order["verdict"]), str(order["comment"]))]
            resume_workflow(run_dir, False, order["reviewer"], order["model"], on_progress,
                            lambda step, payload: decisions.pop() if decisions else pause(step, payload))
        else:
            order = json.loads((run_dir / "start.json").read_text(encoding="utf-8"))
            definition, definition_hash = load_definition(Path(order["workflow"]))
            run_workflow(definition, definition_hash, Path(order["workflow"]), run_dir.parent, order["input"], False,
                         order["reviewer"], order["model"], on_progress, pause, run_dir)
        if (run_dir / "state.json").exists():
            _note(run_dir, "waiting")
            return
        kept = WorkflowDefinition.model_validate(json.loads((run_dir / "workflow.wd.json").read_text(encoding="utf-8")))
        lookup = {step.id: {"name": step.name, "description": step.description, "executor": step.executor} for step in kept.steps}
        report = write_report(run_dir, lookup)
        status = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"]
        _note(run_dir, "ended", status=status, report=str(report))
    except Exception as error:
        _note(run_dir, "ended", status=f"failed: {error}", report=None)


if __name__ == "__main__":
    work(Path(sys.argv[1]))
