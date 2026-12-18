from __future__ import annotations

import asyncio
import json
import os
import re
import sys
import time
from pathlib import Path
from typing import Any

import pytest

from force import preferences
from force.definition import InputField, WorkflowDefinition, find_problems
from force.expressions import evaluate, problem_with
from force.app import HomeApp, workflow_title
from force.draft import STARTER_SCRIPT, Draft, DraftStep, draft_problems, inputs_from_text, to_workflow
from force.inputs import InputError, InputsScreen, coerce, collect, from_arguments, from_assignments
from force.ui import ScreenApp
from force.importer import ADDED, MANUAL, RUNS, import_workflow, report_markdown
from force.new import write_workflow

MEDIFORCE_STYLE: dict[str, Any] = {
    "name": "sample",
    "title": "Sample",
    "roles": ["reviewer"],
    "steps": [
        {"id": "intake", "name": "Intake", "executor": "human", "params": [{"name": "studyId", "type": "string"}]},
        {"id": "prepare", "name": "Prepare", "executor": "script",
         "script": {"image": "some-image:latest", "command": "python /opt/prepare.py"}},
        {"id": "tidy", "name": "Tidy", "executor": "script",
         "script": {"inlineScript": "print('ok')", "runtime": "python"}},
        {"id": "draft", "name": "Draft", "executor": "agent", "autonomyLevel": "L3",
         "agent": {"prompt": "Draft it.", "model": "anthropic/some-model", "skills": [{"id": "summarise"}]}},
        {"id": "route", "name": "Route", "type": "decision", "executor": "human"},
        {"id": "notify", "name": "Notify", "executor": "action", "action": {"kind": "email", "config": {}}},
        {"id": "done", "name": "Done", "type": "terminal", "executor": "human"},
        {"id": "rejected", "name": "Rejected", "type": "terminal", "executor": "human"},
    ],
    "transitions": [
        {"from": "intake", "to": "prepare"},
        {"from": "prepare", "to": "tidy"},
        {"from": "tidy", "to": "draft"},
        {"from": "draft", "to": "route"},
        {"from": "route", "to": "notify", "when": "output.ok == true"},
        {"from": "route", "to": "rejected", "when": "else"},
        {"from": "notify", "to": "done"},
    ],
}


def test_conditions_follow_the_mediforce_grammar() -> None:
    context = {"output": {"route": "collaborative", "count": 3, "nested": {"flag": True}}, "verdict": "approve"}
    assert evaluate('output.route == "collaborative"', context) is True
    assert evaluate("output.count >= 3 && !(output.count > 5)", context) is True
    assert evaluate('output.nested.flag == false || verdict == "approve"', context) is True
    assert evaluate("output.missing == null", context) is True
    assert problem_with("output.route ==") is not None
    assert problem_with("somewhere.else == 1") is not None


def test_import_produces_a_workflow_force_can_run() -> None:
    result = import_workflow(MEDIFORCE_STYLE)
    outcomes = {note.step_id: note.outcome for note in result.notes}

    assert find_problems(WorkflowDefinition.model_validate(result.workflow)) == []
    assert outcomes["intake"] == MANUAL
    assert outcomes["prepare"] == MANUAL
    assert outcomes["tidy"] == RUNS
    assert outcomes["draft"] == RUNS
    assert next(step for step in result.workflow["steps"] if step["id"] == "draft")["agent"]["skills"] == ["summarise"]
    assert outcomes["draft-review"] == ADDED
    assert outcomes["route"] == MANUAL
    assert outcomes["notify"] == MANUAL
    assert any("roles" in entry for entry in result.general)
    assert result.agent_models == ["anthropic/some-model"]


def test_import_writes_a_migration_guide_for_container_and_form_steps() -> None:
    result = import_workflow(MEDIFORCE_STYLE)
    guides = {guide.step_name: guide for guide in result.guides}

    assert set(guides) == {"Intake", "Prepare"}
    assert any("some-image:latest" in action for action in guides["Prepare"].actions)
    assert any("studyId" in action for action in guides["Intake"].actions)
    assert result.input_template == {"studyId": "string"}
    assert "## Migration guide" in report_markdown("Sample", result)


def test_import_warns_about_fan_out() -> None:
    fanned = {**MEDIFORCE_STYLE, "transitions": [*MEDIFORCE_STYLE["transitions"], {"from": "tidy", "to": "notify"}]}
    result = import_workflow(fanned)

    assert any("Fan-out is not supported" in warning for warning in result.warnings)
    assert {"from": "tidy", "to": "notify"} not in result.workflow["transitions"]


def test_import_turns_a_routing_decision_into_a_choice() -> None:
    converted = import_workflow(MEDIFORCE_STYLE).workflow
    route = next(step for step in converted["steps"] if step["id"] == "route")

    assert {"notify", "rejected", "stop"} == set(route["verdicts"].keys())
    assert not any(transition["from"] == "route" for transition in converted["transitions"])


def test_import_adds_the_review_mediforce_does_implicitly() -> None:
    converted = import_workflow(MEDIFORCE_STYLE).workflow
    review = next(step for step in converted["steps"] if step["id"] == "draft-review")

    assert review["verdicts"]["approve"]["target"] == "route"
    assert review["verdicts"]["revise"]["target"] == "draft"
    assert {"from": "draft", "to": "draft-review"} in converted["transitions"]


SAMPLE_DRAFT = Draft(
    title="Protocol Deviation Summary",
    steps=[
        DraftStep(kind="script", name="Load Deviations", script="print('x')"),
        DraftStep(kind="agent", name="Summarise", prompt="Summarise them."),
        DraftStep(kind="review", name="Medical Review", send_back_to="Summarise"),
    ],
)


def test_draft_becomes_a_valid_workflow_written_with_a_prepared_output(tmp_path: Path) -> None:
    workflow = to_workflow(SAMPLE_DRAFT)
    workflow_path = write_workflow(tmp_path / "created", workflow)
    review = next(step for step in workflow["steps"] if step["id"] == "medical-review")
    agent = next(step for step in workflow["steps"] if step["id"] == "summarise")

    assert draft_problems(SAMPLE_DRAFT) == []
    assert find_problems(WorkflowDefinition.model_validate(json.loads(workflow_path.read_text()))) == []
    assert review["verdicts"]["revise"]["target"] == "summarise"
    assert review["verdicts"]["approve"]["target"] == "done"
    assert "steps['medical-review']" in agent["agent"]["prompt"]
    assert (tmp_path / "created" / "simulated" / "summarise.json").exists()


def test_draft_problems_are_explained() -> None:
    broken = Draft(title="", steps=[DraftStep(kind="review", name="Check"), DraftStep(kind="agent", name="Write")])
    problems = draft_problems(broken)

    assert any("title" in problem for problem in problems)
    assert any("cannot come first" in problem for problem in problems)
    assert any("what the agent should do" in problem for problem in problems)


def test_preferences_screen_saves_what_was_chosen(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "present")
    monkeypatch.setattr(preferences, "list_models", lambda provider_key, typed_key="": [f"{provider_key}/alpha", f"{provider_key}/beta"])
    starting = {"reviewer_name": "Ada", "theme": "dark", "model": "openrouter/beta", "open_report": True}

    async def drive() -> dict[str, Any] | None:
        app = preferences.PreferencesApp(starting)
        async with app.run_test(size=(100, 44)) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            app.screen.query_one("#theme").value = "light"
            app.screen.query_one("#reviewer-name").value = "Grace"
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
        return app.return_value

    outcome = asyncio.run(drive())

    assert outcome is not None
    assert outcome["settings"] == {"reviewer_name": "Grace", "theme": "light", "model": "openrouter/beta", "open_report": True, "directory": "~/Force"}
    assert outcome["api_key"] is None

    async def narrow(typed: str) -> tuple[list[str], str]:
        app = preferences.PreferencesApp(starting)
        async with app.run_test(size=(100, 44)) as pilot:
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            app.screen.query_one("#model-filter").value = typed
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
        return typed, app.return_value["settings"]["model"]

    assert asyncio.run(narrow("ALP"))[1] == "openrouter/alpha"
    assert asyncio.run(narrow("vendor/new-model"))[1] == "openrouter/vendor/new-model"


def test_preferences_screen_cancel_saves_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preferences, "list_models", lambda provider_key, typed_key="": [])

    async def drive() -> dict[str, Any] | None:
        app = preferences.PreferencesApp({"reviewer_name": "", "theme": "dark", "model": "", "open_report": True})
        async with app.run_test(size=(100, 44)) as pilot:
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
        return app.return_value

    assert asyncio.run(drive()) is None


def test_inputs_come_from_arguments_assignments_and_types() -> None:
    fields = [InputField(name="study"), InputField(name="count", type="number"), InputField(name="words")]

    assert from_arguments(fields, ["FRC-101", "3", "kahwa", "coffee", "cafe"]) == {
        "study": "FRC-101", "count": "3", "words": "kahwa coffee cafe",
    }
    assert from_arguments([InputField(name="words")], ["kahwa", "coffee", "cafe"]) == {"words": "kahwa coffee cafe"}
    assert from_arguments([], ["loose"]) == {"args": ["loose"]}
    assert from_assignments(["study=FRC-101", "note=a=b"]) == {"study": "FRC-101", "note": "a=b"}
    assert coerce(fields[1], "3") == 3
    with pytest.raises(InputError):
        coerce(fields[1], "three")
    with pytest.raises(InputError):
        from_assignments(["missing-equals"])


def test_a_missing_needed_input_is_named_when_nobody_can_be_asked() -> None:
    fields = [InputField(name="words", required=True, description="Three words")]

    with pytest.raises(InputError, match="words"):
        collect(fields, {}, interactive=False)
    assert collect(fields, {"words": "a b c"}, interactive=False) == {"words": "a b c"}


def test_input_form_collects_values_and_insists_on_needed_ones() -> None:
    fields = [InputField(name="words", required=True), InputField(name="tone", options=["plain", "formal"])]

    async def drive() -> tuple[bool, dict[str, Any] | None]:
        app = ScreenApp(InputsScreen("Etymology", fields, {}), "dark")
        async with app.run_test(size=(100, 40)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
            refused = app.is_running
            app.screen.query_one("#field-0").value = "kahwa coffee cafe"
            app.screen.query_one("#field-1").value = "formal"
            await pilot.press("ctrl+s")
            await pilot.pause()
        return refused, app.return_value

    refused, answers = asyncio.run(drive())

    assert refused is True
    assert answers == {"words": "kahwa coffee cafe", "tone": "formal"}


def test_draft_inputs_become_trigger_inputs_and_show_in_the_designer() -> None:
    draft = SAMPLE_DRAFT.model_copy(deep=True)
    draft.inputs = inputs_from_text("words: three words to compare\nstudy")
    workflow = to_workflow(draft)

    assert draft_problems(draft) == []
    assert [entry["name"] for entry in workflow["triggerInput"]] == ["words", "study"]
    assert WorkflowDefinition.model_validate(workflow).triggerInput[0].required is True
    assert any("one word" in problem for problem in draft_problems(Draft(title="T", inputs=inputs_from_text("two words: x"), steps=draft.steps)))


def test_agent_reply_with_text_after_the_json_is_still_read():
    from force.executors import StepFailure, _parse_json_object

    assert _parse_json_object('Here you go:\n{"a": {"b": 1}}\n\n{"confidence": 0.9}') == {"a": {"b": 1}}
    assert _parse_json_object('```json\n{"a": 1}\n```\nNote: uses {braces}.') == {"a": 1}
    try:
        _parse_json_object("no object here {oops")
    except StepFailure:
        return
    raise AssertionError("expected a StepFailure")


def test_agent_reply_is_checked_against_the_step_contract():
    from force.contract import ContractError, check_reply, reply_schema

    schema = {"type": "object", "required": ["paragraph"], "properties": {"paragraph": {"type": "string"}, "sources": {"type": "array"}}}
    good = {"paragraph": "Text.", "confidence": 0.8, "confidence_rationale": "Clear.", "extra": 1}
    assert check_reply(good, schema)["extra"] == 1
    assert reply_schema(schema)["required"] == ["paragraph", "confidence", "confidence_rationale"]
    for bad in ({"confidence": 0.8, "confidence_rationale": "x"}, {**good, "confidence": 3}, {**good, "paragraph": ["a"]}):
        try:
            check_reply(bad, schema)
        except ContractError:
            continue
        raise AssertionError(f"expected a ContractError for {bad}")
    try:
        check_reply({"anything": 1}, None)
    except ContractError as error:
        assert "confidence" in str(error)


def test_model_gets_one_more_try_when_its_reply_breaks_the_contract(tmp_path, monkeypatch):
    from force import llm

    from force.definition import AgentConfig, Step
    from force.executors import StepContext, run_agent

    replies = iter(['{"paragraph": 5}', '{"paragraph": "Fixed.", "confidence": 0.9, "confidence_rationale": "ok"}'])

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.delenv("FORCE_MODEL", raising=False)
    monkeypatch.setattr(llm, "complete", lambda model, messages, tools=None: {"content": next(replies)})
    schema = {"type": "object", "required": ["paragraph"], "properties": {"paragraph": {"type": "string"}}}
    step = Step(id="write", name="Write", executor="agent", agent=AgentConfig(prompt="Write.", model="openai/gpt-4o", outputSchema=schema))
    context = StepContext(workflow_dir=tmp_path, step_dir=tmp_path, attempt=1, inputs={"steps": {}, "input": {}},
                          reviewed_step_id=None, simulate=False, reviewer="t", model_override="")
    outcome = run_agent(step, context)
    assert outcome.result == {"paragraph": "Fixed."}
    assert outcome.details["reply_attempts"] == 2


def test_designer_returns_become_the_output_schema():
    from force.draft import Draft, DraftStep, returns_as_text, returns_from_text, to_workflow

    returns = returns_from_text("paragraph (string): The text\nscore (number)\nplain")
    assert [(entry.name, entry.type) for entry in returns] == [("paragraph", "string"), ("score", "number"), ("plain", "string")]
    assert returns_from_text(returns_as_text(returns)) == returns
    workflow = to_workflow(Draft(title="T", steps=[DraftStep(kind="agent", name="Write", prompt="p", returns=returns)]))
    assert workflow["steps"][0]["agent"]["outputSchema"]["required"] == ["paragraph", "score", "plain"]


def _home(tmp_path: Path, **options: Any) -> HomeApp:
    return HomeApp(root=tmp_path, theme_name="dark", **options)


async def _describe(app: HomeApp, pilot: Any, request: str) -> None:
    await pilot.press("ctrl+n")
    await pilot.pause()
    app.screen.query_one("#request").text = request


def test_home_draws_a_workflow_with_the_ai_changes_it_saves_it_and_lists_it(tmp_path: Path) -> None:
    requests: list[tuple[str, bool]] = []

    def fake_generator(request: str, previous: Draft | None) -> Draft:
        requests.append((request, previous is not None))
        if previous is None:
            return SAMPLE_DRAFT.model_copy(deep=True)
        changed = previous.model_copy(deep=True)
        changed.steps.insert(0, DraftStep(kind="script", name="Check Input", script="print('y')"))
        return changed

    async def drive() -> list[str]:
        app = _home(tmp_path, generator=fake_generator)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await _describe(app, pilot, "Summarise deviations")
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("g")
            await pilot.pause()
            app.screen.query_one("#request").text = "Check the input first"
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
            return [path.relative_to(tmp_path).as_posix() for path in app.paths]

    listed = asyncio.run(drive())

    assert requests == [("Summarise deviations", False), ("Check the input first", True)]
    assert listed == ["protocol-deviation-summary/workflow.wd.json"]
    saved = json.loads((tmp_path / listed[0]).read_text(encoding="utf-8"))
    assert [step["name"] for step in saved["steps"]][:4] == ["Check Input", "Load Deviations", "Summarise", "Medical Review"]


def test_home_builds_by_hand_and_refuses_to_save_an_empty_workflow(tmp_path: Path) -> None:
    async def drive() -> tuple[bool, str, Draft, bool, str]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
            nothing_saved = app.path is None
            app.draft.title = "Hand Built"
            await pilot.press("question_mark")
            await pilot.pause()
            offered = type(app.screen).__name__
            await pilot.press("escape")
            await pilot.press("a")
            await pilot.pause()
            ignored_outside_steps = type(app.screen).__name__ == "Screen"
            app.query_one("#flow").focus()
            await pilot.pause()
            footer = str(app.query_one("#footer-text").render())
            await pilot.press("a")
            await pilot.pause()
            app.screen.query_one("#step-name").value = "Write Summary"
            app.screen.query_one("#step-prompt").text = "Write a summary."
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.press("r")
            await pilot.pause()
            app.screen.query_one("#step-name").value = "Check It"
            await pilot.press("ctrl+s")
            await pilot.pause()
            await pilot.press("ctrl+s")
            await pilot.pause()
            return nothing_saved, offered, app.draft, ignored_outside_steps, footer

    nothing_saved, offered, saved, ignored_outside_steps, footer = asyncio.run(drive())

    assert ignored_outside_steps is True
    assert "add agent" in footer and "delete workflow" not in footer

    assert nothing_saved is True
    assert offered == "ShortcutsScreen"
    assert [(step.kind, step.name) for step in saved.steps] == [("agent", "Write Summary"), ("review", "Check It")]
    assert saved.steps[1].send_back_to == "Write Summary"
    assert (tmp_path / "hand-built" / "workflow.wd.json").exists()


def test_home_explains_a_failed_generation(tmp_path: Path) -> None:
    def failing_generator(request: str, previous: Draft | None) -> Draft:
        raise RuntimeError("the model returned no JSON")

    async def drive() -> str:
        app = _home(tmp_path, generator=failing_generator)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await _describe(app, pilot, "Triage events")
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            return str(app.screen.query_one("#failure").render())

    assert "the model returned no JSON" in asyncio.run(drive())


def test_home_swaps_between_workflows_and_runs_one_with_a_send_back(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    first = SAMPLE_DRAFT.model_copy(deep=True)
    first.steps[0].script = STARTER_SCRIPT
    first.inputs = inputs_from_text("study: which study")
    write_workflow(tmp_path / "alpha", to_workflow(first))
    write_workflow(tmp_path / "beta", to_workflow(Draft(title="Beta", steps=[DraftStep(kind="agent", name="Only", prompt="p")])))

    async def settle(app: HomeApp, pilot: Any, mode: str) -> None:
        for _ in range(200):
            await pilot.pause(0.05)
            if app.mode == mode:
                return
        raise AssertionError(f"never reached {mode}; log: {[line.plain for run in app.runs for line in run.log_lines]}")

    async def drive() -> tuple[list[str], str, str, list[str], int]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            titles = [app.draft.title]
            await pilot.press("down")
            await pilot.pause()
            titles.append(app.draft.title)
            await pilot.press("up")
            await pilot.pause()
            await pilot.press("ctrl+r")
            await pilot.pause()
            app.screen.query_one("#field-0").value = "FRC-101"
            await pilot.press("ctrl+s")
            await settle(app, pilot, "review")
            await pilot.press("s")
            await pilot.pause()
            still_reviewing = app.mode
            app.query_one("#comment").value = "Shorter."
            await pilot.press("escape")
            await pilot.press("s")
            await settle(app, pilot, "review")
            waiting = [line.plain for line in app.query_one("#waiting").items]
            await pilot.press("a")
            await settle(app, pilot, "finished")
            log = "\n".join(line.plain for line in app.runs[0].log_lines)
            await pilot.press("x")
            await pilot.pause()
            return titles, still_reviewing, log, waiting, len(app.runs)

    titles, still_reviewing, log, waiting, runs_left = asyncio.run(drive())

    assert any("Protocol Deviation Summary" in line and "Medical Review" in line for line in waiting)
    assert runs_left == 0

    assert titles == ["Protocol Deviation Summary", "Beta"]
    assert still_reviewing == "review"
    assert "study: FRC-101" in log and "attempt 2" in log and "outcome: done" in log


def test_workflow_made_by_the_designer_reads_back_unchanged() -> None:
    from force.draft import from_workflow

    workflow = to_workflow(SAMPLE_DRAFT)
    assert to_workflow(from_workflow(workflow)) == workflow
    workflow["steps"][0]["script"] = {"command": "python x.py"}
    assert from_workflow(workflow) is None


def test_a_run_waiting_for_review_survives_quitting_and_finishes_later(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.audit import read_events, verify_chain

    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    draft = SAMPLE_DRAFT.model_copy(deep=True)
    draft.steps[0].script = STARTER_SCRIPT
    write_workflow(tmp_path / "alpha", to_workflow(draft))

    async def settle(app: HomeApp, pilot: Any, mode: str) -> None:
        for _ in range(200):
            await pilot.pause(0.05)
            if app.mode == mode:
                return
        raise AssertionError(f"never reached {mode}; at {app.mode}; {[line.plain for run in app.runs for line in run.log_lines]}")

    async def start_then_quit() -> None:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+r")
            await settle(app, pilot, "review")
            await pilot.press("ctrl+q")
            await pilot.pause()

    async def reopen_and_decide() -> tuple[list[str], str]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            found = [f"{run.title}: {run.step.name}" for run in app.runs]
            app.query_one("#waiting").focus()
            await pilot.pause()
            await pilot.press("s")
            await pilot.pause()
            app.query_one("#comment").value = "Shorter."
            await pilot.press("escape")
            await pilot.press("s")
            await settle(app, pilot, "review")
            await pilot.press("a")
            await settle(app, pilot, "finished")
            return found, "\n".join(line.plain for line in app.runs[0].log_lines)

    asyncio.run(start_then_quit())
    run_dir = next((tmp_path / ".force" / "runs").iterdir())
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "waiting"

    found, log = asyncio.run(reopen_and_decide())

    assert found == ["Protocol Deviation Summary: Medical Review"]
    assert "attempt 2" in log and "outcome: done" in log
    assert not (run_dir / "state.json").exists()
    events = read_events(run_dir / "audit.jsonl")
    assert verify_chain(events) is None or verify_chain(events) is True
    assert "run.resumed" in [event["type"] for event in events]
    assert (run_dir / "report.html").exists()


def test_deleting_a_workflow_asks_first(tmp_path: Path) -> None:
    write_workflow(tmp_path / "alpha", to_workflow(SAMPLE_DRAFT))

    async def drive() -> tuple[bool, bool]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("x")
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            kept = (tmp_path / "alpha" / "workflow.wd.json").exists()
            await pilot.press("x")
            await pilot.pause()
            await pilot.press("y")
            await pilot.pause()
            return kept, (tmp_path / "alpha").exists()

    kept, still_there = asyncio.run(drive())

    assert kept is True
    assert still_there is False


def test_escape_quits_and_offers_to_save_unsaved_work(tmp_path: Path) -> None:
    async def drive(choice: str) -> bool:
        app = _home(tmp_path / choice)
        (tmp_path / choice).mkdir()
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            app.new_draft.title = "Kept"
            app.new_draft.steps.append(DraftStep(kind="agent", name="Only", prompt="p"))
            await pilot.press("escape")
            await pilot.pause()
            asked = type(app.screen).__name__ == "ChoiceScreen"
            await pilot.press(choice)
            await pilot.pause()
        return asked

    assert asyncio.run(drive("s")) is True
    assert (tmp_path / "s" / "kept" / "workflow.wd.json").exists()
    assert asyncio.run(drive("q")) is True
    assert not (tmp_path / "q" / "kept").exists()


def test_escape_asks_before_quitting_even_when_everything_is_saved(tmp_path: Path) -> None:
    async def drive() -> tuple[str, bool, bool]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("escape")
            await pilot.pause()
            asked = str(app.screen.query_one(".quiet").render())
            await pilot.press("escape")
            await pilot.pause()
            stayed = app.is_running and type(app.screen).__name__ != "ChoiceScreen"
            await pilot.press("escape", "q")
            await pilot.pause()
            return asked, stayed, app.is_running

    assert asyncio.run(drive()) == ("Everything is saved.", True, False)


def test_home_arrows_move_between_panes_and_enter_sends_a_comment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    draft = SAMPLE_DRAFT.model_copy(deep=True)
    draft.steps[0].script = STARTER_SCRIPT
    write_workflow(tmp_path / "alpha", to_workflow(draft))

    async def settle(app: HomeApp, pilot: Any, mode: str) -> None:
        for _ in range(200):
            await pilot.pause(0.05)
            if app.mode == mode:
                return
        raise AssertionError(f"never reached {mode}")

    async def drive() -> tuple[list[str], str, str]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            visited = [app.focused.id]
            for key in ("right", "right", "left", "tab", "shift+tab"):
                await pilot.press(key)
                await pilot.pause()
                visited.append(app.focused.id)
            await pilot.press("ctrl+r")
            await settle(app, pilot, "review")
            await pilot.press("right")
            await pilot.pause()
            visited.append(app.focused.id)
            await pilot.press("s")
            await pilot.pause()
            asked_in = app.focused.id
            await pilot.press(*"Shorter.")
            await pilot.press("enter")
            await settle(app, pilot, "review")
            return visited, asked_in, "\n".join(line.plain for line in app.runs[0].log_lines)

    visited, asked_in, log = asyncio.run(drive())
    assert visited == ["workflows", "flow", "flow", "workflows", "flow", "workflows", "waiting"]
    assert asked_in == "comment"
    assert "attempt 2" in log


def test_files_and_folders_named_in_text_are_shown_and_hidden_ones_are_not(tmp_path: Path) -> None:
    from force.ai import build_messages
    from force.files import show_named

    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "events.csv").write_text("subject,grade\n001,3\n", encoding="utf-8")
    (tmp_path / "data" / ".secret").write_text("token", encoding="utf-8")
    (tmp_path / ".env").write_text("KEY=1", encoding="utf-8")
    (tmp_path / "notes.md").write_text("Protocol notes", encoding="utf-8")

    text, shown = show_named(["Summarise @data and read notes.md. Ignore .env and . too.", "data/events.csv"], [tmp_path])

    assert "subject,grade" in text and "Protocol notes" in text
    assert "token" not in text and "KEY=1" not in text
    assert sorted(Path(entry["path"]).name for entry in shown) == ["events.csv", "notes.md"]
    assert all(entry["complete"] is True and len(entry["sha256"]) == 64 for entry in shown)
    assert show_named(["Nothing named here, e.g. a plain sentence."], [tmp_path]) == ("", [])
    assert "subject,grade" in build_messages("Triage the events in data/", None, tmp_path)[1]["content"]


def test_home_duplicates_a_workflow_and_a_step_and_edit_moves_into_the_steps(tmp_path: Path) -> None:
    write_workflow(tmp_path / "alpha", to_workflow(SAMPLE_DRAFT.model_copy(deep=True)))

    async def drive() -> tuple[list[str], str, list[str]]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("c")
            await pilot.pause()
            titles = [workflow_title(path) for path in app.paths]
            await pilot.press("e")
            await pilot.pause()
            focused = app.focused.id
            await pilot.press("c")
            await pilot.pause()
            return titles, focused, [step.name for step in app.draft.steps]

    titles, focused, names = asyncio.run(drive())
    original = SAMPLE_DRAFT.steps[0].name
    assert sorted(titles) == sorted([SAMPLE_DRAFT.title, f"{SAMPLE_DRAFT.title} copy"])
    assert focused == "flow"
    assert names[:2] == [original, f"{original} copy"]
    saved = json.loads(next(tmp_path.glob("*-copy/*.wd.json")).read_text(encoding="utf-8"))
    assert [step["name"] for step in saved["steps"]][:2] == [original, f"{original} copy"]


def _writes(result: str) -> str:
    return (
        "import json, os\nfrom pathlib import Path\n"
        'given = json.loads(Path(os.environ["FORCE_INPUT"]).read_text())["input"]\n'
        f'Path(os.environ["FORCE_OUTPUT_DIR"], "result.json").write_text(json.dumps({result}))\n'
    )


def test_a_branching_draft_reads_back_and_each_run_takes_its_own_branch(tmp_path: Path) -> None:
    from force.definition import load_definition
    from force.draft import from_workflow, routes_as_text, routes_from_text
    from force.engine import run_workflow

    routes = routes_from_text('output.grade >= 3 -> Escalate\notherwise -> Log Only')
    draft = Draft(title="Grade Router", inputs=inputs_from_text("grade: highest grade"), steps=[
        DraftStep(kind="script", name="Read Grade", script=_writes('{"grade": int(given["grade"])}'), routes=routes),
        DraftStep(kind="script", name="Escalate", script=_writes('{"did": "escalate"}'), routes=routes_from_text("-> Wrap Up")),
        DraftStep(kind="script", name="Log Only", script=_writes('{"did": "log"}')),
        DraftStep(kind="script", name="Wrap Up", script=_writes('{"did": "wrap"}')),
    ])
    assert draft_problems(draft) == []
    assert routes_as_text(draft.steps[0].routes) == "output.grade >= 3 -> Escalate\n-> Log Only"
    assert from_workflow(to_workflow(draft)) == draft

    broken = draft.model_copy(deep=True)
    broken.steps[0].routes = routes_from_text("output.grade >>> 3 -> Nowhere")
    assert len(draft_problems(broken)) == 2

    write_workflow(tmp_path / "router", to_workflow(draft))
    path = next((tmp_path / "router").glob("*.wd.json"))
    definition, definition_hash = load_definition(path)

    def steps_run(grade: str) -> list[str]:
        ran: list[str] = []
        run_workflow(definition, definition_hash, path, tmp_path / "runs", {"grade": grade}, True, "tester", "",
                     lambda kind, step, payload: ran.append(step.id) if kind == "completed" else None)
        return ran

    assert steps_run("4") == ["read-grade", "escalate", "wrap-up"]
    assert steps_run("1") == ["read-grade", "log-only", "wrap-up"]


def test_branches_are_laid_out_as_columns_and_arrow_keys_move_across_them(tmp_path: Path) -> None:
    from force.draft import flow_rows, routes_from_text

    draft = Draft(title="Router", steps=[
        DraftStep(kind="script", name="Decide", script="x", routes=routes_from_text("output.grade >= 3 -> Narrate\notherwise -> Log")),
        DraftStep(kind="agent", name="Narrate", prompt="p"),
        DraftStep(kind="review", name="Check", routes=routes_from_text("-> Finish")),
        DraftStep(kind="script", name="Log", script="x"),
        DraftStep(kind="script", name="Finish", script="x"),
    ])
    rows, shown = flow_rows(draft)
    assert rows == [[("", [0])], [("when output.grade >= 3", [1, 2]), ("otherwise", [3])], [("", [4])]]
    assert shown == {0, 2, 3}

    backwards = draft.model_copy(deep=True)
    backwards.steps[3].routes = routes_from_text("-> Decide")
    assert all(len(row) == 1 for row in flow_rows(backwards)[0])

    write_workflow(tmp_path / "router", to_workflow(draft))

    async def drive() -> list[int | None]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("e")
            visited = []
            for key in ("down", "down", "right", "left", "down", "down", "up", "right", "right"):
                await pilot.press(key)
                await pilot.pause()
                visited.append(app.query_one("#flow").index if app.focused.id == "flow" else None)
            return visited

    assert asyncio.run(drive()) == [1, 2, 3, 1, 2, 4, 2, 3, 3]


def test_a_fork_has_two_branches_at_most_and_the_ai_summary_is_shown_until_you_edit(tmp_path: Path) -> None:
    from force.draft import from_workflow, routes_from_text

    three_way = Draft(title="Three", steps=[
        DraftStep(kind="script", name="Decide", script="x", routes=routes_from_text("output.a == 1 -> One\noutput.a == 2 -> Two")),
        DraftStep(kind="script", name="One", script="x"),
        DraftStep(kind="script", name="Two", script="x"),
    ])
    assert any("two ways at most" in problem for problem in draft_problems(three_way))
    assert from_workflow(to_workflow(three_way)) is None

    drawn = SAMPLE_DRAFT.model_copy(deep=True, update={"summary": "It summarises, then a medic reviews."})

    async def drive() -> tuple[str, bool, bool]:
        app = _home(tmp_path, generator=lambda request, previous: drawn)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await _describe(app, pilot, "Triage events")
            await pilot.press("ctrl+s")
            await app.workers.wait_for_complete()
            await pilot.pause()
            shown = str(app.query_one("#summary").render())
            visible = app.query_one("#summary").display
            await pilot.press("tab", "d")
            await pilot.pause()
            return shown, visible, app.query_one("#summary").display

    shown, visible, visible_after_edit = asyncio.run(drive())
    assert "It summarises, then a medic reviews." in shown
    assert visible is True and visible_after_edit is False


def test_docs_page_has_a_section_for_every_heading_in_the_guide(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.docs import GUIDE, build_docs, write_docs

    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path))
    page = build_docs()
    headings = [line[3:].strip() for line in GUIDE.read_text(encoding="utf-8").splitlines() if line.startswith("## ")]
    assert len(headings) > 5
    assert all(f">{heading}</a>" in page for heading in headings)
    assert "<table>" in page and "force docs" in page
    assert write_docs() == tmp_path / "docs.html"


def test_docs_page_escapes_angle_brackets_so_no_section_is_swallowed() -> None:
    from force.docs import build_docs

    page = build_docs()
    assert page.count("<title>") == 1
    assert page.count("<section ") == page.count("</section>")
    assert "&lt;title&gt; copy" in page


def test_every_bundled_example_is_editable_and_runs_to_the_end_without_a_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.definition import load_definition
    from force.docs import build_docs
    from force.draft import from_workflow
    from force.engine import run_workflow
    from force.examples import EXAMPLES, find_example, write_example

    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    page = build_docs()
    assert len(EXAMPLES) == 3 and "Not built yet" not in page
    for example in EXAMPLES:
        assert draft_problems(example.draft) == []
        assert from_workflow(to_workflow(example.draft)) == example.draft
        assert find_example(example.slug) is example and f"force example {example.slug}" in page
        path = write_example(example, tmp_path / example.slug)
        definition, definition_hash = load_definition(path)
        assert find_problems(definition) == []
        finished: list[str] = []
        run_dir = run_workflow(
            definition, definition_hash, path, tmp_path / "runs", example.try_with, True, "tester", "",
            lambda kind, step, payload: finished.append(step.id) if kind == "completed" else None,
            lambda step, payload: ("approve", ""),
        )
        assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "done", example.slug
        assert len(finished) >= 2


def _scripted_model(turns: list[list[tuple[str, dict[str, Any]]]], seen: list[dict[str, Any]]) -> Any:
    """A stand-in model that makes the given tool calls turn by turn, then stops."""
    remaining = list(turns)

    def complete(model: str, messages: list[dict[str, Any]], tools: Any = None) -> dict[str, Any]:
        seen.append({"model": model, "messages": messages})
        asked = remaining.pop(0) if remaining else []
        calls = [{"id": f"call-{number}", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}
                 for number, (name, arguments) in enumerate(asked)]
        return {"content": "" if calls else "Validated two datasets.", "tool_calls": calls}

    return complete


@pytest.mark.skipif(sys.platform == "win32", reason="agent commands are run with bash")
def test_the_mediforce_cdisc_workflow_shape_runs_unchanged_with_a_skill_and_tools(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force import llm

    from force.audit import read_events
    from force.definition import load_definition
    from force.engine import run_workflow

    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.setenv("CDISC_LIBRARY_API_KEY", "library-secret")
    monkeypatch.delenv("FORCE_MODEL", raising=False)
    app_dir = tmp_path / "app"
    (app_dir / "src").mkdir(parents=True)
    (app_dir / "skills" / "cdisc-core").mkdir(parents=True)
    (app_dir / "skills" / "cdisc-core" / "SKILL.md").write_text("---\nname: cdisc-core\ndescription: Validate datasets with CORE.\n---\nRun CORE and report only what it found.\n", encoding="utf-8")
    (tmp_path / "delivery").mkdir()
    (tmp_path / "delivery" / "dm.xpt").write_bytes(b"dm")
    (tmp_path / "delivery" / "ae.xpt").write_bytes(b"ae")
    (tmp_path / "delivery" / "notes.txt").write_text("not a dataset", encoding="utf-8")
    workflow = {
        "name": "cdisc-core-validation", "title": "CDISC CORE Validation",
        "env": {"OPENROUTER_API_KEY": "{{OPENROUTER_API_KEY}}", "CDISC_LIBRARY_API_KEY": "{{CDISC_LIBRARY_API_KEY}}"},
        "steps": [
            {"id": "upload-datasets", "name": "Upload Datasets", "type": "creation", "executor": "human",
             "ui": {"component": "file-upload", "config": {"minFiles": 1, "acceptedTypes": [".xpt", ".xml"]}}},
            {"id": "validate", "name": "Validate with CDISC CORE", "type": "creation", "executor": "agent", "plugin": "claude-code-agent",
             "agentId": "87eaec66", "agent": {"prompt": "Validate the uploaded datasets with the cdisc-core skill.", "image": "appsilon/container:1"}},
            {"id": "review-report", "name": "Review Conformance Report", "type": "review", "executor": "human",
             "verdicts": {"revise": {"target": "upload-datasets", "requiresComment": True}, "approve": {"target": "done"}}},
            {"id": "done", "name": "Done", "type": "terminal", "executor": "human"},
        ],
        "transitions": [{"from": "upload-datasets", "to": "validate"}, {"from": "validate", "to": "review-report"},
                        {"from": "review-report", "to": "done"}, {"from": "review-report", "to": "upload-datasets"}],
    }
    path = app_dir / "src" / "cdisc-core-validation.wd.json"
    path.write_text(json.dumps(workflow), encoding="utf-8")
    definition, definition_hash = load_definition(path)
    assert find_problems(definition) == []
    assert [entry.name for entry in definition.triggerInput] == ["upload_datasets"]

    seen: list[dict[str, Any]] = []
    turns = [
        [("run_command", {"command": "ls /data/0 2>/dev/null; echo key=$CDISC_LIBRARY_API_KEY model=$OPENROUTER_API_KEY; pwd"})],
        [("write_file", {"path": "/output/result.json", "content": json.dumps({"standard": "sdtmig", "issueCount": 3})}),
         ("write_file", {"path": "/output/core-report.json", "content": "{}"})],
    ]
    monkeypatch.setattr(llm, "complete", _scripted_model(turns, seen))
    log: list[str] = []
    run_dir = run_workflow(
        definition, definition_hash, path, tmp_path / "runs", {"upload_datasets": str(tmp_path / "delivery")}, False, "tester",
        "openrouter/test-model", lambda kind, step, payload: log.append(str(payload.get("text", kind))), lambda step, payload: ("approve", ""),
    )

    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "done"
    uploaded = json.loads((run_dir / "steps" / "upload-datasets-1" / "result.json").read_text(encoding="utf-8"))
    assert [entry["name"] for entry in uploaded["files"]] == ["ae.xpt", "dm.xpt"] and uploaded["skipped"] == ["notes.txt"]
    assert json.loads((run_dir / "steps" / "validate-1" / "result.json").read_text(encoding="utf-8")) == {"standard": "sdtmig", "issueCount": 3}
    system = seen[0]["messages"][0]["content"]
    assert "# Skill: cdisc-core" in system and "Run CORE and report only what it found." in system
    assert str(run_dir / "steps" / "upload-datasets-1" / "files") in system
    told = next(message["content"] for message in seen[0]["messages"] if message.get("role") == "tool")
    assert "key={{CDISC_LIBRARY_API_KEY}} model=\n" in told and "library-secret" not in told
    completed = [event for event in read_events(run_dir / "audit.jsonl") if event["type"] == "step.completed" and event["step"] == "validate"][0]
    assert [action["tool"] for action in completed["data"]["actions"]] == ["run_command", "write_file", "write_file"]
    assert completed["data"]["skills"][0]["name"] == "cdisc-core" and completed["data"]["filesProduced"] == ["core-report.json"]
    assert any("with skill cdisc-core" in line for line in log)


def test_docs_page_carries_its_screenshots_inside_it() -> None:
    from force.docs import GUIDE, build_docs

    page = build_docs()
    named = set(re.findall(r"\]\(screenshots/([A-Za-z0-9._-]+)\)", GUIDE.read_text(encoding="utf-8")))
    assert len(named) >= 4 and all((GUIDE.parent / "screenshots" / name).exists() for name in named)
    assert 'src="screenshots/' not in page
    assert page.count('src="data:image/') == len(named) + 1  # the banner above the guide


@pytest.mark.skipif(sys.platform == "win32", reason="agent commands are run with bash")
def test_a_skill_with_a_force_toml_gets_its_own_environment_and_the_agent_uses_it(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import subprocess

    from force import llm

    from force.agentic import find_skills
    from force.audit import read_events
    from force.definition import load_definition
    from force.engine import run_workflow
    from force.environments import install

    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FORCE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-key")
    monkeypatch.delenv("FORCE_MODEL", raising=False)
    monkeypatch.delenv("FORCE_PATHS", raising=False)

    tool = tmp_path / "tool"
    tool.mkdir()
    (tool / "check.py").write_text("import sys\nprint('checked by', sys.prefix)\n", encoding="utf-8")
    (tool / "requirements.txt").write_text("", encoding="utf-8")
    for command in (["init", "-q", "-b", "main"], ["add", "-A"], ["-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-q", "-m", "tool"]):
        subprocess.run(["git", *command], cwd=tool, check=True)

    skill_dir = tmp_path / "flow" / "skills" / "checker"
    skill_dir.mkdir(parents=True)
    (skill_dir / "SKILL.md").write_text("---\nname: checker\ndescription: Runs the checker.\n---\nRun python /opt/checker/check.py\n", encoding="utf-8")
    version = f"{sys.version_info.major}.{sys.version_info.minor}"
    (skill_dir / "force.toml").write_text(
        f'python = "{version}"\nrequirements = "requirements.txt"\nstands_in_for = "/opt/checker"\n\n[source]\ngit = "{tool.as_posix()}"\nref = "main"\n',
        encoding="utf-8",
    )
    workflow = {
        "name": "checked", "title": "Checked",
        "steps": [
            {"id": "check", "name": "Check", "type": "creation", "executor": "agent", "agent": {"prompt": "Run the checker.", "skills": ["checker"]}},
            {"id": "done", "name": "Done", "type": "terminal", "executor": "human"},
        ],
        "transitions": [{"from": "check", "to": "done"}],
    }
    path = tmp_path / "flow" / "workflow.wd.json"
    path.write_text(json.dumps(workflow), encoding="utf-8")
    definition, definition_hash = load_definition(path)

    def run(turns: list[Any], seen: list[dict[str, Any]], log: list[str]) -> Path:
        monkeypatch.setattr(llm, "complete", _scripted_model(turns, seen))
        return run_workflow(definition, definition_hash, path, tmp_path / "runs", {}, False, "tester", "openrouter/test-model",
                            lambda kind, step, payload: log.append(str(payload.get("text") or payload.get("error") or kind)))

    not_installed: list[str] = []
    run([], [], not_installed)
    assert any("force skills install checker" in line for line in not_installed)

    environment = find_skills(path.parent)["checker"].environment
    assert environment is not None and environment.ready is False and len(environment.plan()) == 3
    said: list[str] = []
    installed_at = install(environment, said.append)
    assert environment.ready is True and (installed_at / "check.py").exists() and not (installed_at / ".git").exists()
    assert install(environment, said.append) == installed_at and len(said) == 3

    seen: list[dict[str, Any]] = []
    turns = [
        [("run_command", {"command": f"python {installed_at}/check.py > out.txt; cat out.txt"})],
        [("write_file", {"path": "/output/result.json", "content": json.dumps({"ok": True})})],
    ]
    run_dir = run(turns, seen, [])
    system = seen[0]["messages"][0]["content"]
    assert f"Where instructions say /opt/checker, use {installed_at}" in system
    told = next(message["content"] for message in seen[0]["messages"] if message.get("role") == "tool")
    assert f"checked by {installed_at / '.venv'}" in told
    completed = [event for event in read_events(run_dir / "audit.jsonl") if event["type"] == "step.completed"][0]
    assert completed["data"]["skills"][0]["environment"]["sha256"] == environment.sha256


def test_skills_from_other_tools_are_found_but_only_used_when_a_step_names_them(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.agentic import find_skills, skills_for
    from force.ai import system_prompt
    from force.definition import Step

    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("USERPROFILE", str(home))
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.chdir(tmp_path)
    for folder, name in ((home / ".claude" / "skills", "from-claude"), (home / ".agents" / "skills", "shared-one"), (tmp_path / "flow" / "skills", "beside")):
        (folder / name).mkdir(parents=True)
        (folder / name / "SKILL.md").write_text(f"---\nname: {name}\ndescription: Does {name} things.\n---\nBody of {name}.\n", encoding="utf-8")
    (home / ".claude" / "skills" / "broken").mkdir()
    (home / ".claude" / "skills" / "broken" / "SKILL.md").write_text("no front matter here", encoding="utf-8")

    found = find_skills(tmp_path / "flow")
    assert {name: skill.origin for name, skill in found.items()} == {
        "beside": "this workflow", "from-claude": "Claude Code", "broken": "Claude Code", "shared-one": "shared with other tools",
    }
    registered = Step.model_validate({"id": "a", "name": "A", "executor": "agent", "agentId": "x", "agent": {"prompt": "p"}})
    named = Step.model_validate({"id": "b", "name": "B", "executor": "agent", "agent": {"prompt": "p", "skills": ["from-claude"]}})
    assert [skill.name for skill in skills_for(registered, tmp_path / "flow")] == ["beside"]
    assert [skill.name for skill in skills_for(named, tmp_path / "flow")] == ["from-claude"]
    prompt = system_prompt(tmp_path / "flow")
    assert "- from-claude: Does from-claude things." in prompt and "- lab-value-check: Lab Value Check." in prompt


def test_the_create_screen_loads_an_example_from_its_list_and_when_the_ai_names_one(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.examples import find_example
    from force.skills_ui import SkillsScreen

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    lab = find_example("lab-value-check")
    assert lab is not None
    asked = lab.draft.model_copy(deep=True, update={"example": lab.slug})

    async def drive() -> tuple[list[str], bool, bool, str]:
        app = _home(tmp_path, generator=lambda request, previous: asked)
        async with app.run_test(size=(130, 50)) as pilot:
            await pilot.pause()
            await pilot.press("ctrl+n")
            await pilot.pause()
            await pilot.press("tab", "enter")
            await pilot.pause()
            first = [path.parent.name for path in app.paths]
            await pilot.press("ctrl+n")
            await pilot.pause()
            await pilot.press(*"load the lab example")
            await pilot.press("ctrl+s")
            await pilot.pause()
            await app.workers.wait_for_complete()
            await pilot.pause()
            await pilot.pause()
            names = [path.parent.name for path in app.paths]
            has_data = (tmp_path / "lab-value-check" / "labs.csv").exists()
            await pilot.press("k")
            await pilot.pause()
            return first + names, has_data, isinstance(app.screen, SkillsScreen), app.draft.title if app.draft else ""

    names, has_data, skills_open, title = asyncio.run(drive())
    assert names == ["adverse-event-triage", "adverse-event-triage", "lab-value-check"]
    assert has_data is True and skills_open is True and title == "Lab Value Check"


def test_importing_an_upload_agent_review_workflow_gives_an_editable_one_with_its_skill(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from force.cli import app as cli
    from force.draft import from_workflow

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("FORCE_CACHE_DIR", str(tmp_path / "cache"))
    monkeypatch.chdir(tmp_path)
    source = tmp_path / "app" / "src"
    source.mkdir(parents=True)
    skill = tmp_path / "app" / "skills" / "cdisc-core"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: cdisc-core\ndescription: Validate datasets.\n---\nRun CORE.\n", encoding="utf-8")
    workflow = {
        "name": "cdisc-core-validation", "title": "CDISC CORE Validation", "roles": ["reviewer"],
        "env": {"OPENROUTER_API_KEY": "{{OPENROUTER_API_KEY}}", "CDISC_LIBRARY_API_KEY": "{{CDISC_LIBRARY_API_KEY}}"},
        "steps": [
            {"id": "upload-datasets", "name": "Upload Datasets", "type": "creation", "executor": "human", "description": "Upload one file per dataset.",
             "ui": {"component": "file-upload", "config": {"minFiles": 1, "maxFiles": 200, "acceptedTypes": [".xpt", "application/xml"]}}},
            {"id": "validate", "name": "Validate with CDISC CORE", "type": "creation", "executor": "agent", "agentId": "87eaec66",
             "agent": {"prompt": "Validate the uploaded datasets.", "image": "appsilon/container:1", "timeoutMinutes": 30}},
            {"id": "review-report", "name": "Review Conformance Report", "type": "review", "executor": "human",
             "verdicts": {"revise": {"target": "upload-datasets", "requiresComment": True}, "approve": {"target": "done"}}},
            {"id": "done", "name": "Done", "type": "terminal", "executor": "human"},
        ],
        "transitions": [{"from": "upload-datasets", "to": "validate"}, {"from": "validate", "to": "review-report"},
                        {"from": "review-report", "to": "upload-datasets"}, {"from": "review-report", "to": "done"}],
    }
    (source / "cdisc.wd.json").write_text(json.dumps(workflow), encoding="utf-8")

    outcome = CliRunner().invoke(cli, ["--dir", str(tmp_path), "import", str(source / "cdisc.wd.json")])
    assert outcome.exit_code == 0, outcome.output
    folder = tmp_path / "cdisc-core-validation"
    assert (folder / "skills" / "cdisc-core" / "SKILL.md").exists() and (folder / "import-report.md").exists()
    written = json.loads((folder / "workflow.wd.json").read_text(encoding="utf-8"))
    assert find_problems(WorkflowDefinition.model_validate(written)) == []
    assert written["env"] == {"CDISC_LIBRARY_API_KEY": "{{CDISC_LIBRARY_API_KEY}}"}
    draft = from_workflow(written)
    assert draft is not None
    assert [(step.kind, step.name) for step in draft.steps] == [
        ("files", "Upload Datasets"), ("agent", "Validate with CDISC CORE"), ("review", "Review Conformance Report"),
    ]
    assert draft.steps[0].accepted == [".xpt"] and draft.steps[1].skills == ["cdisc-core"] and draft.steps[2].send_back_to == "Upload Datasets"
    assert draft.steps[1].timeout_minutes == 30 and written["steps"][1]["agent"]["timeoutMinutes"] == 30
    assert "the most files allowed" in outcome.output.replace("\n", " ")
    assert "runs with less" in outcome.output and "opens in the designer" in outcome.output

    with_form = {**workflow, "steps": [{"id": "intake", "name": "Intake", "executor": "human", "params": [{"name": "study"}]}, *workflow["steps"][1:]],
                 "transitions": [{"from": "intake", "to": "validate"}, *workflow["transitions"][1:]]}
    assert import_workflow(with_form, ["cdisc-core"]).editable is False


def test_a_run_still_working_when_force_is_quit_carries_on_and_waits_for_review(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    slow = 'import json, os, time\nfrom pathlib import Path\ntime.sleep(2)\n(Path(os.environ["FORCE_OUTPUT_DIR"]) / "result.json").write_text(json.dumps({"ok": True}))\n'
    draft = Draft(title="Slow", steps=[
        DraftStep(kind="script", name="Slow Step", script=slow), DraftStep(kind="agent", name="Write", prompt="p"), DraftStep(kind="review", name="Check"),
    ])
    write_workflow(tmp_path / "slow", to_workflow(draft))

    async def start_and_quit() -> str:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            await pilot.press("down", "ctrl+r")
            await pilot.pause(0.3)
            await pilot.press("escape")
            await pilot.pause()
            warning = str(app.screen.query_one(".quiet").render())
            await pilot.press("q")
            await pilot.pause()
            return warning

    async def reopen() -> tuple[list[str], list[str]]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            on_opening = [f"{run.title}: {run.state}" for run in app.runs]
            for _ in range(200):
                await pilot.pause(0.05)
                if app.runs[0].state == "review":
                    break
            return on_opening, [f"{run.title}: {run.step.name}" for run in app.runs]

    warning = asyncio.run(start_and_quit())
    assert "in the background" in warning
    run_dir = next((tmp_path / ".force" / "runs").iterdir())
    assert not (run_dir / "state.json").exists(), "quitting should not wait for the run"
    assert asyncio.run(reopen()) == (["Slow: running"], ["Slow: Check"])
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "waiting"


def test_first_run_saves_defaults_when_the_preferences_screen_is_cancelled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force import cli, config

    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path))
    monkeypatch.setattr(preferences, "PreferencesApp", lambda settings: type("Cancelled", (), {"run": lambda self: None})())
    assert config.needs_setup(config.load_config()) is True
    cli._first_run(config.load_config())
    saved = config.load_config()
    assert config.needs_setup(saved) is False and saved["settings"]["reviewer_name"] != ""


def test_two_uploaded_files_with_one_name_stop_the_run(tmp_path: Path) -> None:
    from force.definition import Step
    from force.executors import StepContext, StepFailure, run_upload

    for folder in ("a", "b"):
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "dm.xpt").write_bytes(folder.encode())
    step = Step.model_validate({"id": "upload", "name": "Upload", "executor": "human", "ui": {"component": "file-upload"}})
    (tmp_path / "step").mkdir()
    context = StepContext(workflow_dir=tmp_path, step_dir=tmp_path / "step", attempt=1, inputs={"input": {"upload": f"{tmp_path / 'a' / 'dm.xpt'} {tmp_path / 'b' / 'dm.xpt'}"}},
                          reviewed_step_id=None, simulate=False, reviewer="t", model_override="")
    with pytest.raises(StepFailure, match="more than one file is called dm.xpt"):
        run_upload(step, context)


def test_a_file_named_from_the_launch_folder_reaches_a_script_in_the_workflow_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force.definition import load_definition
    from force.engine import run_workflow

    monkeypatch.chdir(tmp_path)
    (tmp_path / "numbers.csv").write_text("n\n1\n2\n", encoding="utf-8")
    draft = Draft(title="Count", inputs=inputs_from_text("listing: a file"), steps=[
        DraftStep(kind="script", name="Count Rows", script=_writes('{"rows": len(open(given["listing"]).read().splitlines()) - 1}')),
    ])
    path = write_workflow(tmp_path / "count", to_workflow(draft))
    (tmp_path / "count" / "inside.csv").write_text("n\n1\n", encoding="utf-8")
    definition, definition_hash = load_definition(path)

    def rows(listing: str) -> int:
        run_dir = run_workflow(definition, definition_hash, path, tmp_path / "runs", {"listing": listing}, True, "tester", "", lambda kind, step, payload: None)
        return json.loads((run_dir / "steps" / "count-rows-1" / "result.json").read_text(encoding="utf-8"))["rows"]

    assert rows("numbers.csv") == 2
    assert rows("inside.csv") == 1


def test_workflows_in_remembered_folders_are_listed_with_their_folder_and_keep_their_runs_there(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from force import config
    from force.cli import app as cli

    for variable in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        monkeypatch.delenv(variable, raising=False)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    main, study = (tmp_path / "Force").resolve(), (tmp_path / "study").resolve()
    write_workflow(main / "one", to_workflow(Draft(title="One", steps=[DraftStep(kind="script", name="A", script=_writes('{"ok": True}'))])))
    write_workflow(study / "two", to_workflow(Draft(title="Two", steps=[DraftStep(kind="script", name="B", script=_writes('{"ok": True}'))])))

    assert CliRunner().invoke(cli, ["--dir", str(study), "validate", str(study / "two" / "workflow.wd.json")]).exit_code == 0
    folders = config.get_folders(config.load_config())
    assert folders == {"Force": main, "study": study}
    listed = " ".join(CliRunner().invoke(cli, ["folders"]).output.split())
    assert "your Force folder" in listed and "study" in listed and "1 workflows" in listed

    async def drive() -> list[str]:
        app = HomeApp(root=main, folders=folders, theme_name="dark")
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            lines = [line.plain for line in app.query_one("#workflows").items]
            await pilot.press("down", "down", "ctrl+r")
            for _ in range(100):
                await pilot.pause(0.05)
                if app.mode == "finished":
                    break
            return lines

    lines = asyncio.run(drive())
    assert lines[1] == f"One\n~{os.sep}Force" and lines[2] == f"Two\n~{os.sep}study"
    assert len(list((study / ".force" / "runs").iterdir())) == 1 and not (main / ".force").exists()

    assert CliRunner().invoke(cli, ["folders", "forget", "study"]).exit_code == 0
    assert config.get_folders(config.load_config()) == {"Force": main}
    assert CliRunner().invoke(cli, ["folders", "forget", "study"]).exit_code == 1


def test_a_background_run_that_died_is_shown_as_failed_and_a_long_dead_one_is_not_shown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from force import worker

    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    runs = tmp_path / ".force" / "runs"
    for name in ("just-died", "long-dead"):
        (runs / name).mkdir(parents=True)
        (runs / name / "manifest.json").write_text(json.dumps({"workflow": {"title": name, "name": name}, "workflowFile": str(tmp_path / "w.wd.json"), "input": {}}), encoding="utf-8")
        (runs / name / worker.ALIVE).touch()
    old = time.time() - 3600
    os.utime(runs / "long-dead" / worker.ALIVE, (old, old))

    async def drive() -> tuple[list[str], list[str]]:
        app = _home(tmp_path)
        async with app.run_test(size=(130, 44)) as pilot:
            await pilot.pause()
            on_opening = [f"{run.title}: {run.state}" for run in app.runs]
            monkeypatch.setattr(worker, "GONE_AFTER_SECONDS", 0)
            for _ in range(40):
                await pilot.pause(0.05)
                if app.runs[0].state == "finished":
                    break
            return on_opening, [line.plain for line in app.runs[0].log_lines]

    on_opening, log = asyncio.run(drive())
    assert on_opening == ["just-died: running"]
    assert any("stopped without saying why" in line for line in log)


def test_a_mediforce_script_using_output_paths_runs_and_its_source_is_not_listed_beside_its_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from typer.testing import CliRunner

    from force.app import find_workflows
    from force.cli import app as cli
    from force.definition import load_definition
    from force.engine import run_workflow

    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "home"))
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path / "config"))
    first = "import json\ndata = json.load(open('/output/input.json'))\njson.dump({'doubled': data['number'] * 2}, open('/output/result.json', 'w'))\n"
    second = "import json\ndata = json.load(open('/output/input.json'))\njson.dump({'seen': data['doubled'], 'given': data['number']}, open('/output/result.json', 'w'))\n"
    source = {
        "name": "doubler", "title": "Doubler", "triggerInput": [{"name": "number", "type": "number", "required": True}],
        "steps": [
            {"id": "double", "name": "Double", "executor": "script", "plugin": "script-container", "script": {"inlineScript": first, "runtime": "python"}},
            {"id": "echo", "name": "Echo", "executor": "script", "plugin": "script-container", "script": {"inlineScript": second, "runtime": "python"}},
            {"id": "done", "name": "Done", "type": "terminal", "executor": "human"},
        ],
        "transitions": [{"from": "double", "to": "echo"}, {"from": "echo", "to": "done"}],
    }
    (tmp_path / "loose.wd.json").write_text(json.dumps(source), encoding="utf-8")
    assert [path.name for path in find_workflows(tmp_path)] == ["loose.wd.json"]

    outcome = CliRunner().invoke(cli, ["--dir", str(tmp_path), "import", str(tmp_path / "loose.wd.json")])
    assert outcome.exit_code == 0, outcome.output
    path = tmp_path / "doubler" / "workflow.wd.json"
    assert find_workflows(tmp_path) == [path]
    assert [entry["name"] for entry in json.loads(path.read_text(encoding="utf-8"))["triggerInput"]] == ["number"]

    reviewed = {**source, "steps": [*source["steps"][:2], {"id": "check", "name": "Check", "type": "decision", "executor": "human", "verdicts": {
        "approve": {"target": "done"}, "again": {"target": "double"}}}, source["steps"][2]],
        "transitions": [{"from": "double", "to": "echo"}, {"from": "echo", "to": "check"}, {"from": "check", "to": "done"}, {"from": "check", "to": "double"}]}
    assert not any("Fan-out" in warning for warning in import_workflow(reviewed).warnings)

    definition, definition_hash = load_definition(path)
    run_dir = run_workflow(definition, definition_hash, path, tmp_path / "runs", {"number": 21}, True, "tester", "", lambda kind, step, payload: None)
    assert json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"] == "done"
    last = next(run_dir.glob("steps/echo*-1/result.json"))
    assert json.loads(last.read_text(encoding="utf-8")) == {"seen": 42, "given": 21}
