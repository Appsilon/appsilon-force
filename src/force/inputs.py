from __future__ import annotations

import json
from typing import Any

import typer
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Select, Static, Switch, TextArea

from force.definition import InputField
from force.ui import Key, ScreenApp, brand

LONG_TEXT_TYPES = {"textarea", "object"}
TRUE_WORDS = {"true", "yes", "y", "1", "on"}


class InputError(Exception):
    pass


def coerce(field: InputField, raw: Any) -> Any:
    if not isinstance(raw, str):
        return raw
    text = raw.strip()
    if field.type == "number":
        try:
            return float(text) if "." in text else int(text)
        except ValueError as error:
            raise InputError(f"'{field.name}' must be a number, got '{text}'") from error
    if field.type == "boolean":
        return text.lower() in TRUE_WORDS
    if field.type == "object":
        try:
            return json.loads(text)
        except json.JSONDecodeError as error:
            raise InputError(f"'{field.name}' must be JSON, got '{text[:40]}'") from error
    if len(field.options) > 0 and text not in field.options:
        raise InputError(f"'{field.name}' must be one of: {', '.join(field.options)}")
    return text


def from_arguments(fields: list[InputField], values: list[str]) -> dict[str, str]:
    if len(values) == 0:
        return {}
    if len(fields) == 0:
        return {"args": values}  # type: ignore[dict-item]
    assigned: dict[str, str] = {}
    for position, field in enumerate(fields):
        if position >= len(values):
            break
        is_last_field = position == len(fields) - 1
        assigned[field.name] = " ".join(values[position:]) if is_last_field else values[position]
    return assigned


def from_assignments(assignments: list[str]) -> dict[str, str]:
    assigned: dict[str, str] = {}
    for assignment in assignments:
        name, separator, value = assignment.partition("=")
        if separator == "" or name.strip() == "":
            raise InputError(f"'{assignment}' is not in the form name=value")
        assigned[name.strip()] = value
    return assigned


def missing_required(fields: list[InputField], values: dict[str, Any]) -> list[InputField]:
    return [field for field in fields if field.required is True and str(values.get(field.name, "")).strip() == ""]


def ask_plainly(fields: list[InputField], values: dict[str, Any]) -> dict[str, Any]:
    answers = dict(values)
    for field in fields:
        if field.name in answers:
            continue
        typer.echo(f"\n{field.name}: {field.description}" if field.description != "" else f"\n{field.name}")
        if len(field.options) > 0:
            typer.echo(f"  one of: {', '.join(field.options)}")
        answer = typer.prompt(field.name, default="" if field.required is False else None, show_default=False)
        if str(answer).strip() != "":
            answers[field.name] = answer
    return answers


class InputsScreen(ModalScreen[dict[str, Any] | None]):
    BINDINGS = [
        Binding("ctrl+s", "start", "Start the run", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    def __init__(self, workflow_title: str, fields: list[InputField], values: dict[str, Any]) -> None:
        super().__init__()
        self.workflow_title = workflow_title
        self.fields = fields
        self.values = values

    def compose(self) -> ComposeResult:
        with VerticalScroll(classes="card"):
            yield brand("run")
            yield Static(self.workflow_title, classes="heading")
            yield Static("What should this run work on?", classes="quiet")
            for position, field in enumerate(self.fields):
                current = self.values.get(field.name, "")
                needed = "" if field.required is False else ", needed"
                detail = f"  {field.description}" if field.description != "" else ""
                yield Static(f"{field.name}{needed}{detail}", classes="field")
                widget_id = f"field-{position}"
                if len(field.options) > 0:
                    chosen = current if current in field.options else field.options[0]
                    yield Select([(option, option) for option in field.options], value=chosen, allow_blank=False, id=widget_id)
                elif field.type == "boolean":
                    yield Switch(value=str(current).lower() in TRUE_WORDS, id=widget_id)
                elif field.type in LONG_TEXT_TYPES:
                    yield TextArea(str(current), id=widget_id, tab_behavior="focus")
                else:
                    yield Input(value=str(current), id=widget_id)
            with Horizontal(classes="keys"):
                yield Key("start the run", "ctrl+s", "screen.start", id="start")
                yield Key("cancel", "esc", "screen.cancel", id="cancel")

    def on_input_submitted(self) -> None:
        self.action_start()

    def _read(self, position: int) -> Any:
        widget = self.query_one(f"#field-{position}")
        if isinstance(widget, TextArea):
            return widget.text
        return widget.value  # type: ignore[attr-defined]

    def action_start(self) -> None:
        answers = {field.name: self._read(position) for position, field in enumerate(self.fields)}
        missing = missing_required(self.fields, answers)
        if len(missing) > 0:
            self.app.notify(f"Still needed: {', '.join(field.name for field in missing)}", severity="error")
            return
        self.dismiss({name: value for name, value in answers.items() if str(value).strip() != ""})

    def action_cancel(self) -> None:
        self.dismiss(None)


def InputsApp(workflow_title: str, fields: list[InputField], values: dict[str, Any], theme_name: str) -> ScreenApp[Any]:
    return ScreenApp(InputsScreen(workflow_title, fields, values), theme_name)


def collect(
    workflow_title: str,
    fields: list[InputField],
    provided: dict[str, Any],
    interactive: bool,
    plain: bool,
    theme_name: str,
) -> dict[str, Any] | None:
    values = dict(provided)
    wants_asking = any(field.name not in values for field in fields)
    if len(fields) > 0 and wants_asking and interactive is True:
        if plain is True:
            values = ask_plainly(fields, values)
        else:
            answered = InputsApp(workflow_title, fields, values, theme_name).run()
            if answered is None:
                return None
            values = {**values, **answered}
    missing = missing_required(fields, values)
    if len(missing) > 0:
        names = ", ".join(field.name for field in missing)
        raise InputError(
            f"This workflow needs: {names}. Give them after the file name, with --set name=value, or in an --input file."
        )
    by_name = {field.name: field for field in fields}
    return {name: coerce(by_name[name], value) if name in by_name else value for name, value in values.items()}
