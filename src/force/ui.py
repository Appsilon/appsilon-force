from __future__ import annotations

from typing import Generic, TypeVar

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.message import Message
from textual.screen import Screen
from textual.widgets import Static

from force.brand import GREEN, MARK
from force.themes import CSS, THEMES

Result = TypeVar("Result")


class ForceApp(App[Result], Generic[Result]):
    CSS = CSS
    ENABLE_COMMAND_PALETTE = False

    def __init__(self, theme_name: str = "light") -> None:
        super().__init__()
        for theme in THEMES.values():
            self.register_theme(theme)
        self.theme = THEMES.get(theme_name, THEMES["light"]).name


class Key(Static):
    """A line of text that does something when clicked, with its keyboard key shown beside it."""

    def __init__(self, label: str, key: str, action: str, id: str | None = None) -> None:
        super().__init__(Text.assemble(label, (f" ({key})", "dim")), id=id, classes="key")
        self.action = action

    async def on_click(self) -> None:
        await self.run_action(self.action)


def brand(subtitle: str = "") -> Static:
    mark = Text.assemble((f"{MARK} force", f"bold {GREEN}"), (f"   {subtitle}", "dim"))
    return Static(mark, classes="brand")


class ScreenApp(ForceApp[Result], Generic[Result]):
    """Runs one screen as a whole app, for commands that open a single form."""

    def __init__(self, first_screen: Screen[Result], theme_name: str = "light") -> None:
        super().__init__(theme_name)
        self.first_screen = first_screen

    def on_mount(self) -> None:
        self.push_screen(self.first_screen, self.exit)


class PickerBody(Static):
    def on_click(self, event: events.Click) -> None:
        picker = self.parent
        if isinstance(picker, Picker):
            picker.pick_row(event.y, event.x)


class Picker(VerticalScroll):
    """A list with a blank row between items, whose chosen item is shown on a filled background."""

    BINDINGS = [
        Binding("up", "move(-1)", "Up", show=False),
        Binding("down", "move(1)", "Down", show=False),
        Binding("enter", "select", "Select", show=False),
    ]

    class Highlighted(Message):
        def __init__(self, picker: Picker) -> None:
            super().__init__()
            self.picker = picker

    class Selected(Highlighted):
        pass

    def __init__(self, id: str | None = None, classes: str | None = None) -> None:
        super().__init__(id=id, classes=classes)
        self.items: list[Text] = []
        self.enabled = True
        self.index: int | None = None
        self.rows: list[int | None] = []
        self.active = False

    def compose(self) -> ComposeResult:
        yield PickerBody("")

    def set_items(self, items: list[Text], enabled: bool = True, index: int | None = 0) -> None:
        self.items = items
        self.enabled = enabled
        self.choose(index)

    def choose(self, index: int | None) -> None:
        usable = self.enabled is True and len(self.items) > 0 and index is not None
        self.index = min(max(index or 0, 0), len(self.items) - 1) if usable else None
        self.redraw()

    def redraw(self) -> None:
        width = max(self.scrollable_content_region.width, 12)
        variables = self.app.current_theme.variables
        fill = variables.get("pick" if self.active else "pick-quiet", "#333333")
        drawn = Text()
        self.rows = []
        chosen_row = 0
        for position, item in enumerate(self.items):
            if position == self.index:
                chosen_row = len(self.rows)
            for row in self._block(item, width, fill if position == self.index else None):
                drawn.append_text(row)
                drawn.append("\n")
                self.rows.append(position)
        self.query_one(PickerBody).update(drawn)
        before = max((self.index or 0) - 1, 0)
        self.scroll_to(y=next((row for row, item in enumerate(self.rows) if item == before), 0), animate=False)

    def _block(self, item: Text, width: int, fill: str | None, side: int = 3) -> list[Text]:
        """One item as full-width rows, with a blank row above and below, filled when it is the chosen one."""
        rows = [Text("")]
        for logical in item.split("\n"):
            indent = len(logical.plain) - len(logical.plain.lstrip(" "))
            indent = indent if indent < width - 16 else 0
            for line in logical[indent:].wrap(self.app.console, width - 2 * side - indent):
                row = Text(" " * (side + indent))
                row.append_text(line)
                rows.append(row)
        rows.append(Text(""))
        for row in rows:
            row.pad_right(width - row.cell_len)
            if fill is not None:
                row.stylize(f"on {fill}")
        return rows

    def _item_at(self, row: int, column: int) -> int | None:
        return self.rows[row] if 0 <= row < len(self.rows) else None

    def on_resize(self) -> None:
        self.redraw()

    def on_focus(self) -> None:
        self.active = True
        if self.index is None and self.enabled is True and len(self.items) > 0:
            self.index = 0
            self.post_message(self.Highlighted(self))
        self.redraw()

    def on_blur(self) -> None:
        self.active = False
        self.redraw()

    def action_move(self, offset: int) -> None:
        if self.enabled is False or len(self.items) == 0:
            return
        target = 0 if self.index is None else min(max(self.index + offset, 0), len(self.items) - 1)
        if target != self.index:
            self.choose(target)
            self.post_message(self.Highlighted(self))

    def action_select(self) -> None:
        if self.index is not None:
            self.post_message(self.Selected(self))

    def pick_row(self, row: int, column: int = 0) -> None:
        item = self._item_at(row, column)
        if item is None or self.enabled is False:
            return
        self.focus()
        if item == self.index:
            self.post_message(self.Selected(self))
            return
        self.choose(item)
        self.post_message(self.Highlighted(self))
