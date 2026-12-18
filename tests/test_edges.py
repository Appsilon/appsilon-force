"""The cases one step off the usual path: each of these was a real bug."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

import pytest

from force import worker
from force.agentic import run_with_tools
from force.audit import AuditTrail, read_events, verify_chain
from force.definition import WorkflowDefinition, find_problems, load_definition
from force.engine import run_workflow
from force.executors import CONTAINER_INPUT, CONTAINER_OUTPUT
from force.files import find_paths
from force.importer import import_workflow
from force.report import _step_rows
from test_workflows import _home, _scripted_model

FIXTURES = Path(__file__).parent / "fixtures"
END = {"id": "done", "name": "Done", "type": "terminal", "executor": "human"}


@pytest.mark.parametrize(("name", "editable"), [("cdisc-core-validation", True), ("package-validation", False)])
def test_the_real_mediforce_workflows_import_into_ones_force_can_run(name: str, editable: bool) -> None:
    result = import_workflow(json.loads((FIXTURES / f"{name}.wd.json").read_text(encoding="utf-8")))

    assert find_problems(WorkflowDefinition.model_validate(result.workflow)) == []
    assert result.editable is editable


def test_a_review_that_rejects_to_a_real_step_keeps_that_step_when_imported() -> None:
    source = {
        "name": "notice", "title": "Notice",
        "steps": [
            {"id": "write", "name": "Write", "executor": "agent", "autonomyLevel": "L4", "agent": {"prompt": "Write it."}},
            {"id": "check", "name": "Check", "type": "review", "executor": "human", "verdicts": {
                "approve": {"target": "done"}, "revise": {"target": "write"}, "reject": {"target": "tell-author"}}},
            {"id": "tell-author", "name": "Tell Author", "executor": "script", "script": {"inlineScript": "print('told')", "runtime": "python"}},
            END,
        ],
        "transitions": [{"from": "write", "to": "check"}, {"from": "check", "to": "done"}, {"from": "check", "to": "write"},
                        {"from": "check", "to": "tell-author"}, {"from": "tell-author", "to": "done"}],
    }
    result = import_workflow(source)

    check = next(step for step in result.workflow["steps"] if step["id"] == "check")
    assert check["verdicts"]["reject"]["target"] == "tell-author"
    assert result.editable is False


def test_reopening_during_a_run_that_already_passed_a_review_does_not_look_for_that_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    run_dir = tmp_path / ".force" / "runs" / "past-review"
    run_dir.mkdir(parents=True)
    (run_dir / "manifest.json").write_text(json.dumps({"workflow": {"title": "Past", "name": "past"}, "workflowFile": str(tmp_path / "w.wd.json"), "input": {}}), encoding="utf-8")
    (run_dir / worker.ALIVE).touch()
    notes = [{"event": "waiting"}, {"event": "started", "name": "Long Step", "executor": "script", "details": {}}]
    (run_dir / worker.PROGRESS).write_text("".join(json.dumps(note) + "\n" for note in notes), encoding="utf-8")

    async def drive() -> tuple[str, list[str]]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause(0.6)
            return app.runs[0].state, [line.plain for line in app.runs[0].log_lines]

    state, log = asyncio.run(drive())
    assert state == "running"
    assert any("Long Step" in line for line in log)


def test_a_workflow_file_that_cannot_be_read_is_shown_as_such(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    (tmp_path / "notes.wd.json").write_text("{", encoding="utf-8")

    async def drive() -> str:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause(0.3)
            await pilot.press("ctrl+r")
            await pilot.pause(0.3)
            return str(app.query_one("#asks").render())

    assert "cannot be read" in asyncio.run(drive())


def test_a_sentence_ending_in_a_folder_name_does_not_send_that_folder(tmp_path: Path) -> None:
    (tmp_path / "documents").mkdir()
    (tmp_path / "documents" / "private.txt").write_text("secret", encoding="utf-8")

    assert find_paths("Summarise the attached documents.", [tmp_path]) == []
    assert find_paths("Summarise documents/private.txt.", [tmp_path]) == [tmp_path / "documents" / "private.txt"]


def test_a_failed_api_call_does_not_show_the_secret_to_the_model_or_the_record(tmp_path: Path) -> None:
    secret = "sk-very-secret-value"
    definition = WorkflowDefinition.model_validate({
        "name": "call", "steps": [{"id": "call", "name": "Call", "executor": "agent", "autonomyLevel": "L4", "agent": {"prompt": "Call it."}}, END],
        "transitions": [{"from": "call", "to": "done"}]})
    seen: list[dict[str, Any]] = []
    turns = [
        [("http_request", {"url": "http://127.0.0.1:9/", "headers": {"Authorization": "Bearer {{TOKEN}}\n"}}),
         ("http_request", {"url": "http://127.0.0.1:9/?key={{TOKEN}}&q=two words"})],
        [("write_file", {"path": "/output/result.json", "content": "{}"})],
    ]
    shown: list[str] = []
    (tmp_path / "step").mkdir()
    _, record = run_with_tools(definition.steps[0], "openrouter/test", [], {}, tmp_path / "step", {"TOKEN": secret}, shown.append, _scripted_model(turns, seen))

    assert secret not in json.dumps(seen) + json.dumps(record) + "".join(shown)
    assert "{{TOKEN}}" in json.dumps(seen)


def test_a_script_that_leaves_an_unreadable_result_ends_the_run_as_failed(tmp_path: Path) -> None:
    workflow = {"name": "broken", "steps": [
        {"id": "write", "name": "Write", "executor": "script", "script": {"inlineScript": "open('result.json', 'w').write('not json')", "runtime": "python"}}, END],
        "transitions": [{"from": "write", "to": "done"}]}
    path = tmp_path / "broken" / "workflow.wd.json"
    path.parent.mkdir()
    path.write_text(json.dumps(workflow), encoding="utf-8")
    definition, definition_hash = load_definition(path)
    run_dir = run_workflow(definition, definition_hash, path, tmp_path / "runs", {}, True, "tester", "", lambda kind, step, payload: None)

    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "failed"
    assert read_events(run_dir / "audit.jsonl")[-1]["type"] == "run.finished"


def test_only_a_path_that_is_exactly_the_container_folder_is_rewritten() -> None:
    script = "open('data/output.csv'); get('https://api.example.com/output/latest'); open('/outputs/a'); open('/output/result.json'); open('/output/input.json')"

    rewritten = CONTAINER_OUTPUT.sub("STEP", CONTAINER_INPUT.sub("HANDED", script))

    assert rewritten == "open('data/output.csv'); get('https://api.example.com/output/latest'); open('/outputs/a'); open('STEP/result.json'); open('HANDED')"


def test_an_audit_trail_with_its_last_events_cut_off_is_not_intact(tmp_path: Path) -> None:
    trail = AuditTrail(tmp_path / "audit.jsonl")
    for kind in ("run.started", "step.completed", "run.finished"):
        trail.append(kind)
    events = read_events(tmp_path / "audit.jsonl")

    assert verify_chain(events, trail.last_hash) is True
    assert verify_chain(events[:-1]) is True
    assert verify_chain(events[:-1], trail.last_hash) is False


def test_an_agent_output_with_a_verdict_field_is_not_reported_as_a_human_decision() -> None:
    events = [{"type": "step.completed", "step": "judge", "timestamp": "", "data": {"result": {"verdict": "pass", "reason": "all fine"}}}]

    row = _step_rows(events, {"judge": {"name": "Judge", "executor": "agent"}})[0]

    assert row["verdict"] is None
    assert "all fine" in row["result_text"]


def test_a_protected_workflow_is_unlocked_into_one_the_designer_edits_and_the_original_is_kept(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    imported = import_workflow(json.loads((FIXTURES / "package-validation.wd.json").read_text(encoding="utf-8"))).workflow
    path = tmp_path / "package-validation" / "workflow.wd.json"
    path.parent.mkdir()
    path.write_text(json.dumps(imported), encoding="utf-8")

    async def drive() -> tuple[bool, bool, str]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause(0.3)
            protected = app.editable
            await pilot.press("u")
            await pilot.pause(0.3)
            asked = str(app.screen.query_one("#confirm .quiet").render())
            await pilot.press("u")
            await pilot.pause(0.3)
            return protected, app.editable, asked

    protected, unlocked, asked = asyncio.run(drive())
    assert (protected, unlocked) == (False, True)
    assert "reassess" in asked
    assert json.loads((path.parent / "workflow.original.json").read_text(encoding="utf-8")) == imported
    rewritten = WorkflowDefinition.model_validate(json.loads(path.read_text(encoding="utf-8")))
    assert find_problems(rewritten) == []
    assert set(next(step for step in rewritten.steps if len(step.verdicts) > 0).verdicts) == {"approve", "revise", "reject"}


def test_unlock_keeps_a_script_in_its_own_language_and_names_every_path_it_drops() -> None:
    from force.draft import to_workflow, unlock

    source = {
        "name": "sort", "title": "Sort",
        "steps": [
            {"id": "count", "name": "Count", "executor": "script", "script": {"inlineScript": "x <- 1", "runtime": "r"}},
            {"id": "sort", "name": "Sort", "type": "decision", "executor": "human", "verdicts": {"serious": {"target": "narrative"}, "routine": {"target": "log"}}},
            {"id": "narrative", "name": "Narrative", "executor": "script", "script": {"inlineScript": "print(1)", "runtime": "python"}},
            {"id": "log", "name": "Log", "executor": "script", "script": {"inlineScript": "print(2)", "runtime": "python"}},
            END,
        ],
        "transitions": [{"from": "count", "to": "sort"}, {"from": "sort", "to": "narrative"}, {"from": "sort", "to": "log"},
                        {"from": "narrative", "to": "done"}, {"from": "log", "to": "done"}],
    }
    draft, changes = unlock(source)

    assert draft is not None
    assert "['Rscript', '-e', 'x <- 1']" in to_workflow(draft)["steps"][0]["script"]["inlineScript"]
    assert any("the path to Log is no longer taken" in change for change in changes)


def test_a_command_timeout_sent_as_text_is_still_a_number(tmp_path: Path) -> None:
    from force.agentic import Workspace, _use

    workspace = Workspace.__new__(Workspace)
    workspace.run = lambda command, timeout: (0, f"waited {timeout}")  # type: ignore[method-assign]

    told, _ = _use("run_command", {"command": "true", "timeout_seconds": "30"}, workspace, 100.0)

    assert "waited 30" in told


def test_the_changelog_has_a_section_for_the_current_version_and_one_for_what_is_next() -> None:
    from force.docs import build_docs

    root = Path(__file__).parent.parent
    version = re.search(r'^version = "([^"]+)"', (root / "pyproject.toml").read_text(encoding="utf-8"), re.MULTILINE).group(1)
    changelog = (root / "CHANGELOG.md").read_text(encoding="utf-8")

    assert "## [Unreleased]" in changelog
    assert f"## [{version}]" in changelog, f"add a section for {version} to CHANGELOG.md"
    assert 'id="changelog"' in build_docs()
