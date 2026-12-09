from __future__ import annotations

import asyncio
import json
import shutil
import time
import webbrowser
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, NamedTuple

from rich.text import Text
from textual import events, work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import Input, Markdown, Static, TextArea

from force.config import folder_of, get_settings, load_config, reviewer_name
from force.definition import Step, find_problems, load_definition
from force.designer import EXAMPLE_PREFIX, Flow, GeneratingScreen, InputsForm, PromptScreen, StepForm, TitleForm
from force.draft import (
    STARTER_SCRIPT,
    Draft,
    DraftStep,
    draft_problems,
    from_workflow,
    unlock,
    inputs_as_text,
    inputs_from_text,
    rename_step,
    to_workflow,
)
from force.agentic import AgentStop, find_skills, skills_for, uses_tools
from force.audit import read_events
from force import worker
from force.worker import ALIVE, PROGRESS, is_alive, start_worker
from force.examples import find_example, write_example
from force.skills_ui import SkillsScreen
from force.definition import WorkflowDefinition
from force.engine import new_run_dir, waiting_runs
from force.inputs import InputsScreen, collect
from force.new import write_workflow
from force.preferences import PreferencesScreen, save_preferences
from force.review import _as_markdown, verdict_keys
from force.themes import THEMES
from force.ui import ForceApp, Key, Picker, brand

Generator = Callable[[str, Draft | None], Draft]
WORKFLOW_KEYS = {"e": "edit_workflow", "u": "unlock", "c": "duplicate_workflow", "k": "skills", "g": "ask_ai", "i": "inputs", "t": "title", "x": "delete_workflow"}
STEP_KEYS = {
    "f": "add('files')", "s": "add('script')", "a": "add('agent')", "r": "add('review')",
    "e": "edit", "c": "duplicate", "u": "move(-1)", "m": "move(1)", "d": "delete",
}
EVERY_MODE = {"edit", "readonly", "running", "review", "finished"}
class Shortcut(NamedTuple):
    pane: str
    modes: set[str]
    label: str
    key: str
    action: str
    in_footer: bool


SHORTCUTS = [
    Shortcut("workflows", EVERY_MODE, "new workflow", "ctrl+n", "new", True),
    Shortcut("workflows", {"edit", "readonly"}, "run", "ctrl+r", "run", True),
    Shortcut("workflows", {"edit", "readonly"}, "edit", "e", "edit_workflow", True),
    Shortcut("workflows", {"readonly"}, "unlock for editing", "u", "unlock", True),
    Shortcut("workflows", {"edit", "readonly"}, "duplicate", "c", "duplicate_workflow", True),
    Shortcut("workflows", {"edit"}, "ask ai", "g", "ask_ai", True),
    Shortcut("workflows", {"edit", "readonly"}, "skills", "k", "skills", False),
    Shortcut("workflows", {"edit"}, "inputs", "i", "inputs", False),
    Shortcut("workflows", {"edit"}, "title", "t", "title", False),
    Shortcut("workflows", {"edit"}, "save", "ctrl+s", "save", False),
    Shortcut("workflows", {"edit", "readonly"}, "delete workflow", "x", "delete_workflow", True),
    Shortcut("steps", {"edit"}, "edit step", "e", "edit", True),
    Shortcut("steps", {"edit"}, "add script", "s", "add('script')", True),
    Shortcut("steps", {"edit"}, "add agent", "a", "add('agent')", True),
    Shortcut("steps", {"edit"}, "add review", "r", "add('review')", True),
    Shortcut("steps", {"edit"}, "add files step", "f", "add('files')", False),
    Shortcut("steps", {"edit"}, "duplicate step", "c", "duplicate", False),
    Shortcut("steps", {"edit"}, "move step up", "u", "move(-1)", False),
    Shortcut("steps", {"edit"}, "move step down", "m", "move(1)", False),
    Shortcut("steps", {"edit"}, "delete step", "d", "delete", True),
    Shortcut("run", {"review"}, "comment", "c", "comment", True),
    Shortcut("run", {"finished"}, "open report", "o", "open_report", True),
    Shortcut("run", {"finished"}, "run again", "ctrl+r", "run", True),
    Shortcut("run", {"finished"}, "clear this run", "x", "back", True),
    Shortcut("all", EVERY_MODE, "preferences", "ctrl+p", "preferences", False),
    Shortcut("all", EVERY_MODE, "open the docs", "f1", "docs", False),
    Shortcut("all", EVERY_MODE, "switch panel", "tab / ← →", "focus_next", True),
    Shortcut("all", EVERY_MODE, "quit", "esc", "quit", True),
]
COMMENT_PLACEHOLDER = "comment, needed when sending back or rejecting · enter keeps it"
RUN_STATES = {"review": "needs you", "running": "working", "finished": "finished"}


@dataclass
class Run:
    title: str
    path: Path
    state: str = "running"
    log_lines: list[Text] = field(default_factory=list)
    step: Step | None = None
    keys: dict[str, str] = field(default_factory=dict)
    payload: dict[str, Any] = field(default_factory=dict)
    report_path: Path | None = None
    run_dir: Path | None = None
    seen: int = 0
    silent_since: float | None = None


class ChoiceScreen(ModalScreen[str | None]):
    """Asks one question. Each choice is a label, the key that picks it, and the value it returns."""

    BINDINGS = [Binding("escape", "pick('')", "Cancel")]

    def __init__(self, question: str, detail: str, choices: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.question = question
        self.detail = detail
        self.choices = choices

    def compose(self) -> ComposeResult:
        with Vertical(classes="card", id="confirm"):
            yield Static(self.question, classes="heading")
            yield Static(self.detail, classes="quiet")
            with Horizontal(classes="keys"):
                for label, key, value in self.choices:
                    yield Key(label, key, f"screen.pick('{value}')", id=f"choice-{value}")
                yield Key("cancel", "esc", "screen.pick('')", id="choice-cancel")

    def on_key(self, event: events.Key) -> None:
        for _, key, value in self.choices:
            if event.key == key:
                event.stop()
                self.dismiss(value)
                return

    def action_pick(self, value: str) -> None:
        self.dismiss(value or None)


class ShortcutsScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "close", "Close")]

    def __init__(self, entries: list[tuple[str, str, str]]) -> None:
        super().__init__()
        self.entries = entries

    def compose(self) -> ComposeResult:
        with Vertical(classes="card", id="shortcuts"):
            yield Static("Shortcuts", classes="heading")
            yield Static("Press a letter, or click a line.", classes="quiet")
            for label, key, action in self.entries:
                yield Key(label, key, f'screen.choose("{action}")')
            yield Static("esc closes", classes="field")

    def on_key(self, event: events.Key) -> None:
        for _, key, action in self.entries:
            if event.key == key:
                event.stop()
                self.dismiss(action)
                return

    def action_choose(self, action: str) -> None:
        self.dismiss(action)

    def action_close(self) -> None:
        self.dismiss(None)


def waiting_review(run_dir: Path) -> tuple[WorkflowDefinition, Step, dict[str, Any]]:
    """For a run stopped at a review: its workflow, the review step, and the work to be reviewed."""
    state = json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    definition = WorkflowDefinition.model_validate(json.loads((run_dir / "workflow.wd.json").read_text(encoding="utf-8")))
    return definition, definition.step(state["current"]), state["outputs"].get(state["previous"] or "", {})


def find_workflows(root: Path) -> list[Path]:
    found = [*[path for path in root.glob("*.wd.json") if _imported_beside(path) is False], *root.glob("*/*.wd.json")]
    return sorted(path for path in found if not any(part.startswith(".") for part in path.relative_to(root).parts))


def _imported_beside(loose_file: Path) -> bool:
    """Whether a workflow file lying loose in a folder has been imported into a folder of its own beside it, so it is not listed twice."""
    try:
        name = str(json.loads(loose_file.read_text(encoding="utf-8")).get("name", ""))
    except (OSError, ValueError):
        return False
    return name != "" and (loose_file.parent / name / "workflow.wd.json").exists()


def workflow_title(path: Path) -> str:
    try:
        loaded = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return path.parent.name
    return str(loaded.get("title") or loaded.get("name") or path.parent.name)


class HomeApp(ForceApp[None]):
    BINDINGS = [
        Binding("ctrl+n", "new", "New workflow", priority=True),
        Binding("ctrl+r", "run", "Run", priority=True),
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("ctrl+p", "preferences", "Preferences", priority=True),
        Binding("ctrl+q", "quit", "Quit", priority=True),
        Binding("f1", "docs", "Docs", priority=True),
        Binding("left", "pane(-1, False)", "Panel to the left", priority=True),
        Binding("right", "pane(1, False)", "Panel to the right", priority=True),
    ]

    def __init__(
        self,
        root: Path | None = None,
        folders: dict[str, Path] | None = None,
        generator: Generator | None = None,
        model_label: str = "",
        theme_name: str | None = None,
    ) -> None:
        self.settings = get_settings(load_config())
        super().__init__(theme_name or str(self.settings["theme"]))
        self.root = (root or Path.cwd()).resolve()
        self.folders = dict(folders or {})
        if self.root not in self.folders.values():
            self.folders[self.root.name] = self.root
        self.generator = generator
        self.model_label = model_label
        self.paths: list[Path] = []
        self.path: Path | None = None
        self.draft: Draft | None = Draft()
        self.new_draft = self.draft
        self.editable = True
        self.generation_number = 0
        self.last_request = ""
        self.runs: list[Run] = []
        self.viewing: Run | None = None
        self.shown_runs: list[tuple[str, str, str]] = []
        self.lock = asyncio.Lock()
        self.unsaved_paths: set[Path] = set()
        self.pending_verdict: str | None = None

    @property
    def mode(self) -> str:
        if self.viewing is not None:
            return self.viewing.state
        return "edit" if self.editable is True else "readonly"

    def compose(self) -> ComposeResult:
        with Horizontal(id="shell"):
            with Vertical(classes="side", id="left"):
                yield brand()
                yield Static("workflows", classes="field")
                yield Picker(id="workflows")
            with Vertical(id="centre"):
                yield Static("", classes="heading", id="title")
                yield Static("", classes="quiet", id="asks")
                yield Static("", id="summary")
                yield Flow(classes="body", id="flow")
                with VerticalScroll(classes="body", id="run"):
                    yield Static("", id="log")
                    yield Markdown("", id="payload")
                yield Input(placeholder=COMMENT_PLACEHOLDER, id="comment")
                yield Static("", classes="quiet", id="hint")
            with Vertical(classes="side", id="right"):
                yield Static("waiting for you", classes="quiet", id="waiting-title")
                yield Picker(id="waiting")
                yield Static("Nothing is waiting. A run that stops for your review shows up here.", classes="quiet", id="waiting-empty")
        with Horizontal(id="footer"):
            yield Static("", id="footer-text")
            yield Key("more shortcuts", "?", "app.shortcuts", id="more")

    async def on_mount(self) -> None:
        self.paths = self._workflows()
        self._adopt_runs()
        self.set_interval(0.3, self._watch_runs)
        await self._list_workflows(self.paths[0] if len(self.paths) > 0 else None)
        self.query_one("#workflows").focus()

    def _adopt_runs(self) -> bool:
        """List runs that are not yet on screen: stopped at a review, or still working in the background from an earlier session."""
        known = {run.run_dir for run in self.runs}
        found = [waiting for place in self.folders.values() for waiting in waiting_runs(place / ".force" / "runs") if waiting not in known]
        for run_dir in found:
            try:
                manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
                definition, step, payload = waiting_review(run_dir)
                events_so_far = read_events(run_dir / "audit.jsonl")
            except (OSError, ValueError, KeyError):
                continue
            run = Run(title=definition.title or definition.name, path=Path(manifest["workflowFile"]), state="review", run_dir=run_dir)
            run.step = step
            run.keys = verdict_keys(step)
            run.payload = payload
            run.log_lines = [Text.assemble((f"{name}: ", "dim"), str(value)) for name, value in manifest.get("input", {}).items()]
            run.log_lines.append(Text(f"\nstarted {manifest.get('startedAt', '')}, picked up where it stopped", style="dim"))
            for event in events_so_far:
                if event["type"] == "step.completed":
                    run.log_lines.append(Text.assemble(("› ", "bold"), (definition.step(event["step"]).name, "bold"), ("  done", "dim")))
            run.log_lines.append(Text.assemble(("\n› ", "bold"), (step.name, "bold"), ("  human", "dim")))
            progress = run_dir / PROGRESS
            run.seen = len(progress.read_text(encoding="utf-8").split("\n")) - 1 if progress.exists() else 0
            self.runs.append(run)
        known = {run.run_dir for run in self.runs}
        beating = [beat.parent for place in self.folders.values() for beat in (place / ".force" / "runs").glob(f"*/{ALIVE}")]
        working = [run_dir for run_dir in beating if run_dir not in known and is_alive(run_dir) and not (run_dir / "state.json").exists()]
        for run_dir in working:
            try:
                manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            run = Run(title=manifest["workflow"]["title"] or manifest["workflow"]["name"], path=Path(manifest["workflowFile"]), run_dir=run_dir)
            run.log_lines = [Text.assemble((f"{name}: ", "dim"), str(value)) for name, value in manifest.get("input", {}).items()]
            self.runs.append(run)
        return len(found) + len(working) > 0


    def _workflows(self) -> list[Path]:
        """Workflows from every known folder: the one in use first, then the rest. A folder that has gone missing is skipped."""
        places = [self.root, *[place for place in self.folders.values() if place != self.root]]
        return [path for place in places if place.is_dir() for path in find_workflows(place)]

    def _workflow_line(self, path: Path) -> Text:
        line = Text(workflow_title(path))
        if len(self.folders) > 1:
            place = str(folder_of(path, self.folders, self.root)).replace(str(Path.home()), "~", 1)
            line.append(f"\n{place}", style="dim")
        return line

    async def _list_workflows(self, select: Path | None) -> None:
        self.paths = self._workflows()
        titles = [Text("+ new workflow", style="bold"), *[self._workflow_line(path) for path in self.paths]]
        self.query_one("#workflows", Picker).set_items(titles, index=self.paths.index(select) + 1 if select in self.paths else 0)
        await self._show(select if select in self.paths else None)

    def _target(self, list_view: Picker) -> Path | Run | None:
        index = list_view.index
        if index is None:
            return None
        if list_view.id == "waiting":
            return self.runs[index] if index < len(self.runs) else None
        return self.paths[index - 1] if 0 < index <= len(self.paths) else None

    async def _follow(self, list_view: Picker) -> None:
        if list_view.id not in {"workflows", "waiting"} or list_view.index is None or list_view.has_focus is False:
            return
        target = self._target(list_view)
        if isinstance(target, Run):
            if self.viewing is not target:
                await self._view(target)
        elif list_view.id == "workflows" and (self.viewing is not None or target != self.path):
            await self._show(target)

    async def on_picker_highlighted(self, event: Picker.Highlighted) -> None:
        if not isinstance(event, Picker.Selected):
            await self._follow(event.picker)

    async def on_descendant_focus(self, event: events.DescendantFocus) -> None:
        self._draw_footer()
        if isinstance(event.widget, Picker):
            await self._follow(event.widget)

    async def on_picker_selected(self, event: Picker.Selected) -> None:
        if event.picker.id == "flow":
            self.action_edit()
        elif event.picker.id == "waiting":
            self.query_one("#run").focus()
        elif event.picker.index == 0 and self.generator is not None and len(self.new_draft.steps) == 0:
            self._open_prompt(first_time=True)
        else:
            self.query_one("#flow").focus()

    async def _show(self, path: Path | None) -> None:
        self.viewing = None
        self.path = path
        if path is None:
            self.draft = self.new_draft
        else:
            try:
                self.draft = from_workflow(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, KeyError):
                self.draft = None
        self.editable = self.draft is not None
        await self._refresh(0)

    async def _view(self, run: Run) -> None:
        self.viewing = run
        self._reset_comment()
        await self._refresh(None)


    async def _refresh(self, select_index: int | None) -> None:
        async with self.lock:
            await self._draw_runs()
            if self.viewing is not None:
                self._draw_run(self.viewing)
            else:
                await self._draw_workflow(select_index)
            self._draw_footer()

    async def _draw_runs(self) -> None:
        waiting = self.query_one("#waiting", Picker)
        needing = sum(1 for run in self.runs if run.state == "review")
        self.query_one("#waiting-title", Static).update(f"waiting for you ({needing})" if needing > 0 else "waiting for you")
        self.query_one("#waiting-empty").display = len(self.runs) == 0
        shown = [(run.title, run.state, run.step.name if run.step is not None else "") for run in self.runs]
        if self.shown_runs != shown:
            self.shown_runs = shown
            waiting.set_items([self._run_line(run) for run in self.runs], index=None)
        waiting.choose(self.runs.index(self.viewing) if self.viewing in self.runs else None)

    def _run_line(self, run: Run) -> Text:
        if run.state == "review" and run.step is not None:
            return Text.assemble((run.title, "bold"), (f"\n{run.step.name}", ""))
        return Text.assemble((run.title, "dim"), (f"\n{RUN_STATES[run.state]}", "dim"))

    def _draw_run(self, run: Run) -> None:
        self.query_one("#flow").display = False
        self.query_one("#run").display = True
        self.query_one("#hint").display = True
        self.query_one("#payload").display = run.state == "review"
        self.query_one("#comment").display = run.state == "review"
        self.query_one("#title", Static).update(Text.assemble(run.title, (f"   {RUN_STATES[run.state]}", "dim")))
        self.query_one("#asks", Static).update("")
        self.query_one("#summary").display = False
        self.query_one("#log", Static).update(Text("\n").join(run.log_lines))
        hint = "working…"
        if run.state == "review" and run.step is not None:
            self.query_one("#payload", Markdown).update(_as_markdown(run.payload))
            labels = [f"{(run.step.verdicts[name].label or name).lower()} ({key})" for key, name in run.keys.items()]
            kept = "comment kept, now choose · " if self.query_one("#comment", Input).value.strip() != "" else ""
            hint = kept + " · ".join([*labels, "comment (c)"])
        elif run.state == "finished":
            hint = "open report (o) · run again (ctrl+r) · clear (x)"
        self.query_one("#hint", Static).update(hint)
        self.query_one("#run", VerticalScroll).scroll_end(animate=False)

    async def _draw_workflow(self, select_index: int | None) -> None:
        self.query_one("#flow").display = True
        for hidden in ("#run", "#hint", "#comment"):
            self.query_one(hidden).display = False
        title = self.query_one("#title", Static)
        asks = self.query_one("#asks", Static)
        summary = self.query_one("#summary", Static)
        note = self.draft.summary.strip() if self.draft is not None else ""
        summary.update(Text.assemble(("AI: ", "bold"), note))
        summary.display = note != ""
        flow = self.query_one("#flow", Flow)
        if self.draft is None and self.path is not None:
            try:
                definition, _ = load_definition(self.path)
            except (OSError, ValueError) as unreadable:
                title.update(self.path.parent.name)
                asks.update("This workflow file cannot be read.")
                flow.set_items([Text(str(unreadable)[:600], style="red")], enabled=False)
                return
            title.update(definition.title or definition.name)
            asks.update("Protected: made outside the designer, so it runs as it is. Press u to unlock it for editing.")
            lines = []
            for index, step in enumerate(step for step in definition.steps if step.type != "terminal"):
                line = Text.assemble((f"{index + 1:>2}  ", "dim"), (f"{'files' if step.is_upload else step.executor:<9}", "dim"), (step.name, "bold"))
                if step.description.strip() != "":
                    line.append(f"\n             {step.description.strip()}", style="dim")
                try:
                    skills = [skill.name for skill in skills_for(step, self.path.parent)] if step.executor == "agent" else []
                except AgentStop:
                    skills = []
                if len(skills) > 0:
                    line.append(f"\n             skill{'s' if len(skills) != 1 else ''}: {', '.join(skills)}", style="green")
                lines.append(line)
            flow.set_items(lines, enabled=False)
            return
        draft = self.draft or Draft()
        unsaved = "   (not saved yet)" if self.path is None and len(draft.steps) > 0 else ""
        title.update(Text.assemble(draft.title.strip() or "New workflow", (unsaved, "dim")))
        asks.update(f"asks for: {', '.join(entry.name for entry in draft.inputs) or 'nothing'}")
        if len(draft.steps) == 0:
            hint = "Press g to describe it and let the AI draw it. Or tab here and press s, a or r to add a step." if self.generator else "No steps yet. Tab here and press s, a or r to add one."
            flow.set_items([Text(hint, style="dim")], enabled=False)
            return
        flow.show(draft, select_index if select_index is not None else flow.index)


    def _typing(self) -> bool:
        return isinstance(self.focused, (Input, TextArea)) or isinstance(self.screen, ModalScreen)

    async def on_key(self, event: events.Key) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        if isinstance(self.focused, Input):
            if event.key == "escape":
                self._leave_comment()
            return
        mode = self.mode
        pane = self._pane()
        if event.key == "question_mark":
            self.action_shortcuts()
        elif event.key == "escape":
            event.stop()
            event.prevent_default()
            self.call_later(self.action_quit)
        elif pane == "workflows" and mode in {"edit", "readonly"} and event.key in WORKFLOW_KEYS:
            await self.run_action(WORKFLOW_KEYS[event.key])
        elif pane == "steps" and mode == "edit" and event.key in STEP_KEYS:
            await self.run_action(STEP_KEYS[event.key])
        elif mode == "review" and self.viewing is not None and event.key in self.viewing.keys:
            await self.action_decide(self.viewing.keys[event.key])
        elif mode == "review" and event.key == "c":
            self.action_comment()
        elif mode == "finished" and event.key == "o":
            self.action_open_report()
        elif mode == "finished" and event.key == "x":
            await self.action_back()

    def _reset_comment(self) -> None:
        self.pending_verdict = None
        comment = self.query_one("#comment", Input)
        comment.value = ""
        comment.placeholder = COMMENT_PLACEHOLDER

    def _leave_comment(self) -> None:
        self.pending_verdict = None
        self.query_one("#comment", Input).placeholder = COMMENT_PLACEHOLDER
        self.query_one("#run").focus()
        if self.viewing is not None:
            self._draw_run(self.viewing)

    async def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id != "comment" or isinstance(self.screen, ModalScreen):
            return
        verdict_name = self.pending_verdict
        if verdict_name is not None and event.value.strip() != "":
            await self.action_decide(verdict_name)
        else:
            self._leave_comment()

    def _panes(self) -> list[Widget]:
        panes: list[Widget] = [self.query_one("#workflows")]
        if self.viewing is not None:
            panes.append(self.query_one("#run"))
        elif self.editable is True:
            panes.append(self.query_one("#flow"))
        if len(self.runs) > 0:
            panes.append(self.query_one("#waiting"))
        return panes

    def action_pane(self, offset: int, wrap: bool = True) -> None:
        panes = self._panes()
        focused = self.focused
        if wrap is False and isinstance(focused, Flow) and focused.sideways(offset) is True:
            return
        if focused in panes:
            current = panes.index(focused)
        elif focused is not None and focused.id == "comment" and self.viewing is not None:
            current = 1
        else:
            current = 0
        target = (current + offset) % len(panes) if wrap is True else min(max(current + offset, 0), len(panes) - 1)
        panes[target].focus()

    def check_action(self, action: str, parameters: tuple[object, ...]) -> bool | None:
        if action == "pane" and len(parameters) > 1 and parameters[1] is False:
            return self._typing() is False
        return True

    def action_focus_next(self) -> None:
        if isinstance(self.screen, ModalScreen):
            super().action_focus_next()
        else:
            self.action_pane(1)

    def action_focus_previous(self) -> None:
        if isinstance(self.screen, ModalScreen):
            super().action_focus_previous()
        else:
            self.action_pane(-1)

    def _pane(self) -> str:
        if self.viewing is not None:
            return "run"
        return "steps" if self.focused is not None and self.focused.id == "flow" else "workflows"

    def _shortcuts(self, footer_only: bool) -> list[tuple[str, str, str]]:
        mode = self.mode
        pane = self._pane()
        entries = [
            (label, key, action)
            for owner, modes, label, key, action, in_footer in SHORTCUTS
            if owner in (pane, "all") and mode in modes and (in_footer is True or footer_only is False)
        ]
        if self.generator is None:
            entries = [entry for entry in entries if entry[2] != "ask_ai"]
        if self.path is None and pane != "run":
            entries = [entry for entry in entries if entry[2] not in {"run", "delete_workflow", "duplicate_workflow"}]
        run = self.viewing
        if run is not None and run.state == "review" and run.step is not None:
            step = run.step
            verdicts = [((step.verdicts[name].label or name).lower(), key, f"decide('{name}')") for key, name in run.keys.items()]
            entries = [*verdicts, *entries]
        return entries

    def _draw_footer(self) -> None:
        if isinstance(self.focused, Input) and not isinstance(self.screen, ModalScreen):
            enter = "enter send it" if self.pending_verdict is not None else "enter keep comment"
            self.query_one("#footer-text", Static).update(f"{enter} · esc back to the run")
            return
        shown = " · ".join(f"{key} {label}" for label, key, _ in self._shortcuts(footer_only=True))
        self.query_one("#footer-text", Static).update(shown)

    def action_shortcuts(self) -> None:
        if isinstance(self.screen, ModalScreen):
            return
        entries = self._shortcuts(footer_only=False)

        async def chosen(action: str | None) -> None:
            if action is not None:
                await self.run_action(action)

        self.push_screen(ShortcutsScreen(entries), chosen)


    def _selected(self) -> int | None:
        index = self.query_one("#flow", Picker).index
        return index if self.draft is not None and index is not None and index < len(self.draft.steps) else None

    async def _changed(self, select_index: int | None, by_ai: bool = False) -> None:
        if self.draft is not None and by_ai is False:
            self.draft.summary = ""
        if self.draft is not None and self.path is not None:
            if len(draft_problems(self.draft)) == 0:
                self.path.write_text(json.dumps(to_workflow(self.draft), indent=2) + "\n", encoding="utf-8")
                self.unsaved_paths.discard(self.path)
            else:
                self.unsaved_paths.add(self.path)
        await self._refresh(select_index)

    def action_add(self, kind: str) -> None:
        if self.mode != "edit" or self.draft is None:
            return
        draft = self.draft
        selected = self._selected()
        position = len(draft.steps) if selected is None else selected + 1
        new_step = DraftStep(kind=kind, name="", script=STARTER_SCRIPT if kind == "script" else "")

        async def placed(result: DraftStep | None) -> None:
            if result is not None:
                draft.steps.insert(position, result)
                await self._changed(position)

        self.push_screen(StepForm(new_step, [step.name for step in draft.steps[:position]], self._skill_names()), placed)

    def action_edit(self) -> None:
        selected = self._selected()
        if self.mode != "edit" or self.draft is None or selected is None:
            return
        draft = self.draft

        async def changed(result: DraftStep | None) -> None:
            if result is not None:
                rename_step(draft, draft.steps[selected].name, result.name)
                draft.steps[selected] = result
                await self._changed(selected)

        self.push_screen(StepForm(draft.steps[selected], [step.name for step in draft.steps[:selected]], self._skill_names()), changed)

    def action_inputs(self) -> None:
        if self.mode != "edit" or self.draft is None:
            return
        draft = self.draft

        async def changed(text: str | None) -> None:
            if text is not None:
                draft.inputs = inputs_from_text(text)
                await self._changed(self._selected())

        self.push_screen(InputsForm(inputs_as_text(draft.inputs)), changed)

    def action_title(self) -> None:
        if self.mode != "edit" or self.draft is None:
            return
        draft = self.draft

        async def changed(text: str | None) -> None:
            if text is not None:
                draft.title = text.strip()
                await self._changed(self._selected())
                await self._retitle()

        self.push_screen(TitleForm(draft.title), changed)

    async def _retitle(self) -> None:
        if self.path is not None:
            await self._list_workflows(self.path)

    async def action_move(self, offset: int) -> None:
        selected = self._selected()
        target = -1 if selected is None else selected + offset
        if self.draft is None or selected is None or target < 0 or target >= len(self.draft.steps):
            return
        steps = self.draft.steps
        steps[selected], steps[target] = steps[target], steps[selected]
        await self._changed(target)

    async def action_delete(self) -> None:
        selected = self._selected()
        if self.draft is not None and selected is not None:
            del self.draft.steps[selected]
            await self._changed(selected)

    async def action_duplicate(self) -> None:
        selected = self._selected()
        if self.draft is None or selected is None:
            return
        names = {step.name for step in self.draft.steps}
        name = f"{self.draft.steps[selected].name} copy"
        number = 2
        while name in names:
            name = f"{self.draft.steps[selected].name} copy {number}"
            number += 1
        self.draft.steps.insert(selected + 1, self.draft.steps[selected].model_copy(deep=True, update={"name": name}))
        await self._changed(selected + 1)

    def action_edit_workflow(self) -> None:
        if self._typing() or self.viewing is not None:
            return
        if self.editable is True:
            self.query_one("#flow").focus()
        else:
            self.action_unlock()

    def action_unlock(self) -> None:
        """Offer to rewrite a protected workflow into one the designer can edit, saying first what the rewrite changes."""
        path = self.path
        if self._typing() or self.viewing is not None or path is None or self.editable is True:
            return
        try:
            draft, changes = unlock(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError, KeyError, AttributeError):
            draft, changes = None, []
        if draft is None:
            self.notify(f"This workflow has a step the designer has no equivalent for, so it stays protected. Edit the file directly: {path}", timeout=8)
            return
        kept = path.with_name(f"{path.name.removesuffix('.wd.json')}.original.json")

        async def answered(choice: str | None) -> None:
            if choice == "unlock":
                shutil.copyfile(path, kept)
                path.write_text(json.dumps(to_workflow(draft), indent=2) + "\n", encoding="utf-8")
                await self._show(path)
                self.query_one("#flow").focus()

        detail = "\n".join([*(changes or ["Step ids and anything the designer has no field for are rewritten."]), f"The original is kept beside it as {kept.name}."])
        self.push_screen(ChoiceScreen(f"Unlock {workflow_title(path)} for editing?", detail, [("unlock", "u", "unlock")]), answered)

    async def action_duplicate_workflow(self) -> None:
        if self._typing() or self.viewing is not None:
            return
        path = self.path
        if path is None:
            self.notify("Save this workflow first, then duplicate it.", severity="warning")
            return
        workflow = json.loads(path.read_text(encoding="utf-8"))
        workflow["title"] = f"{workflow_title(path)} copy"
        workflow["name"] = f"{workflow.get('name') or path.parent.name}-copy"
        home = folder_of(path, self.folders, self.root)
        folder = home / workflow["name"]
        number = 2
        while folder.exists():
            folder = home / f"{workflow['name']}-{number}"
            number += 1
        if path.parent in self.folders.values():
            folder.mkdir(parents=True)
        else:
            shutil.copytree(path.parent, folder)
        copy_path = folder / path.name
        copy_path.write_text(json.dumps(workflow, indent=2) + "\n", encoding="utf-8")
        self.notify(f"Duplicated as {workflow['title']}.")
        await self._list_workflows(copy_path)

    def action_delete_workflow(self) -> None:
        if self._typing() or self.viewing is not None:
            return
        path = self.path
        if path is None:
            self.notify("This workflow has not been saved, so there is nothing to delete.", severity="warning")
            return
        folder = path.parent
        ours = {path.name, "simulated", f"{path.name}.bak"}
        whole_folder = folder not in self.folders.values() and all(entry.name in ours for entry in folder.iterdir())
        what = f"the folder {folder}" if whole_folder else f"the file {path}"

        async def confirmed(answer: str | None) -> None:
            if answer != "delete":
                return
            if whole_folder:
                shutil.rmtree(folder)
            else:
                path.unlink()
            self.notify(f"Deleted {workflow_title_cache}.")
            await self._list_workflows(next(iter(self._workflows()), None))

        workflow_title_cache = workflow_title(path)
        detail = f"This removes {what}. It cannot be undone. Past runs and their reports are kept."
        self.push_screen(ChoiceScreen(f"Delete {workflow_title_cache}?", detail, [("delete", "y", "delete")]), confirmed)

    async def action_new(self) -> None:
        if self._typing():
            return
        self.query_one("#workflows", Picker).choose(0)
        await self._show(None)
        if self.generator is not None and len(self.new_draft.steps) == 0:
            self._open_prompt(first_time=True)
        else:
            self.query_one("#flow").focus()

    async def action_save(self) -> None:
        if isinstance(self.screen, ModalScreen):
            if hasattr(self.screen, "action_submit"):
                self.screen.action_submit()
            elif hasattr(self.screen, "action_save"):
                self.screen.action_save()
            elif hasattr(self.screen, "action_start"):
                self.screen.action_start()
            return
        if self.mode != "edit" or self.draft is None:
            return
        problems = draft_problems(self.draft)
        if len(problems) > 0:
            self.notify("\n".join(problems), severity="error", timeout=8)
            return
        if self.path is None:
            workflow = to_workflow(self.draft)
            saved_path = write_workflow(self._new_folder(workflow["name"]), workflow)
            self.new_draft = Draft()
            await self._list_workflows(saved_path.resolve())
        else:
            await self._changed(self._selected())
        self.notify(f"Saved to {self.path}")


    def action_ask_ai(self) -> None:
        if self.generator is not None and self.mode == "edit" and self.draft is not None:
            self._open_prompt(first_time=len(self.draft.steps) == 0)

    def _open_prompt(self, first_time: bool, text: str | None = None) -> None:
        self.push_screen(PromptScreen(first_time, text or ""), self._on_prompt)

    def _skills_dir(self) -> Path:
        return self.path.parent if self.path is not None else self.root

    def _skill_names(self) -> list[str]:
        return list(find_skills(self._skills_dir()))

    def action_skills(self) -> None:
        if self._typing():
            return
        self.push_screen(SkillsScreen(self._skills_dir()))

    async def _load_example(self, slug: str) -> None:
        example = find_example(slug)
        if example is None:
            return
        path = write_example(example, self._new_folder(example.slug))
        if self.new_draft.example == slug:
            self.new_draft = Draft()
        await self._list_workflows(path)
        self.query_one("#workflows").focus()
        self.notify(f"Loaded {example.draft.title} with its sample data. Press ctrl+r to run it.", timeout=8)

    async def _on_prompt(self, request: str | None) -> None:
        if request is None:
            return
        if request.startswith(EXAMPLE_PREFIX):
            await self._load_example(request[len(EXAMPLE_PREFIX):])
            return
        self.last_request = request
        self.generation_number += 1
        self.push_screen(GeneratingScreen(request, self.model_label), self._on_generating_closed)
        self._generate(request, self.generation_number)

    def _on_generating_closed(self, choice: str | None) -> None:
        self.generation_number += 1
        if choice == "retry" and self.draft is not None:
            self._open_prompt(first_time=len(self.draft.steps) == 0, text=self.last_request)

    @work(thread=True)
    def _generate(self, request: str, generation_number: int) -> None:
        if self.generator is None or self.draft is None:
            return
        previous = self.draft if len(self.draft.steps) > 0 else None
        try:
            generated = self.generator(request, previous)
        except Exception as error:
            self.call_from_thread(self._generation_failed, str(error), generation_number)
            return
        self.call_from_thread(self._apply_generated, generated, generation_number)

    async def _apply_generated(self, generated: Draft, generation_number: int) -> None:
        if generation_number != self.generation_number:
            return
        if isinstance(self.screen, GeneratingScreen):
            self.generation_number -= 1
            self.screen.dismiss("done")
        if generated.example != "" and self.path is None:
            await self._load_example(generated.example)
            return
        self.draft = generated
        if self.path is None:
            self.new_draft = generated
        await self._changed(0, by_ai=True)

    def _generation_failed(self, reason: str, generation_number: int) -> None:
        if generation_number == self.generation_number and isinstance(self.screen, GeneratingScreen):
            self.screen.call_after_refresh(self.screen.show_failure, reason[:400])


    async def action_run(self) -> None:
        if self._typing() or self.mode in {"running", "review"}:
            return
        path = self.viewing.path if self.viewing is not None else self.path
        if path is None:
            self.notify("Save the workflow first (ctrl+s), then run it.", severity="warning")
            return
        try:
            definition, definition_hash = load_definition(path)
        except (OSError, ValueError) as unreadable:
            self.notify(f"This workflow file cannot be read: {str(unreadable)[:300]}", severity="error", timeout=8)
            return
        problems = find_problems(definition)
        if len(problems) > 0:
            self.notify("\n".join(problems), severity="error", timeout=8)
            return
        title = definition.title or definition.name
        if await self._tools_ready(definition, path) is False:
            return

        async def start(answers: dict[str, Any] | None) -> None:
            if answers is None:
                return
            values = collect(definition.triggerInput, answers, False)
            run = Run(title=title, path=path, run_dir=new_run_dir(folder_of(path, self.folders, self.root) / ".force" / "runs", definition.name))
            order = {"workflow": str(path), "input": values, "reviewer": reviewer_name(self.settings), "model": str(self.settings["model"])}
            (run.run_dir / "start.json").write_text(json.dumps(order), encoding="utf-8")
            start_worker(run.run_dir)
            run.log_lines = [Text.assemble((f"{name}: ", "dim"), str(value)) for name, value in values.items()]
            self.runs.append(run)
            await self._view(run)
            self.query_one("#run").focus()

        if len(definition.triggerInput) > 0:
            self.push_screen(InputsScreen(title, definition.triggerInput, {}), start)
        else:
            await start({})

    async def _tools_ready(self, definition: Any, path: Path) -> bool:
        """True when the run can start. When a skill's tools are missing, show the skills so the person can read and install them."""
        try:
            needed = [skill for step in definition.steps if step.executor == "agent" and uses_tools(step) for skill in skills_for(step, path.parent)]
            missing = sorted({skill.name for skill in needed if skill.environment is not None and skill.environment.ready is False})
        except AgentStop as stop:
            self.notify(str(stop), severity="error", timeout=10)
            return False
        if len(missing) == 0:
            return True
        self.notify(f"Install the tools for {', '.join(missing)} first: pick the skill and press i. Then run again.", severity="warning", timeout=10)
        self.push_screen(SkillsScreen(path.parent))
        return False

    async def _watch_runs(self) -> None:
        """Read what each working run's background process has written since the last look, and adopt runs begun elsewhere."""
        changed = self._adopt_runs()
        for run in [run for run in self.runs if run.state == "running" and run.run_dir is not None]:
            if is_alive(run.run_dir):
                run.silent_since = None
            elif run.silent_since is None:
                run.silent_since = time.monotonic()
            gone = run.silent_since is not None and time.monotonic() - run.silent_since >= worker.GONE_AFTER_SECONDS
            progress = run.run_dir / PROGRESS
            lines = progress.read_text(encoding="utf-8").split("\n")[:-1] if progress.exists() else []
            for line in lines[run.seen:]:
                run.seen += 1
                changed = True
                note = json.loads(line)
                if note["event"] == "waiting":
                    if run.seen == len(lines) and (run.run_dir / "state.json").exists() and not (run.run_dir / "decision.json").exists():
                        await self._needs_review(run, run.run_dir)
                elif note["event"] == "ended":
                    await self._finished(run, Path(note["report"]) if note["report"] else None, note["status"])
                else:
                    self._progress(run, note)
            if gone and run.state == "running" and run.seen == len(lines):
                changed = True
                await self._finished(run, None, "failed: the run stopped without saying why")
        if changed:
            await self._refresh(None)

    def _progress(self, run: Run, note: dict[str, Any]) -> None:
        event, details = note["event"], note.get("details") or {}
        if event == "started":
            attempt = details.get("attempt", 1)
            suffix = f", attempt {attempt}" if attempt > 1 else ""
            run.log_lines.append(Text.assemble(("\n› ", "bold"), (note["name"], "bold"), (f"  {note['executor']}{suffix}", "dim")))
        elif event == "action":
            run.log_lines.append(Text(f"  {details.get('text')}", style="dim"))
        elif event == "failed":
            run.log_lines.append(Text(f"  failed: {details.get('error')}", style="red"))
        elif event == "stopped":
            run.log_lines.append(Text("  stopped without a decision", style="dim"))
        else:
            notes = [f"{details.get('durationSeconds')}s"]
            if details.get("simulated") is True:
                notes.append("prepared output, no model key")
            if details.get("confidence") is not None:
                notes.append(f"confidence {details['confidence']}")
            verdict = details.get("result", {}).get("verdict") if note["decides"] is True else None
            if verdict is not None:
                notes.append(f"decision: {verdict}")
            run.log_lines.append(Text(f"  done, {', '.join(notes)}", style="dim"))

    async def _needs_review(self, run: Run, run_dir: Path) -> None:
        _, step, payload = waiting_review(run_dir)
        run.state = "review"
        run.run_dir = run_dir
        run.step = step
        run.keys = verdict_keys(step)
        run.payload = payload
        if self.viewing is not run:
            self.notify(f"{run.title} is waiting for you: {step.name}")
        await self._refresh(None)

    def action_comment(self) -> None:
        if self.mode == "review":
            self.query_one("#comment", Input).focus()

    async def action_decide(self, verdict_name: str) -> None:
        run = self.viewing
        if run is None or run.state != "review" or run.step is None:
            return
        comment = self.query_one("#comment", Input).value.strip()
        if run.step.verdicts[verdict_name].requiresComment is True and comment == "":
            label = (run.step.verdicts[verdict_name].label or verdict_name).lower()
            self.pending_verdict = verdict_name
            box = self.query_one("#comment", Input)
            box.placeholder = f"why? write a comment and press enter to {label}"
            box.focus()
            self._draw_footer()
            return
        run.state = "running"
        run.step = None
        self._reset_comment()
        self.query_one("#run").focus()
        await self._refresh(None)
        if run.run_dir is not None:
            order = {"verdict": verdict_name, "comment": comment, "reviewer": reviewer_name(self.settings), "model": str(self.settings["model"])}
            (run.run_dir / "decision.json").write_text(json.dumps(order), encoding="utf-8")
            start_worker(run.run_dir)

    async def _finished(self, run: Run, report_path: Path | None, status: str) -> None:
        run.state = "finished"
        run.step = None
        run.report_path = report_path
        run.log_lines.append(Text.assemble(("\noutcome: ", "dim"), (status, "bold")))
        if report_path is not None:
            run.log_lines.append(Text(f"report: {report_path}", style="dim"))
        if self.viewing is not run:
            self.notify(f"{run.title} finished: {status}")
        await self._refresh(None)
        if report_path is not None and self.settings["open_report"] is True and self.is_headless is False:
            webbrowser.open(report_path.resolve().as_uri())

    def action_open_report(self) -> None:
        if self.viewing is not None and self.viewing.report_path is not None:
            webbrowser.open(self.viewing.report_path.resolve().as_uri())

    async def action_back(self) -> None:
        run = self.viewing
        if run is not None and run.state == "finished":
            self.runs.remove(run)
            self.query_one("#workflows").focus()
            await self._show(self.path)


    def action_preferences(self) -> None:
        if self._typing():
            return

        def saved(outcome: dict[str, Any] | None) -> None:
            if outcome is not None:
                save_preferences(outcome)
                self.notify("Preferences saved. A changed model applies the next time you open Force.")
            self.settings = get_settings(load_config())
            self.theme = THEMES.get(str(self.settings["theme"]), THEMES["light"]).name

        self.push_screen(PreferencesScreen(self.settings), saved)

    def action_docs(self) -> None:
        from force.docs import open_docs

        self.notify(f"Docs opened in your browser: {open_docs()}")

    def _unsaved(self) -> list[str]:
        unsaved: list[str] = []
        if len(self.new_draft.steps) > 0 or self.new_draft.title.strip() != "":
            unsaved.append(self.new_draft.title.strip() or "New workflow")
        if self.path is not None and self.draft is not None and self.path in self.unsaved_paths:
            unsaved.append(self.draft.title.strip() or self.path.parent.name)
        return unsaved

    async def _save_all(self) -> bool:
        if self.path is not None and self.draft is not None and self.path in self.unsaved_paths:
            if len(draft_problems(self.draft)) > 0:
                self.notify("\n".join(draft_problems(self.draft)), severity="error", timeout=8)
                return False
            await self._changed(self._selected())
        if len(self.new_draft.steps) > 0 or self.new_draft.title.strip() != "":
            problems = draft_problems(self.new_draft)
            if len(problems) > 0:
                self.notify("The new workflow cannot be saved yet:\n" + "\n".join(problems), severity="error", timeout=8)
                return False
            write_workflow(self._new_folder(to_workflow(self.new_draft)["name"]), to_workflow(self.new_draft))
            self.new_draft = Draft()
        return True

    def _new_folder(self, name: str) -> Path:
        folder = self.root / name
        suffix = 2
        while folder.exists():
            folder = folder.with_name(f"{name}-{suffix}")
            suffix += 1
        return folder

    def _leave(self) -> None:
        self.exit(None)

    async def action_quit(self) -> None:
        if isinstance(self.screen, ModalScreen):
            self.screen.dismiss(None)
            return
        unsaved = self._unsaved()
        working = sum(1 for run in self.runs if run.state == "running")
        details: list[str] = []
        choices: list[tuple[str, str, str]] = []
        if len(unsaved) > 0:
            details.append(f"Not saved: {', '.join(unsaved)}.")
            choices.append(("save all and quit", "s", "save"))
        if working > 0:
            details.append(f"{working} run{'s are' if working != 1 else ' is'} still working. {'They carry' if working != 1 else 'It carries'} on in the background after you quit, and will be waiting for your review when you come back.")
        choices.append(("quit without saving" if len(unsaved) > 0 else "quit", "q", "quit"))

        async def answered(choice: str | None) -> None:
            if choice == "quit" or (choice == "save" and await self._save_all() is True):
                self._leave()

        self.push_screen(ChoiceScreen("Quit Force?", " ".join(details) or "Everything is saved.", choices), answered)
