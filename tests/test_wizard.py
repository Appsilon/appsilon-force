from __future__ import annotations

from pathlib import Path

import pytest
import typer
from rich.console import Console

from force import config, wizard


@pytest.fixture()
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture()
def skip_key_question(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wizard, "_ask_for_key", lambda provider: None)


def test_a_missing_key_is_asked_for_and_saved(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    answers = iter(["4", "1", "typed-test-value"])
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(wizard, "list_models", lambda provider_key: ["openrouter/some/model"])

    assert wizard._ask_model("") == "openrouter/some/model"
    assert config.load_credentials() == {"OPENROUTER_API_KEY": "typed-test-value"}
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)


def test_first_run_collects_every_setting(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["Ada Lovelace", "0"])
    confirmations = iter([False, True])
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(typer, "confirm", lambda *args, **kwargs: next(confirmations))

    result = wizard.run_setup(Console(quiet=True), {})

    assert result["setup_complete"] is True
    assert result["app_version"] == config.get_app_version()
    assert result["settings"] == {"reviewer_name": "Ada Lovelace", "theme": "light", "model": "", "open_report": True}


def test_model_is_picked_by_provider_then_model_number(monkeypatch: pytest.MonkeyPatch, skip_key_question: None) -> None:
    answers = iter(["9", "1", "more", "3"])
    listed = [f"anthropic/model-{position}" for position in range(1, 15)]
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(wizard, "list_models", lambda provider_key: listed)

    assert wizard._ask_model("") == "anthropic/model-3"


def test_model_can_be_typed_by_name(monkeypatch: pytest.MonkeyPatch) -> None:
    answers = iter(["5", "llama3.2"])
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(wizard, "list_models", lambda provider_key: [])

    assert wizard._ask_model("") == "ollama/llama3.2"


def test_typing_a_word_searches_the_list(monkeypatch: pytest.MonkeyPatch, skip_key_question: None) -> None:
    answers = iter(["4", "claude", "2"])
    listed = ["openrouter/openai/gpt-a", "openrouter/anthropic/claude-a", "openrouter/anthropic/claude-b"]
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(wizard, "list_models", lambda provider_key: listed)

    assert wizard._ask_model("") == "openrouter/anthropic/claude-b"


def test_an_unlisted_name_needs_confirming(monkeypatch: pytest.MonkeyPatch, skip_key_question: None) -> None:
    answers = iter(["1", "brand-new-model"])
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: next(answers))
    monkeypatch.setattr(typer, "confirm", lambda *args, **kwargs: True)
    monkeypatch.setattr(wizard, "list_models", lambda provider_key: ["anthropic/known-model"])

    assert wizard._ask_model("") == "anthropic/brand-new-model"


def test_choosing_zero_keeps_the_current_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typer, "prompt", lambda *args, **kwargs: "0")

    assert wizard._ask_model("openai/some-model") == "openai/some-model"


def test_upgrade_keeps_settings_and_asks_only_for_new_ones(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    old = {"app_version": "0.0.1", "setup_complete": True, "settings": {"reviewer_name": "Ada", "theme": "light", "model": ""}}
    config.save_config(old)
    asked: list[str] = []

    def confirm(question: str, **kwargs: object) -> bool:
        asked.append(question)
        return False

    def unexpected_prompt(*args: object, **kwargs: object) -> str:
        raise AssertionError("an existing setting was asked for again")

    monkeypatch.setattr(typer, "confirm", confirm)
    monkeypatch.setattr(typer, "prompt", unexpected_prompt)

    result = wizard.run_upgrade(Console(quiet=True), old, "0.0.1")

    assert len(asked) == 1
    assert result["app_version"] == config.get_app_version()
    assert result["settings"] == {"reviewer_name": "Ada", "theme": "light", "model": "", "open_report": False}
    assert config.get_backup_path().exists()
    assert config.upgraded_from(result) is None
