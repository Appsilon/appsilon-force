from __future__ import annotations

from pathlib import Path

from rich.text import Text
from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Markdown, Static

from force.agentic import AgentStop, Skill, find_skills
from force.environments import SPEC_NAME, SkillSetupError, install
from force.ui import Key, Picker


def tools_state(skill: Skill) -> str:
    try:
        environment = skill.environment
    except AgentStop:
        return "its force.toml cannot be read"
    if environment is None:
        return "needs no tools"
    return "tools installed" if environment.ready else "tools not installed"


class SkillsScreen(ModalScreen[None]):
    """Every skill Force can find: what it tells an agent to do, what it would install, and a key to install it."""

    BINDINGS = [Binding("escape", "close", "Close"), Binding("i", "install", "Install tools")]

    def __init__(self, workflow_dir: Path) -> None:
        super().__init__()
        self.workflow_dir = workflow_dir
        self.skills: list[Skill] = []
        self.confirming: str = ""

    def compose(self) -> ComposeResult:
        with Vertical(classes="card full", id="skills-card"):
            yield Static("Skills", classes="heading")
            yield Static("Instructions an agent step can follow. A step with a skill runs commands and calls APIs on this machine.", classes="quiet")
            with Horizontal(id="skills-body"):
                yield Picker(id="skill-list")
                with VerticalScroll(id="skill-detail"):
                    yield Static("", id="skill-facts")
                    yield Markdown("", id="skill-text")
            yield Static("", id="skill-status")
            with Horizontal(classes="keys"):
                yield Key("install its tools", "i", "screen.install", id="install")
                yield Key("close", "esc", "screen.close", id="close")

    def on_mount(self) -> None:
        self._list(0)
        self.query_one("#skill-list").focus()

    def _list(self, index: int) -> None:
        self.skills = list(find_skills(self.workflow_dir).values())
        picker = self.query_one("#skill-list", Picker)
        if len(self.skills) == 0:
            picker.set_items([Text("No skills found.", style="dim")], enabled=False)
            self.query_one("#skill-facts", Static).update("Put one at skills/<name>/SKILL.md beside a workflow or in this folder.")
            return
        lines = [Text.assemble((skill.name, "bold"), (f"\n{skill.origin} · {tools_state(skill)}", "dim")) for skill in self.skills]
        picker.set_items(lines, index=index)
        self._show()

    def _chosen(self) -> Skill | None:
        index = self.query_one("#skill-list", Picker).index
        return self.skills[index] if index is not None and index < len(self.skills) else None

    def on_picker_highlighted(self, event: Picker.Highlighted) -> None:
        event.stop()
        self.confirming = ""
        self._show()

    def _show(self) -> None:
        skill = self._chosen()
        if skill is None:
            return
        facts = Text.assemble((skill.description or "No description.", ""), (f"\n\nfile: {skill.path}", "dim"))
        try:
            environment = skill.environment
        except AgentStop as unreadable:
            environment = None
            facts.append(f"\n{unreadable}", style="red")
        text = f"## What it tells the agent\n\n{skill.body}"
        if environment is not None:
            facts.append(f"\ntools: {environment.path}  ({'installed' if environment.ready else 'not installed'})", style="dim")
            spec = (skill.path.parent / SPEC_NAME).read_text(encoding="utf-8")
            plan = "\n".join(f"- {line}" for line in environment.plan())
            text = f"## What installing its tools does\n\n{plan}\n\n## {SPEC_NAME}\n\n```toml\n{spec}\n```\n\n{text}"
        self.query_one("#skill-facts", Static).update(facts)
        self.query_one("#skill-text", Markdown).update(text)
        self.query_one("#install").display = environment is not None and environment.ready is False
        self.query_one("#skill-status", Static).update("")

    def action_install(self) -> None:
        skill = self._chosen()
        if skill is None or skill.environment is None or skill.environment.ready:
            return
        if self.confirming != skill.name:
            self.confirming = skill.name
            self.query_one("#skill-status", Static).update(
                Text("This downloads and runs code from the source shown above. Press i again to install, or move away to cancel.", style="bold")
            )
            return
        self.confirming = ""
        self._install(skill)

    @work(thread=True)
    def _install(self, skill: Skill) -> None:
        status = self.query_one("#skill-status", Static)
        environment = skill.environment
        assert environment is not None
        try:
            install(environment, lambda text: self.app.call_from_thread(status.update, f"{skill.name}: {text}…"))
        except SkillSetupError as error:
            self.app.call_from_thread(status.update, Text(f"{skill.name} failed: {error}", style="red"))
            return
        index = self.query_one("#skill-list", Picker).index or 0
        self.app.call_from_thread(self._list, index)
        self.app.call_from_thread(status.update, f"{skill.name} is ready.")

    def action_close(self) -> None:
        self.dismiss(None)
