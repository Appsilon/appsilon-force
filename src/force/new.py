from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def write_workflow(folder: Path, workflow: dict[str, Any]) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    workflow_path = folder / "workflow.wd.json"
    workflow_path.write_text(json.dumps(workflow, indent=2) + "\n", encoding="utf-8")

    simulated_dir = folder / "simulated"
    simulated_dir.mkdir(exist_ok=True)
    for step in workflow["steps"]:
        if step["executor"] == "agent" and not (simulated_dir / f"{step['id']}.json").exists():
            placeholder = {
                "result": "Replace this with what you expect the agent to return.",
                "confidence": 0.5,
                "confidence_rationale": "Prepared example output; no model was called.",
            }
            (simulated_dir / f"{step['id']}.json").write_text(json.dumps(placeholder, indent=2) + "\n", encoding="utf-8")
    return workflow_path
