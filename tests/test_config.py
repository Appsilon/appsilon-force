from __future__ import annotations

import json
import os
import sys
from pathlib import Path

import pytest

from force import config


@pytest.fixture()
def config_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("FORCE_CONFIG_DIR", str(tmp_path))
    return tmp_path


def test_config_dir_prefers_force_env(config_dir: Path) -> None:
    assert config.get_config_dir() == config_dir.resolve()


def test_config_dir_falls_back_to_xdg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("FORCE_CONFIG_DIR", raising=False)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    assert config.get_config_dir() == tmp_path / "force"


def test_missing_file_needs_setup(config_dir: Path) -> None:
    loaded = config.load_config()
    assert loaded == {}
    assert config.needs_setup(loaded) is True


def test_broken_file_is_treated_as_empty(config_dir: Path) -> None:
    (config_dir / "settings.json").write_text("{not json", encoding="utf-8")
    assert config.load_config() == {}


def test_save_then_load_round_trips(config_dir: Path) -> None:
    saved = {"app_version": config.get_app_version(), "setup_complete": True, "settings": {"theme": "light"}}
    config.save_config(saved)
    loaded = config.load_config()
    assert loaded == saved
    assert config.needs_setup(loaded) is False
    assert config.upgraded_from(loaded) is None


def test_older_version_is_detected(config_dir: Path) -> None:
    old = {"app_version": "0.0.1", "setup_complete": True, "settings": {"theme": "light"}}
    assert config.upgraded_from(old) == "0.0.1"


def test_new_settings_are_listed_and_defaults_fill_in(config_dir: Path) -> None:
    old = {"app_version": "0.0.1", "setup_complete": True, "settings": {"theme": "light"}}
    assert "open_report" in config.missing_settings(old)
    assert "theme" not in config.missing_settings(old)
    merged = config.get_settings(old)
    assert merged["theme"] == "light"
    assert merged["open_report"] is True


def test_backup_copies_the_settings_file(config_dir: Path) -> None:
    config.save_config({"setup_complete": True})
    backup_path = config.backup_config()
    assert backup_path is not None
    assert json.loads(backup_path.read_text(encoding="utf-8")) == {"setup_complete": True}


def test_saved_key_is_private_and_applied(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    credentials_path = config.save_credential("OPENROUTER_API_KEY", "test-value-one")

    if sys.platform != "win32":
        assert credentials_path.stat().st_mode & 0o777 == 0o600
    assert config.apply_credentials() == ["OPENROUTER_API_KEY"]
    assert os.environ["OPENROUTER_API_KEY"] == "test-value-one"


def test_environment_wins_over_a_saved_key(config_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "from-the-shell")
    config.save_credential("OPENROUTER_API_KEY", "from-the-file")

    assert config.apply_credentials() == []
    assert os.environ["OPENROUTER_API_KEY"] == "from-the-shell"


def test_reviewer_name_prefers_the_setting() -> None:
    assert config.reviewer_name({"reviewer_name": "  Ada Lovelace "}) == "Ada Lovelace"
