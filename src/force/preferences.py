from __future__ import annotations

from typing import Any

from textual import work
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Select, Static, Switch

from force.models import PROVIDERS, Provider, full_model_name, list_models
from force.themes import THEMES
from force.ui import Key, ScreenApp, brand

WORKFLOW_MODEL = "workflow"


def _provider_of(model: str) -> str:
    provider_key = model.split("/", 1)[0] if model != "" else WORKFLOW_MODEL
    return provider_key if any(provider.key == provider_key for provider in PROVIDERS) else WORKFLOW_MODEL


def _find_provider(provider_key: str) -> Provider | None:
    return next((provider for provider in PROVIDERS if provider.key == provider_key), None)


class PreferencesScreen(ModalScreen[dict[str, Any] | None]):
    BINDINGS = [
        Binding("ctrl+s", "save", "Save", priority=True),
        Binding("escape", "cancel", "Cancel", priority=True),
    ]

    def __init__(self, settings: dict[str, Any]) -> None:
        super().__init__()
        self.settings = dict(settings)
        self.loading_for: str | None = None
        self.models: list[str] = []

    def on_mount(self) -> None:
        self._show_provider(_provider_of(str(self.settings.get("model", ""))))

    def compose(self) -> ComposeResult:
        current_model = str(self.settings.get("model", ""))
        provider_options = [("The model each workflow names", WORKFLOW_MODEL)]
        provider_options.extend((provider.label, provider.key) for provider in PROVIDERS)

        with VerticalScroll(classes="card"):
            yield brand("preferences")
            yield Static("your name, recorded on every review decision", classes="field")
            yield Input(value=str(self.settings.get("reviewer_name", "")), id="reviewer-name")
            yield Static("folder your workflows and runs are kept in", classes="field")
            yield Input(value=str(self.settings.get("directory", "~/Force")), id="directory")
            yield Static("theme", classes="field")
            yield Select(
                [("Dark", "dark"), ("Light", "light")],
                value=str(self.settings.get("theme", "light")),
                allow_blank=False,
                id="theme",
            )
            yield Static("model provider for agent steps", classes="field")
            yield Select(provider_options, value=_provider_of(current_model), allow_blank=False, id="provider")
            yield Static("model", classes="field", id="model-label")
            yield Input(placeholder="type to narrow the list, such as claude, or type a model's full name", id="model-filter")
            yield Select([], prompt="Choose a provider first", id="model")
            yield Static("", classes="quiet", id="key-status")
            yield Input(placeholder="paste an API key (hidden), then press enter to list its models", password=True, id="api-key")
            with Horizontal(classes="switch-row"):
                yield Switch(value=bool(self.settings.get("open_report", True)), id="open-report")
                yield Static("open the audit report in the browser after each run")
            with Horizontal(classes="keys"):
                yield Key("save", "ctrl+s", "screen.save", id="save")
                yield Key("cancel", "esc", "screen.cancel", id="cancel")

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "theme" and isinstance(event.value, str):
            self.app.theme = THEMES[event.value].name
        if event.select.id == "provider" and isinstance(event.value, str):
            self._show_provider(event.value)

    def _show_provider(self, provider_key: str) -> None:
        provider = _find_provider(provider_key)
        model_select = self.query_one("#model", Select)
        key_status = self.query_one("#key-status", Static)
        key_input = self.query_one("#api-key", Input)
        uses_provider = provider is not None
        self.query_one("#model-label", Static).display = uses_provider
        model_select.display = uses_provider
        self.query_one("#model-filter").display = uses_provider
        key_status.display = uses_provider
        key_input.display = uses_provider and provider.env_var is not None and not provider.has_key()
        if provider is None:
            return
        if provider.env_var is None:
            key_status.update("No API key needed.")
        elif provider.has_key():
            key_status.update(f"API key found ({provider.env_var}).")
        else:
            key_status.update("No API key yet. Without one, agent steps use prepared outputs.")
        model_select.set_options([])
        model_select.prompt = "Loading models..."
        self.loading_for = provider_key
        self._load_models(provider_key)

    @work(thread=True, exclusive=True)
    def _load_models(self, provider_key: str) -> None:
        models = list_models(provider_key, self.query_one("#api-key", Input).value.strip())
        self.app.call_from_thread(self._fill_models, provider_key, models)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "api-key" and self.loading_for is not None:
            self._load_models(self.loading_for)

    def _fill_models(self, provider_key: str, models: list[str]) -> None:
        if self.loading_for != provider_key:
            return
        current_model = str(self.settings.get("model", ""))
        if current_model.startswith(f"{provider_key}/") and current_model not in models:
            models = [current_model, *models]
        self.models = models
        self._show_models()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "model-filter":
            self._show_models()

    def _show_models(self) -> None:
        """List the models that contain what was typed. When none do, offer the typed name itself, for a model the list lacks."""
        typed = self.query_one("#model-filter", Input).value.strip()
        models = [model for model in self.models if typed.lower() in model.lower()]
        if len(models) == 0 and typed != "" and self.loading_for is not None:
            models = [full_model_name(self.loading_for, typed)]
        model_select = self.query_one("#model", Select)
        current_model = str(self.settings.get("model", ""))
        model_select.set_options([(model, model) for model in models])
        model_select.prompt = "Choose a model" if len(models) > 0 else "No models listed: type a model's name above"
        if current_model in models:
            model_select.value = current_model
        elif len(models) > 0:
            model_select.value = models[0]

    def action_cancel(self) -> None:
        self.dismiss(None)

    def action_save(self) -> None:
        provider_key = self.query_one("#provider", Select).value
        model_value = self.query_one("#model", Select).value
        provider = _find_provider(str(provider_key))
        model = str(model_value) if provider is not None and isinstance(model_value, str) else ""
        if provider is not None and model == "":
            self.app.notify("Choose a model, or switch the provider back to the workflow's own model.", severity="error")
            return
        typed_key = self.query_one("#api-key", Input).value.strip()
        self.dismiss(
            {
                "settings": {
                    "reviewer_name": self.query_one("#reviewer-name", Input).value.strip(),
                    "directory": self.query_one("#directory", Input).value.strip() or "~/Force",
                    "theme": str(self.query_one("#theme", Select).value),
                    "model": model,
                    "open_report": self.query_one("#open-report", Switch).value,
                },
                "api_key": (provider.env_var, typed_key) if provider is not None and provider.env_var and typed_key != "" else None,
            }
        )


def PreferencesApp(settings: dict[str, Any]) -> ScreenApp[Any]:
    return ScreenApp(PreferencesScreen(settings), str(settings.get("theme", "light")))


def save_preferences(outcome: dict[str, Any]) -> None:
    from force.config import load_config, save_config, save_credential

    if outcome["api_key"] is not None:
        save_credential(*outcome["api_key"])
    save_config({**load_config(), "setup_complete": True, "settings": outcome["settings"]})
