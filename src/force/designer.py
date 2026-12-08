from __future__ import annotations

from typing import Callable

from rich.text import Text
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.timer import Timer
from textual.widgets import Input, LoadingIndicator, Select, Static, TextArea

from force.brand import AMBER, GREEN
from force.draft import (
    KIND_LABELS,
    MAX_CONDITIONS,
    STARTER_SCRIPT,
    Draft,
    DraftStep,
    returns_as_text,
    returns_from_text,
    routes_as_text,
    routes_from_text,
    Column,
    flow_rows,
    send_back_index,
)
from force.examples import EXAMPLES
from force.ui import Key, Picker

KIND_COLOURS = {"files": "#9c8ad6", "script": "#7db5ea", "agent": GREEN, "review": AMBER}
KIND_HINTS = {
    "files": "Asks for files when a run starts and brings them into the run.",
    "script": "Code that prepares or checks data.",
    "agent": "A model does the work.",
    "review": "A person approves, sends back or rejects.",
}
INDENT = " " * 13

EXAMPLE_PREFIX = "example:"

Generator = Callable[[str, Draft | None], Draft]


def step_line(draft: Draft, index: int, routes_drawn: bool = False) -> Text:
    step = draft.steps[index]
    line = Text()
    line.append(f"{index + 1:>2}  ", style="dim")
    line.append(f"{KIND_LABELS[step.kind].lower():<9}", style=KIND_COLOURS[step.kind])
    line.append(step.name or "unnamed step", style="bold")
    line.append(f"\n{INDENT}{step.description.strip() or KIND_HINTS[step.kind]}", style="dim")
    if len(step.skills) > 0:
        line.append(f"\n{INDENT}skill{'s' if len(step.skills) != 1 else ''}: {', '.join(step.skills)}", style=GREEN)
    following = draft.steps[index + 1].name if index + 1 < len(draft.steps) else "done"
    always = next((route.to for route in step.routes if route.when == ""), following)
    for route in step.routes:
        if route.when != "" and routes_drawn is False:
            line.append(f"\n{INDENT}when {route.when} → {route.to}", style=AMBER)
    if routes_drawn is True:
        pass
    elif any(route.when != "" for route in step.routes):
        line.append(f"\n{INDENT}otherwise → {always}", style=AMBER)
    elif always != following and step.kind != "review":
        line.append(f"\n{INDENT}then → {always}", style=AMBER)
    if step.kind == "review" and index > 0:
        next_name = always
        back_name = draft.steps[send_back_index(draft, index)].name
        line.append(f"\n{INDENT}approve → {next_name} · send back → {back_name}", style="dim")
    return line


class Flow(Picker):
    """The steps of a workflow: one full-width step per row, with branches drawn side by side as smaller cards."""

    GAP = 2

    def __init__(self, id: str | None = None, classes: str | None = None) -> None:
        super().__init__(id=id, classes=classes)
        self.draft: Draft | None = None
        self.branch_rows: list[list[Column]] = []
        self.spans: list[list[tuple[int, int, int]]] = []
        self.fill = ""

    def set_items(self, items: list[Text], enabled: bool = True, index: int | None = 0) -> None:
        self.draft = None
        super().set_items(items, enabled, index)

    def show(self, draft: Draft, index: int | None) -> None:
        self.branch_rows, shown = flow_rows(draft)
        self.draft = draft
        self.items = [step_line(draft, position, position in shown) for position in range(len(draft.steps))]
        self.enabled = True
        self.choose(index)

    def _card(self, position: int, width: int) -> list[Text]:
        step = self.draft.steps[position]  # type: ignore[union-attr]
        fill = f"on {self.fill}" if position == self.index else ""
        head = Text.assemble((f"{position + 1} ", "dim"), (KIND_LABELS[step.kind].lower(), KIND_COLOURS[step.kind]))
        parts = [head, *Text(step.name or "unnamed step", style="bold").wrap(self.app.console, width - 4)]
        parts += Text(step.description.strip() or KIND_HINTS[step.kind], style="dim").wrap(self.app.console, width - 4)
        if len(step.skills) > 0:
            parts += Text(f"skills: {', '.join(step.skills)}", style=GREEN).wrap(self.app.console, width - 4)
        if step.kind == "review":
            back = self.draft.steps[send_back_index(self.draft, position)].name  # type: ignore[union-attr]
            parts += Text(f"send back → {back}", style="dim").wrap(self.app.console, width - 4)
        lines = [Text(""), *parts, Text("")]
        for line in lines:
            line.pad_left(2)
            line.pad_right(width - line.cell_len)
            line.stylize(fill)
        return lines

    def _columns(self, columns: list[Column], width: int) -> tuple[list[Text], list[list[tuple[int, int, int]]]]:
        each = (width - self.GAP * (len(columns) - 1)) // len(columns)
        headers = [[Text.assemble("  ", line) for line in Text(label, style=AMBER).wrap(self.app.console, each - 4)] for label, _ in columns]
        tallest = max(len(header) for header in headers)
        drawn: list[list[Text]] = []
        owners: list[list[int | None]] = []
        for header, (_, positions) in zip(headers, columns):
            lines: list[Text] = [*header, *[Text("") for _ in range(tallest - len(header))]]
            owner: list[int | None] = [None] * tallest
            for position in positions:
                card = self._card(position, each)
                lines += card
                owner += [position] * len(card)
            if len(positions) == 0:
                lines.append(Text("  no steps, carries straight on", style="dim"))
                owner.append(None)
            drawn.append(lines)
            owners.append(owner)
        height = max(len(lines) for lines in drawn)
        rows: list[Text] = []
        spans: list[list[tuple[int, int, int]]] = []
        for line_number in range(height):
            row = Text()
            span: list[tuple[int, int, int]] = []
            for column_number, lines in enumerate(drawn):
                cell = lines[line_number].copy() if line_number < len(lines) else Text("")
                cell.pad_right(each - cell.cell_len)
                owner = owners[column_number][line_number] if line_number < len(owners[column_number]) else None
                if owner is not None:
                    span.append((row.cell_len, row.cell_len + each, owner))
                row.append_text(cell)
                row.append(" " * self.GAP)
            rows.append(row)
            spans.append(span)
        return rows, spans

    def redraw(self) -> None:
        if self.draft is None:
            super().redraw()
            return
        width = max(self.scrollable_content_region.width, 24)
        variables = self.app.current_theme.variables
        self.fill = variables.get("pick" if self.active else "pick-quiet", "#333333")
        drawn = Text()
        self.spans = []
        chosen_row = 0
        for columns in self.branch_rows:
            if len(columns) == 1 and columns[0][0] == "":
                position = columns[0][1][0]
                lines = self._block(self.items[position], width, self.fill if position == self.index else None)
                spans = [[(0, width, position)] for _ in lines]
            else:
                lines, spans = self._columns(columns, width)
            for line, span in zip(lines, spans):
                if any(owner == self.index for _, _, owner in span) and chosen_row == 0:
                    chosen_row = len(self.spans)
                drawn.append_text(line)
                drawn.append("\n")
                self.spans.append(span)
        self.query_one("PickerBody").update(drawn)  # type: ignore[attr-defined]
        self.scroll_to(y=max(chosen_row - 2, 0), animate=False)

    def _item_at(self, row: int, column: int) -> int | None:
        if self.draft is None:
            return super()._item_at(row, column)
        if not 0 <= row < len(self.spans):
            return None
        return next((owner for start, end, owner in self.spans[row] if start <= column < end), None)

    def _place(self) -> tuple[int, int, int] | None:
        for row, columns in enumerate(self.branch_rows):
            for column, (_, positions) in enumerate(columns):
                if self.index in positions:
                    return row, column, positions.index(self.index)
        return None

    def action_move(self, offset: int) -> None:
        place = self._place()
        if self.draft is None or place is None:
            super().action_move(offset)
            return
        row, column, depth = place
        positions = self.branch_rows[row][column][1]
        if 0 <= depth + offset < len(positions):
            self._go(positions[depth + offset])
        elif 0 <= row + offset < len(self.branch_rows):
            filled = [positions for _, positions in self.branch_rows[row + offset] if len(positions) > 0]
            self._go(filled[0][0] if offset > 0 else filled[0][-1])

    def sideways(self, offset: int) -> bool:
        """Move to the branch beside this one. False when there is none, so the caller can change panel instead."""
        place = self._place()
        if self.draft is None or place is None:
            return False
        row, column, depth = place
        beside = column + offset
        while 0 <= beside < len(self.branch_rows[row]):
            positions = self.branch_rows[row][beside][1]
            if len(positions) > 0:
                self._go(positions[min(depth, len(positions) - 1)])
                return True
            beside += offset
        return False

    def _go(self, position: int) -> None:
        if position != self.index:
            self.choose(position)
            self.post_message(self.Highlighted(self))


class Dialog(ModalScreen[str | None]):
    """A card with one text box. Subclasses say what it asks and which key submits."""

    BINDINGS = [Binding("escape", "close", "Close")]
    heading = ""
    hint = ""
    submit_label = "save"
    close_label = "cancel"
    one_line = False

    def __init__(self, text: str = "") -> None:
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with Vertical(classes="card"):
            yield Static(self.heading, classes="heading")
            yield Static(self.hint, classes="quiet")
            yield Input(value=self.text, id="request") if self.one_line is True else TextArea(self.text, id="request", tab_behavior="focus")
            yield from self.extra()
            with Horizontal(classes="keys"):
                yield Key(self.submit_label, "enter" if self.one_line is True else "ctrl+s", "screen.submit", id="submit")
                yield Key(self.close_label, "esc", "screen.close", id="close")

    def extra(self) -> ComposeResult:
        return iter(())

    def on_mount(self) -> None:
        self.query_one("#request").focus()

    def on_input_submitted(self) -> None:
        self.action_submit()

    def action_submit(self) -> None:
        box = self.query_one("#request")
        self.dismiss(box.value if isinstance(box, Input) else box.text)  # type: ignore[attr-defined]

    def action_close(self) -> None:
        self.dismiss(None)


class PromptScreen(Dialog):
    submit_label = "draw it"

    def __init__(self, first_time: bool, text: str = "") -> None:
        super().__init__(text)
        if first_time is True:
            self.heading = "Describe the workflow you want"
            self.hint = "Say what goes in, what should come out, and where a person should check the work."
            self.close_label = "build it by hand"
        else:
            self.heading = "What should change?"
            self.hint = "The AI redraws the whole workflow with your change."
        self.first_time = first_time

    def extra(self) -> ComposeResult:
        if self.first_time is False:
            return
        yield Static("or start from an example: tab here, pick one, press enter", classes="field")
        yield Picker(id="examples")

    def on_mount(self) -> None:
        super().on_mount()
        if self.first_time is True:
            lines = [Text.assemble((example.draft.title, "bold"), (f"\n{example.summary}", "dim")) for example in EXAMPLES]
            self.query_one("#examples", Picker).set_items(lines, index=None)

    def on_picker_highlighted(self, event: Picker.Highlighted) -> None:
        event.stop()

    def on_picker_selected(self, event: Picker.Selected) -> None:
        event.stop()
        if event.picker.index is not None:
            self.dismiss(f"{EXAMPLE_PREFIX}{EXAMPLES[event.picker.index].slug}")

    def action_submit(self) -> None:
        request = self.query_one("#request", TextArea).text.strip()
        if request == "":
            self.app.notify("Describe what you want first.", severity="error")
            return
        self.dismiss(request)


class InputsForm(Dialog):
    heading = "What the workflow asks for"
    hint = "One per line, as  name: what it is.  Force asks for these when a run starts. Leave empty for none."


class TitleForm(Dialog):
    heading = "Workflow title"
    hint = "For example: Adverse Event Triage"
    one_line = True


class GeneratingScreen(ModalScreen[str | None]):
    BINDINGS = [Binding("escape", "close", "Cancel"), Binding("enter", "retry", "Try again")]

    def __init__(self, request: str, model_label: str) -> None:
        super().__init__()
        self.request = request
        self.model_label = model_label
        self.seconds = 0
        self.failed = False
        self.timer: Timer | None = None

    def compose(self) -> ComposeResult:
        with Vertical(classes="card"):
            yield Static("Drawing your workflow", classes="heading", id="generating-title")
            yield Static(self.request, classes="quiet", id="generating-request")
            yield LoadingIndicator()
            yield Static(self._progress(), classes="quiet", id="elapsed")
            yield Static("", id="failure")
            with Horizontal(classes="keys"):
                yield Key("try again", "enter", "screen.retry", id="retry")
                yield Key("cancel", "esc", "screen.close", id="close")

    def _progress(self) -> str:
        model = f" · {self.model_label}" if self.model_label != "" else ""
        return f"{self.seconds}s{model}"

    def on_mount(self) -> None:
        self.query_one("#retry").display = False
        self.query_one("#failure").display = False
        self.timer = self.set_interval(1, self._tick)

    def _tick(self) -> None:
        self.seconds += 1
        self.query_one("#elapsed", Static).update(self._progress())

    def show_failure(self, reason: str) -> None:
        self.failed = True
        if self.timer is not None:
            self.timer.stop()
        self.query_one("#generating-title", Static).update("The AI could not draw a workflow")
        self.query_one(LoadingIndicator).display = False
        self.query_one("#elapsed").display = False
        failure = self.query_one("#failure", Static)
        failure.update(reason)
        failure.display = True
        self.query_one("#retry").display = True

    def action_retry(self) -> None:
        if self.failed is True:
            self.dismiss("retry")

    def action_close(self) -> None:
        self.dismiss(None)


class StepForm(ModalScreen[DraftStep | None]):
    BINDINGS = [Binding("escape", "close", "Cancel")]

    def __init__(self, step: DraftStep, earlier_names: list[str], skill_names: list[str] | None = None) -> None:
        super().__init__()
        self.step = step
        self.earlier_names = earlier_names
        self.skill_names = skill_names or []

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="card"):
            yield Static(f"{KIND_LABELS[self.step.kind]} step", classes="heading")
            yield Static(KIND_HINTS[self.step.kind], classes="quiet")
            yield Static("name", classes="field")
            yield Input(value=self.step.name, id="step-name")
            yield Static("what it does, in a sentence", classes="field")
            yield Input(value=self.step.description, id="step-description")
            if self.step.kind == "agent":
                yield Static("instructions for the agent", classes="field")
                yield TextArea(self.step.prompt, id="step-prompt", tab_behavior="focus")
                yield Static("what it must return, one per line:  name (type): what it is", classes="field")
                yield TextArea(returns_as_text(self.step.returns), id="returns", tab_behavior="focus")
                found = f"Found here: {', '.join(self.skill_names)}" if len(self.skill_names) > 0 else "None found here yet"
                yield Static(f"skills, separated by commas. With a skill the agent runs commands and calls APIs on this machine. {found}", classes="field")
                yield Input(value=", ".join(self.step.skills), id="step-skills")
            if self.step.kind == "files":
                yield Static("file types to accept, separated by commas, such as .xpt, .csv. Leave empty for any", classes="field")
                yield Input(value=", ".join(self.step.accepted), id="step-accepted")
            if self.step.kind == "script":
                yield Static("python script, must write result.json into FORCE_OUTPUT_DIR", classes="field")
                yield TextArea(self.step.script or STARTER_SCRIPT, id="step-script", tab_behavior="focus")
            if self.step.kind == "review" and len(self.earlier_names) > 0:
                chosen = self.step.send_back_to if self.step.send_back_to in self.earlier_names else self.earlier_names[-1]
                yield Static("when sent back, which step redoes its work?", classes="field")
                yield Select([(name, name) for name in self.earlier_names], value=chosen, allow_blank=False, id="step-back")
            if self.step.kind == "review":
                yield Static("after approval, go to (leave empty for the next step):  -> step name", classes="field")
            else:
                yield Static("where next (leave empty for the next step). One condition at most:  output.grade >= 3 -> step name   then   otherwise -> step name", classes="field")
            yield TextArea(routes_as_text(self.step.routes), id="routes", tab_behavior="focus")
            with Horizontal(classes="keys"):
                yield Key("save", "ctrl+s", "screen.submit", id="submit")
                yield Key("cancel", "esc", "screen.close", id="close")

    def on_mount(self) -> None:
        self.query_one("#step-name", Input).focus()

    def action_close(self) -> None:
        self.dismiss(None)

    def action_submit(self) -> None:
        name = self.query_one("#step-name", Input).value.strip()
        if name == "":
            self.app.notify("The step needs a name.", severity="error")
            return
        updated = self.step.model_copy(
            update={"name": name, "description": self.query_one("#step-description", Input).value.strip()}
        )
        if self.step.kind == "agent":
            updated.prompt = self.query_one("#step-prompt", TextArea).text.strip()
            updated.returns = returns_from_text(self.query_one("#returns", TextArea).text)
            updated.skills = [name.strip() for name in self.query_one("#step-skills", Input).value.split(",") if name.strip() != ""]
        if self.step.kind == "files":
            typed = [kind.strip().lower() for kind in self.query_one("#step-accepted", Input).value.split(",") if kind.strip() != ""]
            updated.accepted = [kind if kind.startswith(".") else f".{kind}" for kind in typed]
        if self.step.kind == "script":
            updated.script = self.query_one("#step-script", TextArea).text
        if self.step.kind == "review" and len(self.earlier_names) > 0:
            updated.send_back_to = str(self.query_one("#step-back", Select).value)
        updated.routes = routes_from_text(self.query_one("#routes", TextArea).text)
        if sum(1 for route in updated.routes if route.when != "") > MAX_CONDITIONS:
            self.app.notify("A step can fork two ways at most: one condition, and otherwise. Put a second decision on a later step.", severity="error", timeout=8)
            return
        self.dismiss(updated)
