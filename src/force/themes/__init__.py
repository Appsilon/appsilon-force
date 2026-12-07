from __future__ import annotations

from pathlib import Path

from textual.theme import Theme

CSS = (Path(__file__).parent / "force.tcss").read_text(encoding="utf-8")

MEDIFORCE_DARK = Theme(
    name="mediforce-dark",
    primary="#35d49a",
    secondary="#7db5ea",
    accent="#f59e0b",
    foreground="#e6eff8",
    background="#0c1a2e",
    surface="#0c1a2e",
    panel="#0c1a2e",
    success="#35d49a",
    warning="#f5b84a",
    error="#f0736b",
    dark=True,
    variables={"line": "#27405f", "pick": "#1d4168", "pick-quiet": "#15294a", "quiet": "#8298b3"},
)

MEDIFORCE_LIGHT = Theme(
    name="mediforce-light",
    primary="#059467",
    secondary="#0b5394",
    accent="#b45309",
    foreground="#073763",
    background="#ffffff",
    surface="#ffffff",
    panel="#ffffff",
    success="#059467",
    warning="#d97706",
    error="#c0392b",
    dark=False,
    variables={"line": "#cfd9e4", "pick": "#cdeedd", "pick-quiet": "#eef3f1", "quiet": "#6b7f95"},
)

THEMES = {"dark": MEDIFORCE_DARK, "light": MEDIFORCE_LIGHT}
