from __future__ import annotations

import base64
import re
import webbrowser
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from force.config import get_app_version, get_config_dir
from force.examples import gallery_markdown

GUIDE = Path(__file__).parent / "guide.md"

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Force docs</title>
<style>
  :root {{ --bg: #ffffff; --ink: #073763; --text: #24405c; --muted: #5b7088; --rule: #dbe4ee; --panel: #f6f9fc; --green: #047857; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg: #0c1a2e; --ink: #e6eff8; --text: #c9d8e8; --muted: #8fa5bf; --rule: #27405f; --panel: #12243d; --green: #35d49a; }}
  }}
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; scroll-padding-top: 1rem; }}
  body {{ margin: 0; background: var(--bg); color: var(--text); font: 16px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif; }}
  .shell {{ display: flex; max-width: 1100px; margin: 0 auto; }}
  nav {{ width: 250px; flex: none; position: sticky; top: 0; height: 100vh; overflow-y: auto; padding: 2rem 1rem; border-right: 1px solid var(--rule); }}
  nav .mark {{ font-weight: 700; font-size: 1.2rem; color: var(--green); }}
  nav .version {{ color: var(--muted); font-size: 0.85rem; margin-bottom: 0.8rem; }}
  nav input {{ width: 100%; padding: 0.4rem 0.6rem; margin-bottom: 0.8rem; border: 1px solid var(--rule); border-radius: 6px; background: var(--bg); color: var(--text); font: inherit; font-size: 0.9rem; }}
  nav a {{ display: block; padding: 0.25rem 0.5rem; border-radius: 6px; color: var(--text); text-decoration: none; font-size: 0.93rem; }}
  nav a:hover {{ background: var(--panel); color: var(--green); }}
  main {{ flex: 1; min-width: 0; padding: 2rem 2rem 5rem; }}
  main > section {{ max-width: 72ch; }}
  h1, h2 {{ color: var(--ink); line-height: 1.25; }}
  h1 {{ font-size: 2rem; margin: 0 0 0.5rem; }}
  h3 {{ color: var(--ink); font-size: 1.08rem; margin: 2rem 0 0.4rem; }}
  h2 {{ font-size: 1.3rem; margin: 2.5rem 0 0.6rem; padding-top: 1rem; border-top: 1px solid var(--rule); }}
  a {{ color: var(--green); }}
  code {{ font: 0.88em ui-monospace, Menlo, monospace; background: var(--panel); padding: 0.1em 0.35em; border-radius: 4px; }}
  pre {{ background: var(--panel); border: 1px solid var(--rule); border-radius: 8px; padding: 0.8rem 1rem; overflow-x: auto; }}
  pre code {{ background: none; padding: 0; }}
  table {{ border-collapse: collapse; width: 100%; font-size: 0.93rem; display: block; overflow-x: auto; }}
  th, td {{ text-align: left; vertical-align: top; padding: 0.45rem 0.8rem 0.45rem 0; border-bottom: 1px solid var(--rule); }}
  li {{ margin: 0.25rem 0; }}
  main img {{ display: block; max-width: 100%; height: auto; margin: 1rem 0; border-radius: 8px; }}
  .hidden {{ display: none; }}
  @media (max-width: 760px) {{
    .shell {{ display: block; }}
    nav {{ position: static; width: auto; height: auto; border-right: 0; border-bottom: 1px solid var(--rule); padding: 1rem; }}
    main {{ padding: 1rem 1rem 4rem; }}
  }}
</style>
</head>
<body>
<div class="shell">
<nav>
  <div class="mark">force docs</div>
  <div class="version">version {version}</div>
  <input id="filter" type="search" placeholder="Filter sections" aria-label="Filter sections">
  {links}
</nav>
<main>
{sections}
</main>
</div>
<script>
  const filter = document.getElementById("filter");
  filter.addEventListener("input", () => {{
    const wanted = filter.value.trim().toLowerCase();
    document.querySelectorAll("main > section").forEach((section) => {{
      const hit = wanted === "" || section.textContent.toLowerCase().includes(wanted);
      section.classList.toggle("hidden", !hit);
      document.querySelector('nav a[href="#' + section.id + '"]').classList.toggle("hidden", !hit);
    }});
  }});
</script>
</body>
</html>
"""


def _slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


IMAGE_TYPES = {".svg": "image/svg+xml", ".png": "image/png"}


def _inline_images(page: str) -> str:
    """Put each screenshot into the page itself, so the docs stay one file that works offline."""

    def embed(match: re.Match[str]) -> str:
        path = GUIDE.parent / "screenshots" / match.group(1)
        if not path.exists() or path.suffix not in IMAGE_TYPES:
            return match.group(0)
        encoded = base64.b64encode(path.read_bytes()).decode("ascii")
        return f'src="data:{IMAGE_TYPES[path.suffix]};base64,{encoded}"'

    return re.sub(r'src="screenshots/([A-Za-z0-9._-]+)"', embed, page)


def build_docs() -> str:
    """The guide as one self-contained web page, with a section list down the side."""
    renderer = MarkdownIt("commonmark", {"html": False}).enable("table")
    guide = f"{GUIDE.read_text(encoding='utf-8').rstrip()}\n\n## Examples gallery\n\n{gallery_markdown()}\n"
    parts = re.split(r"^## +(.+)$", guide, flags=re.MULTILINE)
    sections = [f'<section id="overview">{renderer.render(parts[0])}</section>']
    links = ['<a href="#overview">Overview</a>']
    for title, body in zip(parts[1::2], parts[2::2]):
        slug = _slug(title)
        sections.append(f'<section id="{slug}"><h2>{escape(title)}</h2>{renderer.render(body)}</section>')
        links.append(f'<a href="#{slug}">{escape(title)}</a>')
    return PAGE.format(version=escape(get_app_version()), links="\n  ".join(links), sections=_inline_images("\n".join(sections)))


def write_docs() -> Path:
    path = get_config_dir() / "docs.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_docs(), encoding="utf-8")
    return path


def open_docs() -> Path:
    path = write_docs()
    webbrowser.open(path.resolve().as_uri())
    return path
