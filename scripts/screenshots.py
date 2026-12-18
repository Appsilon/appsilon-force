"""Regenerate the screenshots used in the README and the docs.

Run from the repository root:  uv run --with pillow python scripts/screenshots.py
The terminal screens are saved as SVG by Textual. The audit report is a web page, so its picture
needs Google Chrome; without Chrome that one is skipped and the existing file is kept.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "force" / "screenshots"
SIZE = (213, 60)
CHROME = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    shutil.which("google-chrome") or "",
    shutil.which("chromium") or "",
]


SAMPLE_SKILL = """---
name: cdisc-core
description: Validate SDTM datasets against CDISC conformance rules with the CDISC CORE rules engine, and report its findings.
---

# CDISC CORE

Validation is done by the CDISC CORE rules engine and nothing else. Run it, read its report, and write what it found.

```bash
cd /opt/core
python core.py validate -s sdtmig -v 3-4 -d <folder of datasets> -o /output/core-report -of JSON
```
"""
SAMPLE_TOOLS = """python = "3.12"
requirements = "requirements.txt"
stands_in_for = "/opt/core"

[source]
git = "https://github.com/verisianHQ/cdisc-rules-engine"
ref = "v1.0.0"
"""


async def capture(root: Path) -> Path | None:
    from force.app import HomeApp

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
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        app.query_one("#workflows").choose(4)
        await app._show(app.paths[3])
        await pilot.press("u")
        await pilot.pause()
        app.save_screenshot("unlock.svg", path=str(OUT))

    app = HomeApp(root=root, generator=lambda request, previous: None, theme_name="light")  # type: ignore[arg-type, return-value]
    app.title = "force"
    async with app.run_test(size=SIZE) as pilot:
        await pilot.pause()
        await pilot.press("ctrl+n")
        await pilot.pause()
        await pilot.press("tab", "down")
        await pilot.pause()
        app.save_screenshot("create.svg", path=str(OUT))
        await pilot.press("escape")
        await pilot.pause()
        app.query_one("#workflows").focus()
        await pilot.press("k")
        await pilot.pause(0.5)
        app.save_screenshot("skills.svg", path=str(OUT))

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
        await pilot.pause(0.5)
        app.save_screenshot("review.svg", path=str(OUT))
        await pilot.press("a")
        await settle(app, pilot, "finished")
        report = app.runs[0].report_path
    return report


def smaller_svg(svg: str) -> str:
    """The same picture in far fewer bytes. Textual draws the background one rectangle per run of cells; one rectangle does it."""
    cells = re.findall(r'<rect fill="(#[0-9a-f]{6})" [^>]*shape-rendering="crispEdges"/>', svg)
    if len(cells) == 0:
        return svg
    background = max(set(cells), key=cells.count)
    width, height = re.search(r'<clipPath id="[^"]*clip-terminal">\s*<rect x="0" y="0" width="([\d.]+)" height="([\d.]+)"', svg).groups()
    svg = re.sub(rf'<rect fill="{background}" [^>]*shape-rendering="crispEdges"/>', "", svg)
    svg = re.sub(r'(<g transform="translate\([^)]*\)" clip-path="url\(#[^"]*clip-terminal\)">)', rf'\1<rect fill="{background}" width="{width}" height="{height}"/>', svg, count=1)
    svg = re.sub(r"<text [^>]*>(?:&#160;|\s)*</text>", "", svg)
    svg = re.sub(r"<!--.*?-->", "", svg, flags=re.DOTALL).replace(re.search(r"terminal-\d+-", svg).group(0), "t")
    return re.sub(r">\s+<", "><", re.sub(r"\n\s*", "\n", svg)).strip() + "\n"


def fewer_colours(paths: list[Path]) -> None:
    """Flat pictures need 256 colours, not millions. Needs Pillow, which Force itself does not: without it the files are left as they are."""
    try:
        from PIL import Image
    except ImportError:
        print("Pillow not found: the PNGs were not made smaller. Run with:  uv run --with pillow python scripts/screenshots.py")
        return
    for path in paths:
        if path.exists():
            Image.open(path).convert("RGB").quantize(256, dither=Image.Dither.NONE).save(path, "PNG", optimize=True)


def main() -> None:
    from force.examples import EXAMPLES, write_example
    from force.importer import import_workflow

    for name in ("FORCE_MODEL", "OPENROUTER_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY"):
        os.environ.pop(name, None)
    OUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder).resolve() / "my-study"
        os.environ["FORCE_CONFIG_DIR"] = str(Path(folder) / "config")
        (Path(folder) / "config").mkdir()
        (Path(folder) / "config" / "settings.json").write_text('{"setup_complete": true, "settings": {"reviewer_name": "A. Reviewer", "open_report": false}}')
        os.environ["HOME"] = folder
        os.environ["FORCE_CACHE_DIR"] = str(Path(folder) / "cache")
        skill = root / "skills" / "cdisc-core"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(SAMPLE_SKILL, encoding="utf-8")
        (skill / "force.toml").write_text(SAMPLE_TOOLS, encoding="utf-8")
        for number, example in enumerate(EXAMPLES, start=1):
            write_example(example, root / f"{number}-{example.slug}")
        imported = json.loads((Path(__file__).parent.parent / "tests" / "fixtures" / "package-validation.wd.json").read_text(encoding="utf-8"))
        (root / "4-package-validation").mkdir()
        (root / "4-package-validation" / "workflow.wd.json").write_text(json.dumps(import_workflow(imported).workflow), encoding="utf-8")
        report = asyncio.run(capture(root))
        chrome = next((path for path in CHROME if path != "" and Path(path).exists()), None)
        if report is not None and chrome is not None:
            subprocess.run([chrome, "--headless", "--disable-gpu", f"--screenshot={OUT / 'report.png'}", "--window-size=1000,1250",
                            "--hide-scrollbars", report.resolve().as_uri()], capture_output=True)
        else:
            print("Chrome not found or no report: report.png was not regenerated.")
        if chrome is not None:
            subprocess.run([chrome, "--headless", "--disable-gpu", f"--screenshot={OUT / 'banner.png'}", "--window-size=1200,630",
                            "--hide-scrollbars", "--force-device-scale-factor=2", (Path(__file__).parent / "banner.html").as_uri()], capture_output=True)
    for path in sorted(OUT.glob("*.svg")):
        path.write_text(smaller_svg(path.read_text(encoding="utf-8")), encoding="utf-8")
    fewer_colours([OUT / "report.png", OUT / "banner.png"])
    for path in sorted(OUT.iterdir()):
        print(f"{path.stat().st_size // 1024:>5} KB  {path.name}")


if __name__ == "__main__":
    main()
