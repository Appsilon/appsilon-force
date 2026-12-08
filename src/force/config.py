from __future__ import annotations

import getpass
import json
import os
import subprocess
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

PACKAGE_NAME = "appsilon-force"

DEFAULT_SETTINGS: dict[str, Any] = {
    "reviewer_name": "",
    "theme": "light",
    "model": "",
    "open_report": True,
    "directory": "~/Force",
}


def get_app_version() -> str:
    try:
        return version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "0.0.0"


def get_config_dir() -> Path:
    env_dir = os.environ.get("FORCE_CONFIG_DIR", "")
    if env_dir != "":
        return Path(env_dir).expanduser().resolve()
    xdg_config = os.environ.get("XDG_CONFIG_HOME", "")
    if xdg_config != "":
        return Path(xdg_config) / "force"
    return Path.home() / ".config" / "force"


def get_config_path() -> Path:
    return get_config_dir() / "settings.json"


def get_credentials_path() -> Path:
    return get_config_dir() / "credentials.json"


def load_credentials() -> dict[str, str]:
    credentials_path = get_credentials_path()
    if not credentials_path.exists():
        return {}
    try:
        stored = json.loads(credentials_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return {name: value for name, value in stored.items() if isinstance(value, str)} if isinstance(stored, dict) else {}


def save_credential(env_var: str, value: str) -> Path:
    credentials_path = get_credentials_path()
    credentials_path.parent.mkdir(parents=True, exist_ok=True)
    credentials = {**load_credentials(), env_var: value}
    credentials_path.touch(mode=0o600, exist_ok=True)
    credentials_path.chmod(0o600)
    credentials_path.write_text(json.dumps(credentials, indent=2) + "\n", encoding="utf-8")
    return credentials_path


def apply_credentials() -> list[str]:
    applied: list[str] = []
    for env_var, value in load_credentials().items():
        if os.environ.get(env_var, "") == "":
            os.environ[env_var] = value
            applied.append(env_var)
    return applied


def load_config() -> dict[str, Any]:
    config_path = get_config_path()
    if not config_path.exists():
        return {}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return {}
    return config if isinstance(config, dict) else {}


def save_config(config: dict[str, Any]) -> None:
    config_path = get_config_path()
    config_path.parent.mkdir(parents=True, exist_ok=True)
    config_path.write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")


def needs_setup(config: dict[str, Any]) -> bool:
    return config.get("setup_complete") is not True


def get_settings(config: dict[str, Any]) -> dict[str, Any]:
    return {**DEFAULT_SETTINGS, **config.get("settings", {})}


def get_directory(settings: dict[str, Any]) -> Path:
    """The folder workflows and their runs are kept in, unless a command is told to use another."""
    return Path(str(settings.get("directory") or DEFAULT_SETTINGS["directory"])).expanduser().resolve()


def get_folders(config: dict[str, Any]) -> dict[str, Path]:
    """Every folder Force keeps workflows in, by name: your Force folder first, then the others you have used with --dir."""
    main = get_directory(get_settings(config))
    others = {str(name): Path(str(place)).expanduser().resolve() for name, place in dict(config.get("folders", {})).items()}
    return {main.name: main, **{name: place for name, place in others.items() if place != main}}


def remember_folder(folder: Path) -> None:
    """Add a folder to the map in the settings file, under its own name, so its workflows are listed from then on."""
    config = load_config()
    known = get_folders(config)
    if folder in known.values():
        return
    name, number = folder.name or "folder", 2
    while name in known:
        name, number = f"{folder.name}-{number}", number + 1
    save_config({**config, "folders": {**dict(config.get("folders", {})), name: str(folder)}})


def forget_folder(name: str) -> bool:
    config = load_config()
    kept = {known: place for known, place in dict(config.get("folders", {})).items() if known != name}
    if len(kept) == len(dict(config.get("folders", {}))):
        return False
    save_config({**config, "folders": kept})
    return True


def folder_of(path: Path, folders: dict[str, Path], fallback: Path) -> Path:
    """The known folder a workflow sits in, so its runs are kept beside it."""
    inside = [place for place in folders.values() if place in path.resolve().parents]
    return max(inside, key=lambda place: len(place.parts)) if len(inside) > 0 else fallback


def default_reviewer_name() -> str:
    try:
        git_name = subprocess.run(
            ["git", "config", "user.name"], capture_output=True, text=True, check=False
        ).stdout.strip()
    except OSError:
        git_name = ""
    return git_name if git_name != "" else getpass.getuser()


def reviewer_name(settings: dict[str, Any]) -> str:
    configured = str(settings.get("reviewer_name", "")).strip()
    return configured if configured != "" else default_reviewer_name()
