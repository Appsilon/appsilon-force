from __future__ import annotations

import json
import sys
from typing import Any

import typer
from textual import events
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import Input, Markdown, Static

from force.definition import Step
from force.ui import ForceApp, Key, brand

RESERVED_KEYS = {"c", "q"}


def verdict_keys(step: Step) -> dict[str, str]:
    keys: dict[str, str] = {}
    for verdict_name, verdict in step.verdicts.items():
        letters = [letter for letter in (verdict.label or verdict_name).lower() if letter.isalpha()]
        free = [letter for letter in letters if letter not in keys and letter not in RESERVED_KEYS]
        keys[free[0] if len(free) > 0 else str(len(keys) + 1)] = verdict_name
    return keys


def _as_markdown(payload: dict[str, Any]) -> str:
    sections: list[str] = []
    for key, value in payload.items():
        if isinstance(value, str):
            body = value
        elif isinstance(value, list) and all(isinstance(item, str) for item in value):
            body = "\n".join(f"- {item}" for item in value)
        else:
            body = f"```json\n{json.dumps(value, indent=2)}\n```"
        sections.append(f"## {key}\n\n{body}")
    return "\n\n".join(sections) if len(sections) > 0 else "_Nothing to review._"


class ReviewApp(ForceApp[tuple[str, str]]):
    def __init__(self, step: Step, payload: dict[str, Any], theme_name: str = "light") -> None:
        super().__init__(theme_name)
        self.step = step
        self.payload = payload
        self.keys = verdict_keys(step)

    def compose(self) -> ComposeResult:
        with Horizontal(id="shell"):
            with Vertical(id="centre"):
                yield brand("review")
                yield Static(self.step.name, classes="heading")
                if self.step.description != "":
                    yield Static(self.step.description, classes="quiet")
                with VerticalScroll(classes="body", id="payload"):
                    yield Markdown(_as_markdown(self.payload))
            with Vertical(classes="side", id="right"):
                yield Static("your decision", classes="quiet")
                with Vertical(id="actions"):
                    for key, verdict_name in self.keys.items():
                        label = (self.step.verdicts[verdict_name].label or verdict_name).lower()
                        yield Key(label, key, f"app.decide('{verdict_name}')", id=f"verdict-{verdict_name}")
                    yield Key("comment", "c", "app.comment")
                yield Input(placeholder="comment", id="comment")
        yield Static("tab next panel · esc leaves the comment · q quit without deciding", id="footer")

    def on_mount(self) -> None:
        self.query_one("#payload").focus()

    def on_key(self, event: events.Key) -> None:
        if isinstance(self.focused, Input):
            if event.key == "escape":
                self.query_one("#payload").focus()
            return
        if event.key in self.keys:
            self.action_decide(self.keys[event.key])
        elif event.key == "c":
            self.action_comment()
        elif event.key == "q":
            self.exit(None)

    def action_comment(self) -> None:
        self.query_one("#comment", Input).focus()

    def action_decide(self, verdict_name: str) -> None:
        comment = self.query_one("#comment", Input).value.strip()
        if self.step.verdicts[verdict_name].requiresComment is True and comment == "":
            self.notify("Write a comment first, then press Esc and choose again.", severity="error")
            self.action_comment()
            return
        self.exit((verdict_name, comment))


def _ask_plainly(step: Step, payload: dict[str, Any]) -> tuple[str, str]:
    typer.echo(f"\nReview: {step.name}\n")
    typer.echo(_as_markdown(payload))
    choices = list(step.verdicts.keys())
    verdict_name = ""
    while verdict_name not in choices:
        verdict_name = typer.prompt(f"\nDecision ({' / '.join(choices)})").strip().lower()
    comment = ""
    if step.verdicts[verdict_name].requiresComment is True:
        while comment == "":
            comment = typer.prompt("Comment").strip()
    return verdict_name, comment


def ask_for_verdict(step: Step, payload: dict[str, Any], plain: bool, theme_name: str) -> tuple[str, str]:
    if plain is True or not sys.stdin.isatty() or not sys.stdout.isatty():
        return _ask_plainly(step, payload)
    outcome = ReviewApp(step, payload, theme_name).run()
    if outcome is None:
        raise KeyboardInterrupt
    return outcome
