from __future__ import annotations

import base64
import re
import webbrowser
from html import escape
from pathlib import Path

from markdown_it import MarkdownIt

from force.config import get_app_version, get_config_dir
from force.draft import slugify
from force.examples import gallery_markdown

GUIDE = Path(__file__).parent / "guide.md"
# The changelog lives at the top of the repository; a built package carries a copy beside the guide (see pyproject.toml).
CHANGELOGS = [Path(__file__).parent / "CHANGELOG.md", Path(__file__).parents[2] / "CHANGELOG.md"]

PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Force Docs</title>{head}
<style>
  :root {{ --bg: #ffffff; --ink: #073763; --text: #24405c; --muted: #5b7088; --rule: #dbe4ee; --panel: #f6f9fc; --green: #047857; }}
  @media (prefers-color-scheme: dark) {{
    :root {{ --bg: #0c1a2e; --ink: #e6eff8; --text: #c9d8e8; --muted: #8fa5bf; --rule: #27405f; --panel: #12243d; --green: #35d49a; }}
  }}
  * {{ box-sizing: border-box; }}
  html {{ scroll-behavior: smooth; scroll-padding-top: 1rem; }}
  body {{ margin: 0; background: var(--bg); color: var(--text); font: 16px/1.6 system-ui, -apple-system, "Segoe UI", sans-serif; }}
  .shell {{ display: flex; max-width: 1100px; margin: 0 auto; }}
  nav {{ width: 260px; flex: none; position: sticky; top: 0; height: 100vh; overflow-y: auto; padding: 2rem 1rem; border-right: 1px solid var(--rule); }}
  nav .mark {{ font-weight: 700; font-size: 1.2rem; color: var(--green); }}
  nav .version {{ color: var(--muted); font-size: 0.85rem; margin-bottom: 0.8rem; }}
  nav input {{ width: 100%; padding: 0.4rem 0.6rem; margin-bottom: 0.8rem; border: 1px solid var(--rule); border-radius: 6px; background: var(--bg); color: var(--text); font: inherit; font-size: 0.9rem; }}
  nav a {{ display: block; padding: 0.25rem 0.5rem; border-radius: 6px; color: var(--text); text-decoration: none; font-size: 0.93rem; }}
  nav .version a {{ display: inline; padding: 0; color: inherit; font-size: inherit; text-decoration: underline dotted; }}
  nav a:hover {{ background: var(--panel); color: var(--green); }}
  main {{ flex: 1; min-width: 0; padding: 2rem 2rem 5rem; }}
  main > section {{ max-width: 72ch; }}
  h1, h2 {{ color: var(--ink); line-height: 1.25; }}
  h1 {{ font-size: 2rem; margin: 0 0 0.5rem; }}
  h3, h4 {{ color: var(--ink); font-size: 1.08rem; margin: 2rem 0 0.4rem; }}
  h4 {{ font-size: 0.95rem; margin-top: 1.2rem; }}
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
  nav .out {{ display: flex; flex-wrap: wrap; gap: 0.3rem; margin-bottom: 0.8rem; }}
  nav .out a {{ color: var(--green); font-size: 0.8rem; padding: 0.1rem 0.4rem; border: 1px solid var(--rule); }}
  main .hero {{ border: 1px solid var(--rule); margin: 0 0 1.5rem; max-width: 72ch; width: 100%; }}
  footer {{ max-width: 72ch; margin-top: 4rem; padding-top: 1rem; border-top: 1px solid var(--rule); color: var(--muted); font-size: 0.85rem; }}
  pre {{ position: relative; }}
  pre button {{ position: absolute; top: 0.4rem; right: 0.4rem; font: inherit; font-size: 0.75rem; color: var(--muted); background: var(--bg); border: 1px solid var(--rule); border-radius: 6px; padding: 0.1rem 0.5rem; cursor: pointer; }}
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
  <div class="mark">Force Docs</div>
  <div class="version">{version}</div>{nav}
  <input id="filter" type="search" placeholder="Filter Sections" aria-label="Filter sections">
  {links}
</nav>
<main>
{hero}{sections}{footer}
</main>
</div>
<script>
  const filter = document.getElementById("filter");
  filter.addEventListener("input", () => {{
    const wanted = filter.value.trim().toLowerCase();
    document.querySelectorAll("main > section").forEach((section) => {{
      const hit = wanted === "" || section.textContent.toLowerCase().includes(wanted);
      section.classList.toggle("hidden", !hit);
      document.querySelector('nav > a[href="#' + section.id + '"]')?.classList.toggle("hidden", !hit);
    }});
  }});
  {script}
</script>
</body>
</html>
"""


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


SITE = "https://force.mediforce.ai"
REPOSITORY = "https://github.com/Appsilon/appsilon-force"
SUMMARY = "AI workflows with a person in the lead, on your own machine. No server, no database, no Docker."
FAVICON = (
    "data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Cg stroke-linecap='round' stroke-width='20'%3E"
    "%3Cpath d='M50 12v76' stroke='%232f9e58'/%3E%3Cpath d='M17 31l66 38' stroke='%233fb86a'/%3E%3Cpath d='M17 69l66-38' stroke='%2335c27a'/%3E%3C/g%3E%3C/svg%3E"
)
EXTRAS = {
    "head": f"""
<meta name="description" content="{SUMMARY}">
<link rel="canonical" href="{SITE}/">
<link rel="icon" href="{FAVICON}">
<meta property="og:type" content="website">
<meta property="og:title" content="Force by Appsilon">
<meta property="og:description" content="{SUMMARY}">
<meta property="og:url" content="{SITE}/">
<meta property="og:image" content="{SITE}/banner.png">
<meta name="twitter:card" content="summary_large_image">""",
    "nav": f"""
  <div class="out"><a href="{REPOSITORY}">GitHub</a><a href="https://mediforce.ai">Mediforce</a></div>""",
    "hero": '<img class="hero" src="screenshots/banner.png" alt="Force by Appsilon. AI workflows with a person in the lead.">\n',
    "footer": f'\n<footer>Force by Appsilon. The source is on <a href="{REPOSITORY}">GitHub</a>; for teams and always-on runs, see <a href="https://mediforce.ai">Mediforce</a>.</footer>',
    "script": """if (navigator.clipboard) document.querySelectorAll("main pre").forEach((block) => {
    const copy = block.appendChild(document.createElement("button"));
    copy.textContent = "Copy";
    copy.addEventListener("click", () => navigator.clipboard.writeText(block.querySelector("code").textContent.trim()).then(() => { copy.textContent = "Copied"; }));
  });""",
}


def build_docs() -> str:
    """The guide, the examples and the changelog as one self-contained web page, the same for `force docs` and the published site."""
    renderer = MarkdownIt("commonmark", {"html": False}).enable("table")
    guide = f"{GUIDE.read_text(encoding='utf-8').rstrip()}\n\n## Examples Gallery\n\n{gallery_markdown()}\n"
    changelog = next((path for path in CHANGELOGS if path.exists()), None)
    if changelog is not None:
        # Its own headings go one level down, so each version sits under one Changelog section.
        history = re.sub(r"^(#+) ", r"\1# ", changelog.read_text(encoding="utf-8").split("\n", 1)[1], flags=re.MULTILINE)
        # The file links each version to its release on GitHub; here a version is a plain heading.
        history = re.sub(r"^\[[^\]]+\]: \S+\n?", "", history, flags=re.MULTILINE)
        history = re.sub(r"^(#+) \[([^\]]+)\]", r"\1 \2", history, flags=re.MULTILINE)
        guide += f"\n## Changelog\n{history}"
    parts = re.split(r"^## +(.+)$", guide, flags=re.MULTILINE)
    sections = [f'<section id="overview">{renderer.render(parts[0])}</section>']
    links = ['<a href="#overview">Overview</a>']
    for title, body in zip(parts[1::2], parts[2::2]):
        slug = slugify(title)
        sections.append(f'<section id="{slug}"><h2>{escape(title)}</h2>{renderer.render(body)}</section>')
        links.append(f'<a href="#{slug}">{escape(title)}</a>')
    version = f"version {escape(get_app_version())}"
    if changelog is not None:
        # The changelog is about Force, not how to use it: the version number leads to it, and it is not listed among the guide's sections.
        links.pop()
        version = f'<a href="#changelog" title="See changelog">{version}</a>'
    extras = {**EXTRAS, "hero": _inline_images(EXTRAS["hero"])}
    return PAGE.format(**extras, version=version, links="\n  ".join(links), sections=_inline_images("\n".join(sections)))


def write_docs() -> Path:
    path = get_config_dir() / "docs.html"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build_docs(), encoding="utf-8")
    return path


def open_docs() -> Path:
    path = write_docs()
    webbrowser.open(path.resolve().as_uri())
    return path
