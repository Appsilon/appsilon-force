from __future__ import annotations

import json
import os
import re
import urllib.request
from dataclasses import dataclass
from typing import Any

OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OLLAMA_TAGS_URL = "http://localhost:11434/api/tags"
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


def _fetch_json(url: str) -> dict[str, Any]:
    request = urllib.request.Request(url, headers={"User-Agent": "force-cli"})
    with urllib.request.urlopen(request, timeout=FETCH_TIMEOUT_SECONDS) as response:
        return json.loads(response.read().decode("utf-8"))


def _openrouter_models() -> list[str]:
    catalogue = _fetch_json(OPENROUTER_MODELS_URL).get("data", [])
    newest_first = sorted(catalogue, key=lambda entry: entry.get("created", 0), reverse=True)
    return [
        full_model_name("openrouter", entry["id"])
        for entry in newest_first
        if "id" in entry and not entry["id"].endswith(":batch")
    ]


def _ollama_models() -> list[str]:
    installed = _fetch_json(OLLAMA_TAGS_URL).get("models", [])
    return [full_model_name("ollama", entry["name"]) for entry in installed if "name" in entry]


LIVE_CATALOGUES = {"openrouter": _openrouter_models, "ollama": _ollama_models}


def list_models(provider_key: str) -> list[str]:
    live_catalogue = LIVE_CATALOGUES.get(provider_key)
    if live_catalogue is not None:
        try:
            live_models = live_catalogue()
        except (OSError, ValueError):
            live_models = []
        if len(live_models) > 0:
            return live_models

    import litellm

    known = litellm.models_by_provider.get(provider_key, [])
    chat_models = {
        full_model_name(provider_key, model)
        for model in known
        if litellm.model_cost.get(model, {}).get("mode") == "chat" and is_suitable(model)
    }
    return sort_newest_first(list(chat_models))
