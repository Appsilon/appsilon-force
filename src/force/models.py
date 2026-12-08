from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass

ENDPOINTS = {
    "openrouter": "https://openrouter.ai/api/v1",
    "openai": "https://api.openai.com/v1",
    "anthropic": "https://api.anthropic.com/v1",
    "gemini": "https://generativelanguage.googleapis.com/v1beta/openai",
    "ollama": "http://localhost:11434/v1",
}
FETCH_TIMEOUT_SECONDS = 6

DATED_SNAPSHOT = re.compile(r"-(\d{8}|\d{4}-\d{2}-\d{2}|\d{2}-\d{4})$")
NOT_FOR_TEXT_STEPS = (
    "audio", "computer-use", "container", "deep-research", "embedding", "exp", "genie", "image",
    "learnlm", "lyria", "realtime", "robotics", "search", "tts",
)


@dataclass(frozen=True)
class Provider:
    key: str
    label: str
    env_var: str | None

    def has_key(self) -> bool:
        return self.env_var is None or os.environ.get(self.env_var, "") != ""


PROVIDERS = [
    Provider("anthropic", "Anthropic", "ANTHROPIC_API_KEY"),
    Provider("openai", "OpenAI", "OPENAI_API_KEY"),
    Provider("gemini", "Google Gemini", "GEMINI_API_KEY"),
    Provider("openrouter", "OpenRouter", "OPENROUTER_API_KEY"),
    Provider("ollama", "Ollama (runs on this machine)", None),
]


MODEL_KEYS = {provider.key: provider.env_var for provider in PROVIDERS if provider.env_var is not None}
MODEL_SETTINGS = {*MODEL_KEYS.values(), "ANTHROPIC_BASE_URL"}


def full_model_name(provider_key: str, model: str) -> str:
    return model if model.startswith(f"{provider_key}/") else f"{provider_key}/{model}"


def is_suitable(model: str) -> bool:
    if DATED_SNAPSHOT.search(model) is not None:
        return False
    return not any(marker in model for marker in NOT_FOR_TEXT_STEPS)


def sort_newest_first(models: list[str]) -> list[str]:
    def version_key(model: str) -> list[tuple[int, int | str]]:
        return [(1, int(part)) if part.isdigit() else (0, part) for part in re.split(r"[-/.]", model)]

    by_version = sorted(models, key=version_key, reverse=True)
    return sorted(by_version, key=lambda model: not model.endswith("latest"))


def list_models(provider_key: str, typed_key: str = "") -> list[str]:
    """The provider's own list of models, newest first, or nothing when it cannot be reached or wants a key it was not given."""
    key = typed_key or os.environ.get(MODEL_KEYS.get(provider_key, ""), "")
    headers = {"Authorization": f"Bearer {key}"} if key != "" else {}
    if provider_key == "anthropic":
        headers = {"x-api-key": key, "anthropic-version": "2023-06-01"}
    try:
        request = urllib.request.Request(f"{ENDPOINTS.get(provider_key, '')}/models", headers=headers)
        with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
            catalogue = json.loads(response.read().decode("utf-8")).get("data", [])
    except (OSError, ValueError):
        return []
    newest_first = sorted(catalogue, key=lambda entry: str(entry.get("created", entry.get("created_at", ""))), reverse=True)
    names = [str(entry["id"]).removeprefix("models/") for entry in newest_first if "id" in entry]
    return [full_model_name(provider_key, name) for name in names if is_suitable(name) and not name.endswith(":batch")]
