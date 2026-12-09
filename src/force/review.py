from __future__ import annotations

import json
from typing import Any

import typer

from force.definition import Step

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


def ask_for_verdict(step: Step, payload: dict[str, Any]) -> tuple[str, str]:
    typer.echo(f"\nReview: {step.name}\n")
    typer.echo(_as_markdown(payload))
    choices = list(step.verdicts.keys())
    verdict_name = ""
    while verdict_name not in choices:
        typed = typer.prompt(f"\nDecision ({' / '.join(choices)})").strip().lower()
        verdict_name = next((choice for choice in choices if choice.lower() == typed), "")
    comment = ""
    if step.verdicts[verdict_name].requiresComment is True:
        while comment == "":
            comment = typer.prompt("Comment").strip()
    return verdict_name, comment
