from __future__ import annotations

import os
from typing import Any

import typer
from rich.console import Console

from force.brand import GREEN, print_banner
from force.config import (
    DEFAULT_SETTINGS,
    backup_config,
    default_reviewer_name,
    get_app_version,
    get_config_path,
    get_settings,
    missing_settings,
    save_credential,
)
from force.models import PROVIDERS, Provider, full_model_name, list_models

FIRST_PAGE = 10

SETTING_NOTES = {
    "reviewer_name": "the name recorded against your review decisions",
    "theme": "the look of the review screen",
    "model": "a model to use for every agent step",
    "open_report": "whether the audit report opens when a run finishes",
}


def _pick_number(question: str, highest: int, default: int) -> int:
    while True:
        answer = typer.prompt(question, default=str(default)).strip()
        if answer.isdigit() and 0 <= int(answer) <= highest:
            return int(answer)
        typer.echo(f"  Enter a number from 0 to {highest}.")


def _pick_model(provider: Provider) -> str:
    typer.echo(f"\nLoading {provider.label} models...")
    available = list_models(provider.key)
    if len(available) == 0:
        typer.echo(f"No list is available for {provider.label}. Type the model's name as {provider.label} gives it.")
        typed = typer.prompt("Model name").strip()
        return full_model_name(provider.key, typed)

    shown = available[:FIRST_PAGE]
    while True:
        typer.echo(f"\n{provider.label} models ({len(shown)} of {len(available)}):")
        for position, model in enumerate(shown, start=1):
            typer.echo(f"  {position:>3}. {model}")
        typer.echo('  Type a number to pick, a word to search (for example "claude"), or "more" for the full list.')
        answer = typer.prompt("Model", default="1").strip()
        if answer.lower() == "more":
            shown = available
            continue
        if answer.isdigit():
            if 1 <= int(answer) <= len(shown):
                return shown[int(answer) - 1]
            typer.echo(f"  Enter a number from 1 to {len(shown)}.")
            continue
        if answer == "":
            continue
        typed_name = full_model_name(provider.key, answer)
        if typed_name in available:
            return typed_name
        matches = [model for model in available if answer.lower() in model.lower()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            shown = matches
            continue
        if typer.confirm(f"  No listed model matches. Use {typed_name} as typed?", default=False) is True:
            return typed_name


def _ask_model(current: str) -> str:
    typer.echo("\nWhich model should agent steps use?")
    keep_label = f"Keep the current choice ({current})" if current != "" else "Use the model each workflow names"
    typer.echo(f"   0. {keep_label}")
    for position, provider in enumerate(PROVIDERS, start=1):
        if provider.env_var is None:
            status = "no key needed"
        elif provider.has_key():
            status = "key found"
        else:
            status = f"no key yet, needs {provider.env_var}"
        typer.echo(f"  {position:>2}. {provider.label:<32} {status}")
    choice = _pick_number("Provider", len(PROVIDERS), 0)
    if choice == 0:
        return current

    provider = PROVIDERS[choice - 1]
    model = _pick_model(provider)
    typer.echo(f"  Agent steps will use {model}.")
    if provider.env_var is not None and not provider.has_key():
        _ask_for_key(provider)
    return model


def _ask_for_key(provider: Provider) -> None:
    typer.echo(f"\n{provider.label} needs an API key. What you type is hidden.")
    key = typer.prompt(
        f"{provider.label} API key (press Enter to skip)", default="", show_default=False, hide_input=True
    ).strip()
    if key == "":
        typer.echo(
            f"  Skipped. Until {provider.env_var} is set, agent steps use the example's prepared output, "
            "and the run log and report say so."
        )
        return
    credentials_path = save_credential(str(provider.env_var), key)
    os.environ[str(provider.env_var)] = key
    typer.echo(f"  Saved to {credentials_path}, readable only by you.")


def _ask(name: str, current: dict[str, Any]) -> Any:
    if name == "reviewer_name":
        suggested = str(current.get(name, "")) or default_reviewer_name()
        typer.echo("\nYour name goes on every review decision in the audit trail.")
        return typer.prompt("Your name", default=suggested).strip()
    if name == "theme":
        typer.echo("")
        use_dark = typer.confirm("Use the dark theme? (Light is the default.)", default=current.get(name, "light") == "dark")
        return "dark" if use_dark is True else "light"
    if name == "model":
        return _ask_model(str(current.get(name, "")))
    if name == "open_report":
        typer.echo("")
        return typer.confirm("Open the audit report in your browser after each run?", default=bool(current.get(name, True)))
    return DEFAULT_SETTINGS[name]


def _finish(config: dict[str, Any], settings: dict[str, Any]) -> dict[str, Any]:
    return {**config, "app_version": get_app_version(), "setup_complete": True, "settings": settings}


def run_setup(console: Console, config: dict[str, Any]) -> dict[str, Any]:
    print_banner(console, get_app_version())
    returning = config.get("setup_complete") is True
    console.print("[bold]Welcome back.[/bold]" if returning else "[bold]Welcome. Let's set things up.[/bold]")
    current = get_settings(config)
    settings = {name: _ask(name, current) for name in DEFAULT_SETTINGS}
    console.print(f"\n[bold {GREEN}]Setup complete.[/bold {GREEN}] Saved to {get_config_path()}")
    console.print("Change any of this later with [bold]force setup[/bold].\n")
    return _finish(config, settings)


def run_upgrade(console: Console, config: dict[str, Any], previous_version: str) -> dict[str, Any]:
    console.print(f"\n[bold {GREEN}]Hello from Force {get_app_version()}.[/bold {GREEN}]")
    console.print(f"You were on {previous_version}. Your settings were kept.")
    settings = get_settings(config)
    new_settings = missing_settings(config)
    if len(new_settings) > 0:
        backup_path = backup_config()
        if backup_path is not None:
            console.print(f"A backup of your old settings is at {backup_path}.")
        console.print("This version adds:")
        for name in new_settings:
            console.print(f"  - {SETTING_NOTES.get(name, name)}")
        for name in new_settings:
            settings[name] = _ask(name, settings)
    console.print()
    return _finish(config, settings)
