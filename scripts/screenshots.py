"""Regenerate the screenshots used in the README and the docs.

Run from the repository root:  python scripts/screenshots.py
The terminal screens are saved as SVG by Textual. The audit report is a web page, so its picture
needs Google Chrome; without Chrome that one is skipped and the existing file is kept.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "force" / "screenshots"
SIZE = (132, 38)
CHROME = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]


async def capture(root: Path) -> Path | None:
    from force.app import HomeApp
    from force.examples import EXAMPLES

    def app_for() -> HomeApp:
        app = HomeApp(root=root, theme_name="light")
        app.title = "force"
        return app

    async def settle(app: HomeApp, pilot, mode: str) -> None:
        for _ in range(200):
            await pilot.pause(0.05)
            if app.mode == mode:
                return
        raise RuntimeError(f"never reached {mode}")

    app = app_for()
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        for position, example in enumerate(EXAMPLES, start=1):
            app.query_one("#workflows").choose(position)
            await app._show(app.paths[position - 1])
            await pilot.pause()
            assert app.draft is not None and app.draft.title == example.draft.title, example.draft.title
            app.save_screenshot(f"example-{example.slug}.svg", path=str(OUT))
        app.query_one("#workflows").choose(2)
        await app._show(app.paths[1])
        await pilot.press("e", "down")
        await pilot.pause()
        app.save_screenshot("home.svg", path=str(OUT))
        await pilot.press("question_mark")
        await pilot.pause()
        app.save_screenshot("shortcuts.svg", path=str(OUT))
        await pilot.press("escape", "e")
        await pilot.pause()
        app.save_screenshot("step-form.svg", path=str(OUT))

    app = app_for()
    report: Path | None = None
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.query_one("#workflows").choose(1)
        await app._show(app.paths[0])
        await pilot.press("ctrl+r")
        await pilot.pause()
        app.screen.query_one("#field-0").value = "events.csv"
        await pilot.press("ctrl+s")
        await settle(app, pilot, "review")
        app.save_screenshot("review.svg", path=str(OUT))
        await pilot.press("a")
        await settle(app, pilot, "finished")
        report = app.runs[0].report_path
    return report


def main() -> None:
    from force.examples import EXAMPLES, write_example

    for name in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        os.environ.pop(name, None)
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "my-study"
        os.environ["FORCE_CONFIG_DIR"] = str(Path(folder) / "config")
        (Path(folder) / "config").mkdir()
        (Path(folder) / "config" / "settings.json").write_text('{"setup_complete": true, "settings": {"reviewer_name": "A. Reviewer", "open_report": false}}')
        for number, example in enumerate(EXAMPLES, start=1):
            write_example(example, root / f"{number}-{example.slug}")
        report = asyncio.run(capture(root))
        chrome = next((path for path in CHROME if path != "" and Path(path).exists()), None)
        if report is not None and chrome is not None:
            subprocess.run([chrome, "--headless", "--disable-gpu", f"--screenshot={OUT / 'report.png'}", "--window-size=1000,1250",
                            "--hide-scrollbars", report.resolve().as_uri()], check=True, capture_output=True)
        else:
            print("Chrome not found or no report: report.png was not regenerated.")
    for path in sorted(OUT.iterdir()):
        print(f"{path.stat().st_size // 1024:>5} KB  {path.name}")


if __name__ == "__main__":
    main()
