from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from jinja2 import Environment

from force.audit import read_events, verify_chain
from force.config import PACKAGE_NAME, get_app_version

TEMPLATE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Audit report: {{ manifest.workflow.title or manifest.workflow.name }}</title>
<style>
  :root { --ink: #073763; --text: #416277; --muted: #737886; --rule: #dbe4ec; --panel: #fbfdff;
          --green: #047857; --green-tint: #edfdf5; --green-edge: #b6e8d2;
          --amber: #8a4a12; --amber-tint: #fdf3ec; --amber-edge: #f0cdb8;
          --red: #9b1c1c; --red-tint: #fdecec; --red-edge: #f3bcbc; }
  * { box-sizing: border-box; }
  body { margin: 0; padding: 2.5rem 1rem 4rem; background: #fff; color: var(--text);
         font: 16px/1.55 "Inter", system-ui, -apple-system, "Segoe UI", sans-serif; }
  main { max-width: 860px; margin: 0 auto; display: flex; flex-direction: column; gap: 1.75rem; }
  h1, h2, h3 { color: var(--ink); margin: 0; line-height: 1.25; font-family: "Space Grotesk", "Inter", system-ui, sans-serif; letter-spacing: -0.015em; }
  a { color: var(--green); }
  .brand { display: flex; align-items: center; flex-wrap: wrap; gap: 0.55rem; margin-bottom: 0.6rem; }
  .wordmark { font: 700 1.35rem "Space Grotesk", "Inter", system-ui, sans-serif; color: #2f9e58; letter-spacing: -0.02em; }
  .by { color: var(--muted); font-size: 0.9rem; }
  h1 { font-size: 1.9rem; } h2 { font-size: 1.25rem; } h3 { font-size: 1.02rem; }
  p { margin: 0; }
  .eyebrow { font: 500 0.72rem ui-monospace, Menlo, monospace; letter-spacing: 0.08em; text-transform: uppercase; color: var(--muted); }
  .spectrum { height: 4px; border-radius: 2px; background: linear-gradient(90deg, #047857, #059467 18%, #24cbe5 34%, #0b5394 50%, #f5a623 68%, #ed561b 84%, #d33d6a); }
  .facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 0.75rem; }
  .fact { border: 1px solid var(--rule); border-radius: 10px; padding: 0.7rem 0.9rem; background: var(--panel); }
  .fact b { display: block; color: var(--ink); overflow-wrap: anywhere; }
  .notice { padding: 0.75rem 1rem; border-radius: 8px; border: 1px solid var(--amber-edge); background: var(--amber-tint); color: var(--amber); }
  .step { border: 1px solid var(--rule); border-radius: 10px; overflow: hidden; }
  .step header { display: flex; flex-wrap: wrap; align-items: center; gap: 0.5rem 0.8rem; padding: 0.7rem 1rem; background: var(--panel); border-bottom: 1px solid var(--rule); }
  .step .body { padding: 0.9rem 1rem; display: flex; flex-direction: column; gap: 0.6rem; }
  .pill { font: 500 0.72rem ui-monospace, Menlo, monospace; letter-spacing: 0.06em; text-transform: uppercase; padding: 0.12rem 0.55rem; border-radius: 999px; border: 1px solid var(--rule); color: var(--text); background: #fff; }
  .pill.good { color: var(--green); background: var(--green-tint); border-color: var(--green-edge); }
  .pill.warn { color: var(--amber); background: var(--amber-tint); border-color: var(--amber-edge); }
  .pill.bad { color: var(--red); background: var(--red-tint); border-color: var(--red-edge); }
  .meta { color: var(--muted); font-size: 0.86rem; margin-left: auto; }
  pre { margin: 0; padding: 0.8rem 1rem; background: #f6f9fc; border: 1px solid var(--rule); border-radius: 8px; overflow-x: auto; font: 0.82rem/1.5 ui-monospace, Menlo, monospace; color: var(--ink); white-space: pre-wrap; overflow-wrap: anywhere; }
  .quote { border-left: 3px solid var(--rule); padding-left: 0.8rem; color: var(--ink); }
  .prose { color: var(--ink); }
  ul { margin: 0.2rem 0 0; padding-left: 1.2rem; color: var(--ink); }
  details summary { cursor: pointer; color: var(--muted); font-size: 0.88rem; }
  details pre { margin-top: 0.5rem; }
  table { width: 100%; border-collapse: collapse; font-size: 0.88rem; }
  th, td { text-align: left; padding: 0.45rem 0.6rem; border-bottom: 1px solid var(--rule); vertical-align: top; }
  td.mono, .mono { font-family: ui-monospace, Menlo, monospace; font-size: 0.8rem; overflow-wrap: anywhere; }
  section { display: flex; flex-direction: column; gap: 0.9rem; }
  footer { color: var(--muted); font-size: 0.82rem; border-top: 1px solid var(--rule); padding-top: 1rem; }
</style>
</head>
<body>
<main>
  <header style="display:flex;flex-direction:column;gap:0.5rem">
    <div class="brand">
      <svg viewBox="0 0 48 48" width="30" height="30" role="img" aria-label="Mediforce mark">
        <rect x="19" y="3" width="10" height="42" rx="2.5" fill="#3d9a4a"/>
        <rect x="19" y="3" width="10" height="42" rx="2.5" fill="#3d9a4a" transform="rotate(120 24 24)"/>
        <rect x="19" y="3" width="10" height="42" rx="2.5" fill="#3fb86a" transform="rotate(60 24 24)"/>
      </svg>
      <span class="wordmark">Force</span>
      <span class="by">by Appsilon</span>
    </div>
    <span class="eyebrow">Audit report</span>
    <h1>{{ manifest.workflow.title or manifest.workflow.name }}</h1>
    <p>Run <span class="mono">{{ manifest.runId }}</span></p>
    <div class="spectrum"></div>
  </header>

  <div class="facts">
    <div class="fact"><span class="eyebrow">Outcome</span><b>{{ manifest.status }}</b></div>
    <div class="fact"><span class="eyebrow">Run and reviewed by</span><b>{{ manifest.runBy }}</b></div>
    <div class="fact"><span class="eyebrow">Started</span><b>{{ manifest.startedAt }}</b></div>
    <div class="fact"><span class="eyebrow">Audit trail</span><b>{{ "Intact" if chain_ok else "BROKEN" }}, {{ events|length }} events</b></div>
  </div>

  <p class="notice">Self-review: the person who ran this workflow also reviewed it. Force runs on one machine for one person.</p>

  {% if created_with != current_version %}
  <p class="notice">Older run: this run was made with Force {{ created_with }}. This report was rebuilt with Force {{ current_version }}.</p>
  {% endif %}

  {% if simulated %}
  <p class="notice">Simulated agent: no model key was available, so the agent step used a prepared output in place of a live model call.</p>
  {% endif %}

  {% if manifest.input %}
  <section>
    <h2>Inputs</h2>
    <table>
      {% for name, value in manifest.input.items() %}
      <tr><th>{{ name }}</th><td>{{ value }}</td></tr>
      {% endfor %}
    </table>
  </section>
  {% endif %}

  <section>
    <h2>What Happened</h2>
    {% for step in steps %}
    <article class="step">
      <header>
        <h3>{{ step.name }}</h3>
        <span class="pill">{{ step.executor }}</span>
        {% if step.attempt > 1 %}<span class="pill warn">attempt {{ step.attempt }}</span>{% endif %}
        {% if step.simulated %}<span class="pill warn">simulated</span>{% endif %}
        {% if step.verdict %}<span class="pill {{ 'good' if step.verdict == 'approve' else 'warn' if step.verdict == 'revise' else 'bad' }}">{{ step.verdict }}</span>{% endif %}
        {% if step.failed %}<span class="pill bad">failed</span>{% endif %}
        <span class="meta">{{ step.timestamp }}{% if step.duration is not none %} · {{ step.duration }}s{% endif %}</span>
      </header>
      <div class="body">
        {% if step.description %}<p>{{ step.description }}</p>{% endif %}
        {% if step.model %}<p><b>Model:</b> <span class="mono">{{ step.model }}</span></p>{% endif %}
        {% if step.confidence is not none %}<p><b>Agent confidence:</b> {{ step.confidence }}{% if step.rationale %}. {{ step.rationale }}{% endif %}</p>{% endif %}
        {% if step.verdict %}<p><b>Decision by {{ step.reviewer }}:</b> {{ step.verdict }}</p>{% endif %}
        {% if step.comment %}<p class="quote">{{ step.comment }}</p>{% endif %}
        {% if step.error %}<pre>{{ step.error }}</pre>{% endif %}
        {% for field in step.prose %}
        <div><span class="eyebrow">{{ field.name }}</span>
          {% if field.entries %}<ul>{% for entry in field.entries %}<li>{{ entry }}</li>{% endfor %}</ul>{% else %}<p class="prose">{{ field.text }}</p>{% endif %}
        </div>
        {% endfor %}
        {% if step.result_text %}<details><summary>Full output data</summary><pre>{{ step.result_text }}</pre></details>{% endif %}
      </div>
    </article>
    {% endfor %}
  </section>

  <section>
    <h2>Run Manifest</h2>
    <table>
      <tr><th>Workflow file hash</th><td class="mono">{{ manifest.workflow.sha256 }}</td></tr>
      <tr><th>Input hash</th><td class="mono">{{ manifest.inputSha256 }}</td></tr>
      <tr><th>Python</th><td>{{ manifest.python }} on {{ manifest.platform }}</td></tr>
      <tr><th>Packages</th><td class="mono">{% for name, package_version in manifest.packages.items() %}{{ name }} {{ package_version }}{% if not loop.last %}, {% endif %}{% endfor %}</td></tr>
      <tr><th>Models</th><td class="mono">{% for entry in manifest.models %}{{ entry.step }}: {{ entry.model or "none" }}{% if entry.simulated %} (simulated){% endif %}{% if not loop.last %}, {% endif %}{% else %}none{% endfor %}</td></tr>
    </table>
  </section>

  <section>
    <h2>Audit Trail</h2>
    <p>Each event carries the hash of the one before it, so a changed or removed line breaks the chain. This chain is {{ "intact" if chain_ok else "BROKEN" }}.</p>
    <table>
      <tr><th>#</th><th>Time (UTC)</th><th>Event</th><th>Step</th><th>Hash</th></tr>
      {% for event in events %}
      <tr><td>{{ event.sequence }}</td><td>{{ event.timestamp }}</td><td>{{ event.type }}</td><td>{{ event.step or "" }}</td><td class="mono">{{ event.hash[:16] }}…</td></tr>
      {% endfor %}
    </table>
  </section>

  <footer>Generated by Force {{ current_version }} from the run folder <span class="mono">{{ run_dir }}</span>.</footer>
</main>
</body>
</html>
"""


def _readable_time(timestamp: str) -> str:
    return timestamp.replace("T", " ").replace("+00:00", " UTC")


def _prose_fields(result: dict[str, Any]) -> list[dict[str, Any]]:
    fields: list[dict[str, Any]] = []
    for name, value in result.items():
        if isinstance(value, str):
            fields.append({"name": name, "text": value, "entries": []})
        elif isinstance(value, list) and len(value) > 0 and all(isinstance(item, str) for item in value):
            fields.append({"name": name, "text": "", "entries": value})
    return fields


def _step_rows(events: list[dict[str, Any]], step_lookup: dict[str, dict[str, str]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for event in events:
        if event["type"] not in ("step.completed", "step.failed"):
            continue
        data = event["data"]
        known = step_lookup.get(event["step"], {})
        result = data.get("result", {})
        is_review = known.get("executor") == "human" and "verdict" in result
        rows.append(
            {
                "name": known.get("name", event["step"]),
                "description": known.get("description", ""),
                "executor": known.get("executor", ""),
                "timestamp": _readable_time(event["timestamp"]),
                "prose": [] if is_review or known.get("executor") != "agent" else _prose_fields(result),
                "attempt": data.get("attempt", 1),
                "duration": data.get("durationSeconds"),
                "simulated": data.get("simulated") is True,
                "model": data.get("model"),
                "confidence": data.get("confidence"),
                "rationale": data.get("confidence_rationale"),
                "verdict": result.get("verdict") if is_review else None,
                "comment": result.get("comment") if is_review else None,
                "reviewer": data.get("reviewer"),
                "failed": event["type"] == "step.failed",
                "error": data.get("error"),
                "result_text": None if is_review or len(result) == 0 else json.dumps(result, indent=2),
            }
        )
    return rows


def write_report(run_dir: Path) -> Path:
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    events = read_events(run_dir / "audit.jsonl")
    kept = run_dir / "workflow.wd.json"
    kept_steps = json.loads(kept.read_text(encoding="utf-8")).get("steps", []) if kept.exists() else []
    steps = _step_rows(events, {step["id"]: step for step in kept_steps})
    chain_ok = verify_chain(events, manifest.get("auditHeadHash"))
    manifest["startedAt"] = _readable_time(manifest["startedAt"])
    for event in events:
        event["timestamp"] = _readable_time(event["timestamp"])
    html = Environment(autoescape=True).from_string(TEMPLATE).render(
        manifest=manifest,
        events=events,
        steps=steps,
        chain_ok=chain_ok,
        created_with=manifest.get("packages", {}).get(PACKAGE_NAME, "unknown"),
        current_version=get_app_version(),
        simulated=any(step["simulated"] for step in steps),
        run_dir=str(run_dir),
    )
    report_path = run_dir / "report.html"
    report_path.write_text(html, encoding="utf-8")
    return report_path
