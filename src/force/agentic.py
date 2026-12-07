from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from force.config import get_config_dir, load_config
from force.definition import Step

MAX_TURNS = 60
MAX_TOOL_OUTPUT = 8000
DEFAULT_TIMEOUT_MINUTES = 30
MODEL_SETTINGS = {"ANTHROPIC_API_KEY", "OPENAI_API_KEY", "OPENROUTER_API_KEY", "GEMINI_API_KEY", "ANTHROPIC_BASE_URL"}
PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}")


class AgentStop(Exception):
    pass


@dataclass
class Skill:
    name: str
    description: str
    body: str
    path: Path

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.path.read_bytes()).hexdigest()


def skill_folders(workflow_dir: Path) -> list[Path]:
    return [workflow_dir / "skills", workflow_dir.parent / "skills", Path.cwd() / "skills", get_config_dir() / "skills"]


def find_skills(workflow_dir: Path) -> dict[str, Skill]:
    """Skills Force can see: a folder per skill holding SKILL.md, beside the workflow, in this folder, or in Force's settings folder."""
    found: dict[str, Skill] = {}
    for folder in skill_folders(workflow_dir):
        for path in sorted(folder.glob("*/SKILL.md")):
            text = path.read_text(encoding="utf-8")
            front, body = "", text
            if text.startswith("---"):
                _, front, body = text.split("---", 2)
            meta = dict(line.split(":", 1) for line in front.splitlines() if ":" in line)
            name = meta.get("name", path.parent.name).strip()
            found.setdefault(name, Skill(name, meta.get("description", "").strip(), body.strip(), path))
    return found


def skills_for(step: Step, workflow_dir: Path) -> list[Skill]:
    found = find_skills(workflow_dir)
    wanted = [entry if isinstance(entry, str) else str(entry.get("id", "")) for entry in (step.agent.skills if step.agent else [])]
    missing = [name for name in wanted if name not in found]
    if len(missing) > 0:
        looked = ", ".join(str(folder) for folder in skill_folders(workflow_dir))
        raise AgentStop(f"{step.id}: skill '{missing[0]}' was not found. Force looks for <name>/SKILL.md in: {looked}")
    if len(wanted) > 0:
        return [found[name] for name in wanted]
    return list(found.values()) if step.agentId is not None else []


def uses_tools(step: Step) -> bool:
    agent = step.agent
    return agent is not None and (len(agent.skills) > 0 or agent.tools is True or step.agentId is not None)


def workflow_env(declared: dict[str, str]) -> dict[str, str]:
    """The workflow's own variables, with {{NAME}} filled from your environment. Model keys are never handed to a step."""
    resolved: dict[str, str] = {}
    for name, value in declared.items():
        if name in MODEL_SETTINGS:
            continue
        filled = PLACEHOLDER.sub(lambda match: os.environ.get(match.group(1), ""), str(value))
        if filled != "":
            resolved[name] = filled
    return resolved


def stand_ins() -> dict[str, Path]:
    """Paths a skill names that live somewhere else on this machine, from the settings file and FORCE_PATHS (/opt/tool=/real/place)."""
    named = {str(key): str(value) for key, value in dict(load_config().get("paths", {})).items()}
    for pair in os.environ.get("FORCE_PATHS", "").split(os.pathsep):
        wanted, _, real = pair.partition("=")
        if wanted != "" and real != "":
            named[wanted] = real
    return {wanted: Path(real).expanduser() for wanted, real in named.items()}


@dataclass
class Sandbox:
    """Where an agent step's commands run: a work folder inside the run, on this machine."""

    step_dir: Path
    uploads: list[Path]
    env: dict[str, str]
    work: Path = field(init=False)

    def __post_init__(self) -> None:
        self.work = self.step_dir / "work"
        self.work.mkdir(exist_ok=True)

    def paths_note(self) -> str:
        data = "".join(f" Where instructions say /data/{number}, use {folder}." for number, folder in enumerate(self.uploads))
        data += "".join(f" Where instructions say {wanted}, use {real}." for wanted, real in stand_ins().items())
        return (
            f"You are on the person's own machine, not in a container. Where instructions say /output, use {self.step_dir}."
            f"{data} Commands start in {self.work}. If instructions name a program or path that does not exist here, "
            "look for where it is installed; if it is not installed, stop and say exactly what is missing."
        )

    def _local(self, path: str) -> Path:
        if path.startswith("/output"):
            return self.step_dir / path[len("/output"):].lstrip("/")
        for number, folder in enumerate(self.uploads):
            if path.startswith(f"/data/{number}"):
                return folder / path[len(f"/data/{number}"):].lstrip("/")
        return Path(path) if Path(path).is_absolute() else self.work / path

    def run(self, command: str, timeout: int) -> tuple[int, str]:
        environment = {name: value for name, value in os.environ.items() if name not in MODEL_SETTINGS}
        environment.update({**self.env, "FORCE_OUTPUT_DIR": str(self.step_dir)})
        own_tools = [str(real / ".venv" / "bin") for real in stand_ins().values() if (real / ".venv" / "bin").is_dir()]
        environment["PATH"] = os.pathsep.join([*own_tools, environment.get("PATH", "")])
        try:
            done = subprocess.run(["bash", "-c", command], capture_output=True, text=True, timeout=timeout, cwd=self.work, env=environment)
        except subprocess.TimeoutExpired:
            return 124, f"The command did not finish within {timeout} seconds and was stopped."
        return done.returncode, (done.stdout + done.stderr)

    def read(self, path: str) -> str:
        return self._local(path).read_text(encoding="utf-8", errors="replace")

    def write(self, path: str, content: str) -> None:
        target = self._local(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")


def _tool(name: str, description: str, properties: dict[str, Any], required: list[str]) -> dict[str, Any]:
    schema = {"type": "object", "properties": properties, "required": required}
    return {"type": "function", "function": {"name": name, "description": description, "parameters": schema}}


TOOLS = [
    _tool("run_command", "Run a shell command and get its exit code and output.",
          {"command": {"type": "string"}, "timeout_seconds": {"type": "integer", "description": "Default 600."}}, ["command"]),
    _tool("read_file", "Read a text file.", {"path": {"type": "string"}}, ["path"]),
    _tool("write_file", "Write a text file, replacing it if it exists.", {"path": {"type": "string"}, "content": {"type": "string"}}, ["path", "content"]),
    _tool("http_request", "Call a web API. Write {{NAME}} in the url, a header or the body to use one of the workflow's variables without seeing its value.",
          {"method": {"type": "string"}, "url": {"type": "string"}, "headers": {"type": "object"}, "body": {"type": "string"}}, ["method", "url"]),
]


def _clip(text: str) -> str:
    if len(text) <= MAX_TOOL_OUTPUT:
        return text
    half = MAX_TOOL_OUTPUT // 2
    return f"{text[:half]}\n… {len(text) - MAX_TOOL_OUTPUT} characters left out …\n{text[-half:]}"


def _http(arguments: dict[str, Any], env: dict[str, str]) -> tuple[str, str]:
    def fill(value: str) -> str:
        return PLACEHOLDER.sub(lambda match: env.get(match.group(1), ""), value)

    url = fill(str(arguments["url"]))
    if not url.startswith(("http://", "https://")):
        return "refused", "Only http and https addresses can be called."
    headers = {name: fill(str(value)) for name, value in dict(arguments.get("headers") or {}).items()}
    body = fill(str(arguments["body"])).encode("utf-8") if arguments.get("body") else None
    request = urllib.request.Request(url, data=body, headers=headers, method=str(arguments.get("method", "GET")).upper())
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return str(response.status), response.read(200_000).decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        return str(error.code), error.read(20_000).decode("utf-8", errors="replace")
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        return "failed", str(error)


def _use(name: str, arguments: dict[str, Any], sandbox: Sandbox) -> tuple[str, dict[str, Any]]:
    """Carry out one tool call. Returns what the model is told, and the line kept in the audit trail."""
    started = time.monotonic()
    if name == "run_command":
        code, output = sandbox.run(str(arguments["command"]), int(arguments.get("timeout_seconds") or 600))
        told, record = f"exit code {code}\n{output}", {"did": str(arguments["command"]), "outcome": f"exit {code}"}
    elif name == "read_file":
        told, record = sandbox.read(str(arguments["path"])), {"did": f"read {arguments['path']}", "outcome": "ok"}
    elif name == "write_file":
        sandbox.write(str(arguments["path"]), str(arguments["content"]))
        told, record = "written", {"did": f"wrote {arguments['path']}", "outcome": "ok"}
    elif name == "http_request":
        status, body = _http(arguments, sandbox.env)
        told = f"status {status}\n{body}"
        record = {"did": f"{str(arguments.get('method', 'GET')).upper()} {arguments['url']}", "outcome": f"status {status}"}
    else:
        told, record = f"There is no tool called {name}.", {"did": name, "outcome": "unknown tool"}
    return _clip(told), {"tool": name, **record, "seconds": round(time.monotonic() - started, 1)}


def run_with_tools(
    step: Step,
    model: str,
    skills: list[Skill],
    inputs: dict[str, Any],
    step_dir: Path,
    env: dict[str, str],
    on_action: Callable[[str], None],
    complete: Callable[..., Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Let the model work through the step with tools until it has written a result. Returns the result and what to record."""
    agent = step.agent
    assert agent is not None
    uploads = [Path(output["uploadFolder"]) for output in inputs.get("steps", {}).values() if isinstance(output, dict) and "uploadFolder" in output]
    sandbox = Sandbox(step_dir, uploads, env)
    on_action("working on this machine" + (f", with skill{'s' if len(skills) != 1 else ''} {', '.join(skill.name for skill in skills)}" if skills else ""))
    system = (
        "You carry out one step of a workflow by using the tools you are given. A person reviews your work afterwards, "
        "so report only what the tools actually produced and never invent a result.\n\n"
        f"{sandbox.paths_note()}\n\n"
        "When the work is done, make sure the step's result is a JSON object in result.json in the output folder, "
        "then reply with a short plain summary and stop calling tools."
    )
    if len(env) > 0:
        system += f"\n\nVariables set for your commands: {', '.join(env)}."
    if agent.outputSchema is not None:
        system += f"\n\nresult.json must fit this schema:\n{json.dumps(agent.outputSchema)}"
    for skill in skills:
        system += f"\n\n# Skill: {skill.name}\n{skill.description}\n\n{skill.body}"
    shown = {key: value for key, value in inputs.items()}
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": system},
        {"role": "user", "content": f"{agent.prompt}\n\nInput:\n{json.dumps(shown, indent=2)}"},
    ]
    actions: list[dict[str, Any]] = []
    deadline = time.monotonic() + 60 * (agent.timeoutMinutes or DEFAULT_TIMEOUT_MINUTES)
    final = ""
    for _ in range(MAX_TURNS):
        if time.monotonic() > deadline:
            raise AgentStop(f"{step.id}: ran out of time after {agent.timeoutMinutes or DEFAULT_TIMEOUT_MINUTES} minutes")
        reply = complete(model=model, messages=messages, tools=TOOLS).choices[0].message
        calls = reply.tool_calls or []
        messages.append(reply.model_dump(exclude_none=True))
        if len(calls) == 0:
            final = reply.content or ""
            break
        for call in calls:
            try:
                arguments = json.loads(call.function.arguments or "{}")
                told, record = _use(call.function.name, arguments, sandbox)
            except (ValueError, KeyError, OSError, subprocess.SubprocessError) as error:
                told, record = f"That call failed: {error}", {"tool": call.function.name, "did": "call failed", "outcome": str(error)[:200], "seconds": 0}
            actions.append(record)
            shown = record["did"].replace(str(step_dir), "<output>")
            for number, folder in enumerate(uploads):
                shown = shown.replace(str(folder), f"<uploads {number}>")
            on_action(f"{' '.join(shown.split())[:160]}  ({record['outcome']})")
            messages.append({"role": "tool", "tool_call_id": call.id, "content": told})
    else:
        raise AgentStop(f"{step.id}: stopped after {MAX_TURNS} rounds without finishing")

    result_path = step_dir / "result.json"
    try:
        result = json.loads(result_path.read_text(encoding="utf-8")) if result_path.exists() else None
    except ValueError:
        result = None
    if not isinstance(result, dict):
        raise AgentStop(f"{step.id}: the agent finished without writing a result. It said: {final[:600]}")
    missing = [name for name in (agent.outputSchema or {}).get("required", []) if name not in result]
    if len(missing) > 0:
        raise AgentStop(f"{step.id}: the result is missing {', '.join(missing)}")
    produced = sorted(path.name for path in step_dir.iterdir() if path.is_file() and path.name not in {"input.json", "result.json"})
    details = {
        "ranOn": "this machine",
        "skills": [{"name": skill.name, "sha256": skill.sha256} for skill in skills],
        "actions": actions,
        "filesProduced": produced,
        "summary": final[:2000],
    }
    return result, details
