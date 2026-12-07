from __future__ import annotations

from rich.console import Console
from rich.text import Text

MARK = "✱"
GREEN = "#3fb86a"
EMERALD = "#059467"
MINT = "#35d49a"
NAVY = "#073763"
AMBER = "#f59e0b"
TAGLINE = "Human-in-the-lead AI workflows, on your own machine"


def wordmark() -> Text:
    mark = Text()
    mark.append(f"{MARK} ", style=f"bold {GREEN}")
    mark.append("Force", style=f"bold {GREEN}")
    mark.append(" by Appsilon", style="dim")
    return mark


def print_banner(console: Console, app_version: str) -> None:
    title = wordmark()
    title.append(f"  v{app_version}", style="dim")
    console.print()
    console.print(title)
    console.print(Text(TAGLINE, style="dim"))
    console.print()
