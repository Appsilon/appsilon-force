from __future__ import annotations

import json
import shutil
import sys
import webbrowser
from pathlib import Path
from typing import Any, Optional

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from force.audit import read_events, verify_chain
from force.brand import GREEN, print_banner
from force.config import (
    apply_credentials,
    default_reviewer_name,
    get_app_version,
    get_backup_path,
    get_config_path,
    get_credentials_path,
    load_credentials,
    get_settings,
    load_config,
    needs_setup,
    reviewer_name,
    save_config,
    upgraded_from,
)
from force.definition import Step, WorkflowDefinition, find_problems, load_definition
from force.engine import run_workflow
from force.inputs import InputError, collect, from_arguments, from_assignments
from force.importer import ADDED, MANUAL, REDUCED, RUNS, import_workflow, report_markdown
from force.executors import _model_key_is_available as model_key_is_available
from force.new import write_workflow
from force.report import write_report

app = typer.Typer(
    add_completion=False,
    invoke_without_command=True,
    help="Force: run a workflow with agent, script and human-review steps on your own machine and get an audit report.",
)
console = Console(highlight=False)


def _is_interactive() -> bool:
    return sys.stdin.isatty() and sys.stdout.isatty()


def _show_version(requested: bool) -> None:
    if requested is True:
        typer.echo(f"force {get_app_version()}")
        raise typer.Exit()


@app.callback()
def _startup(
    context: typer.Context,
    show_version: bool = typer.Option(False, "--version", callback=_show_version, is_eager=True, help="Show the version"),
) -> None:
    apply_credentials()
    if context.invoked_subcommand is None and not _is_interactive():
        typer.echo(context.get_help())
        raise typer.Exit()
    if context.invoked_subcommand in ("settings", "reset") or not _is_interactive():
        return
    config = load_config()
    if needs_setup(config):
        _first_run(config)
    elif upgraded_from(config) is not None:
        save_config({**config, "app_version": get_app_version()})
    if context.invoked_subcommand is None:
        _open_home()


def _first_run(config: dict[str, Any]) -> None:
    """Open the preferences screen once, so a new person picks a name and model before anything runs."""
    from force.preferences import PreferencesApp, save_preferences

    console.print("Welcome to Force. Choose your settings to begin; you can change them later with [bold]force settings[/bold].")
    starting = {**get_settings(config), "reviewer_name": get_settings(config)["reviewer_name"] or default_reviewer_name()}
    outcome = PreferencesApp(starting).run()
    save_preferences(outcome if outcome is not None else {"settings": starting, "api_key": None})


def _open_home(start_new: bool = False, prompt: str = "", folder: Optional[Path] = None, manual: bool = False) -> None:
    from force.ai import generate_draft, generation_model
    from force.app import HomeApp

    model = None if manual is True else generation_model(get_settings(load_config()))
    generator = None if model is None else (lambda request, previous: generate_draft(request, previous, model))
    HomeApp(generator=generator, model_label=model or "", start_new=start_new, initial_prompt=prompt, new_folder=folder).run()


def _load_or_exit(file: Path) -> tuple[WorkflowDefinition, str]:
    if not file.exists():
        console.print(f"[red]No such file:[/red] {file}")
        raise typer.Exit(1)
    definition, definition_hash = load_definition(file)
    problems = find_problems(definition)
    if len(problems) > 0:
        console.print(f"[red]{file.name} cannot run on Force:[/red]")
        for problem in problems:
            console.print(f"  - {problem}")
        raise typer.Exit(1)
    return definition, definition_hash


def _step_lookup(definition: WorkflowDefinition) -> dict[str, dict[str, str]]:
    return {
        step.id: {"name": step.name, "description": step.description, "executor": step.executor}
        for step in definition.steps
    }


def _print_progress(event: str, step: Step, details: dict[str, Any]) -> None:
    if event == "started":
        attempt = details.get("attempt", 1)
        suffix = f" (attempt {attempt})" if attempt > 1 else ""
        console.print(f"[bold {GREEN}]>[/bold {GREEN}] [bold]{step.name}[/bold] [dim]{step.executor}{suffix}[/dim]")
        return
    if event == "action":
        console.print(Text(f"  {details.get('text')}", style="dim"))
        return
    if event == "failed":
        console.print(f"  [red]failed:[/red] {details.get('error')}")
        return
    if event == "stopped":
        console.print("  [yellow]stopped:[/yellow] the review was closed without a decision")
        return
    notes: list[str] = [f"{details.get('durationSeconds')}s"]
    if details.get("simulated") is True:
        notes.append("simulated agent, no model key found")
    if details.get("confidence") is not None:
        notes.append(f"confidence {details['confidence']}")
    verdict = details.get("result", {}).get("verdict") if len(step.verdicts) > 0 else None
    if verdict is not None:
        notes.append(f"decision: {verdict}")
    console.print(f"  [{GREEN}]done[/{GREEN}] [dim]{', '.join(notes)}[/dim]")


@app.command()
def docs(
    no_open: bool = typer.Option(False, "--no-open", help="Write the page and print where it is, without opening it"),
) -> None:
    """Open the guide in your browser."""
    from force.docs import open_docs, write_docs

    path = write_docs() if no_open is True else open_docs()
    console.print(f"Docs: {path}")


@app.command()
def example(
    name: Optional[str] = typer.Argument(None, help="Which example to copy; leave out to list them"),
    folder: Optional[Path] = typer.Option(None, "--folder", help="Where to put it (defaults to a folder named after the example)"),
) -> None:
    """List the bundled example workflows, or copy one into your folder ready to run."""
    from force.examples import EXAMPLES, find_example, write_example

    if name is None:
        for entry in EXAMPLES:
            console.print(f"[bold]{entry.slug}[/bold]  {entry.summary}")
        console.print("\nCopy one with: force example <name>")
        return
    chosen = find_example(name)
    if chosen is None:
        console.print(f"No example called '{name}'. Run 'force example' to list them.")
        raise typer.Exit(1)
    target = folder or Path(chosen.slug)
    if target.exists() and any(target.iterdir()):
        console.print(f"{target} already exists and is not empty. Choose another place with --folder.")
        raise typer.Exit(1)
    workflow_path = write_example(chosen, target)
    values = " ".join(f'--set {key}="{value}"' for key, value in chosen.try_with.items())
    console.print(f"Wrote {chosen.draft.title} to {target}.")
    console.print(f"Run it with: force run {workflow_path} {values}")
    console.print("Or run 'force' here to see it on the home screen.")


skills_app = typer.Typer(help="See the skills Force can find, and install the tools they need.", invoke_without_command=True)
app.add_typer(skills_app, name="skills")


def _found_skills(workflow: Optional[Path]) -> dict[str, Any]:
    from force.agentic import find_skills

    return find_skills(workflow.resolve().parent if workflow is not None else Path.cwd())


@skills_app.callback()
def skills(
    context: typer.Context,
    workflow: Optional[Path] = typer.Option(None, "--workflow", help="Also look beside this workflow file"),
) -> None:
    """List the skills Force can find and whether each one's tools are installed."""
    context.obj = workflow
    if context.invoked_subcommand is not None:
        return
    found = _found_skills(workflow)
    if len(found) == 0:
        console.print("No skills found. Put one at skills/<name>/SKILL.md beside your workflow or in this folder.")
        return
    for skill in found.values():
        environment = skill.environment
        state = "needs no tools" if environment is None else "tools installed" if environment.ready else "tools not installed"
        console.print(f"[bold]{skill.name}[/bold]  [dim]{state}[/dim]")
        console.print(Text(f"  {skill.description}", style="dim"))


@skills_app.command("install")
def skills_install(
    context: typer.Context,
    name: Optional[str] = typer.Argument(None, help="Which skill; leave out for every skill that needs tools"),
    assume_yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before downloading and installing"),
) -> None:
    """Download and install the tools a skill needs, into a folder of their own."""
    from force.environments import SkillSetupError, install

    found = _found_skills(context.obj)
    if name is not None and name not in found:
        console.print(f"No skill called '{name}'. Run 'force skills' to list them.")
        raise typer.Exit(1)
    try:
        wanted = [skill.environment for skill in found.values() if (name is None or skill.name == name) and skill.environment is not None]
    except Exception as error:
        console.print(str(error))
        raise typer.Exit(1)
    pending = [environment for environment in wanted if environment.ready is False]
    if len(pending) == 0:
        console.print("Nothing to install." if len(wanted) == 0 else "Already installed.")
        return
    for environment in pending:
        console.print(f"[bold]{environment.skill}[/bold] will:")
        for line in environment.plan():
            console.print(Text(f"  - {line}"))
        console.print(Text(f"  into {environment.path}", style="dim"))
    console.print("This downloads and runs code from the sources above. Only continue if you trust them.")
    if assume_yes is False and typer.confirm("Install?", default=False) is False:
        raise typer.Exit(1)
    for environment in pending:
        try:
            install(environment, lambda text: console.print(Text(f"  {text}…", style="dim")))
        except SkillSetupError as error:
            console.print(f"[red]{environment.skill} failed:[/red] {error}")
            raise typer.Exit(1)
        console.print(f"[{GREEN}]{environment.skill} is ready.[/{GREEN}]")


@app.command()
def reset(
    runs_dir: Path = typer.Option(Path(".force/runs"), "--runs-dir", help="The run folders to delete"),
    keep_runs: bool = typer.Option(False, "--keep-runs", help="Delete the settings only"),
    assume_yes: bool = typer.Option(False, "--yes", "-y", help="Do not ask before deleting"),
) -> None:
    """Delete your settings, saved keys and past runs, so Force starts fresh."""
    targets = [path for path in (get_config_path(), get_backup_path(), get_credentials_path()) if path.exists()]
    if keep_runs is False and runs_dir.exists():
        targets.append(runs_dir.resolve())
    if len(targets) == 0:
        console.print("Nothing to reset. Force is already fresh.")
        return

    console.print("This deletes:")
    for target in targets:
        console.print(f"  - {target}")
    if assume_yes is False and typer.confirm("Delete these?", default=False) is False:
        console.print("Nothing was deleted.")
        raise typer.Exit(1)

    for target in targets:
        if target.is_dir():
            shutil.rmtree(target)
        else:
            target.unlink()
    console.print(f"[{GREEN}]Reset.[/{GREEN}] The next command opens the preferences screen.")


@app.command()
def new(
    folder: Optional[Path] = typer.Argument(None, help="Folder to create (defaults to the workflow's name)"),
    manual: bool = typer.Option(False, "--manual", help="Build the workflow by hand, without the AI"),
    prompt: Optional[str] = typer.Option(None, "--prompt", help="Describe the workflow, to start the AI with"),
) -> None:
    """Create a workflow: describe it and let the AI draw it, or build it by hand."""
    if not _is_interactive():
        console.print("[red]force new needs a terminal,[/red] because it opens the workflow designer.")
        raise typer.Exit(1)
    _open_home(start_new=True, prompt=prompt or "", folder=folder, manual=manual)


@app.command("import")
def import_command(
    file: Path = typer.Argument(..., help="A Mediforce workflow definition file"),
    output: Optional[Path] = typer.Option(None, "--output", "-o", help="The folder to write the Force workflow into (defaults to one named after it)"),
) -> None:
    """Convert a Mediforce workflow into a folder Force can run, with its skills, and report what changed."""
    from force.agentic import find_skills

    if not file.exists():
        console.print(f"[red]No such file:[/red] {file}")
        raise typer.Exit(1)
    found = find_skills(file.resolve().parent)
    beside = [name for name, skill in found.items() if skill.beside_workflow]
    result = import_workflow(json.loads(file.read_text(encoding="utf-8")), beside)
    converted = result.workflow
    folder = output if output is not None else Path(str(converted["name"]))
    if folder.exists() and any(folder.iterdir()):
        console.print(f"{folder} already exists and is not empty. Choose another place with --output.")
        raise typer.Exit(1)
    output_path = write_workflow(folder, converted)
    stem = "workflow"
    report_path = folder / "import-report.md"
    for name in result.skills:
        if name in found and not (folder / "skills" / name).exists():
            shutil.copytree(found[name].path.parent, folder / "skills" / name)
    title = str(converted.get("title", converted["name"]))

    current = get_settings(load_config())
    used_models = sorted({str(current["model"])} if current["model"] != "" else {model for model in result.agent_models})
    without_key = [model for model in used_models if not model_key_is_available(model)]
    if len(result.agent_models) > 0 and (len(without_key) > 0 or len(used_models) == 0):
        named = ", ".join(model for model in without_key if model != "") or "no model is named"
        result.warnings.insert(
            0,
            f"{len(result.agent_models)} agent step(s) need a model key and none is set ({named}). "
            "They will stop the run until you choose a model and key in 'force settings'.",
        )
    if len(result.agent_models) > 0:
        result.warnings.append(
            "Mediforce names models the OpenRouter way. Check the model in 'force settings' before running."
        )
    report_path.write_text(report_markdown(title, result), encoding="utf-8")

    table = Table(title=f"Import: {title}", title_justify="left", header_style="bold")
    table.add_column("Step")
    table.add_column("On Force")
    table.add_column("Why", overflow="fold")
    colours = {RUNS: GREEN, ADDED: GREEN, REDUCED: "yellow", MANUAL: "red"}
    for note in result.notes:
        table.add_row(note.name, f"[{colours.get(note.outcome, 'white')}]{note.outcome}[/]", note.reason)
    console.print(table)

    for warning in result.warnings:
        console.print(f"[bold yellow]Warning:[/bold yellow] {warning}")
    for entry in result.general:
        console.print(f"[dim]Note:[/dim] {entry}")

    if len(result.guides) > 0:
        console.print("\n[bold]Migration guide[/bold]")
        for guide in result.guides:
            console.print(f"\n[bold {GREEN}]{guide.step_name}[/bold {GREEN}]  {guide.summary}")
            for position, action in enumerate(guide.actions, start=1):
                console.print(f"  {position}. {action}")

    written = [f"Workflow: {output_path}", f"Report:   {report_path}"]
    if len(result.input_template) > 0:
        input_path = output_path.with_name(f"{stem}.input.example.json")
        input_path.write_text(json.dumps(result.input_template, indent=2) + "\n", encoding="utf-8")
        written.append(f"Input:    {input_path}  (fill this in for the form fields)")

    counts = {outcome: sum(1 for note in result.notes if note.outcome == outcome) for outcome in (RUNS, REDUCED, MANUAL, ADDED)}
    console.print(
        f"\n{counts[RUNS]} run as is, {counts[REDUCED]} run with less, "
        f"{counts[MANUAL]} became manual steps, {counts[ADDED]} added."
    )
    for line in written:
        console.print(line)
    copied = find_skills(folder.resolve())
    for name in result.skills:
        skill = copied.get(name)
        if skill is None:
            console.print(f"[bold yellow]Skill {name} was not found.[/bold yellow] Put it at {folder / 'skills' / name / 'SKILL.md'}.")
        elif skill.environment is None:
            console.print(f"Skill {name}: copied. It says nothing about the tools it needs, so they must already be on this machine.")
        elif skill.environment.ready:
            console.print(f"Skill {name}: copied, and its tools are installed.")
        else:
            console.print(f"Skill {name}: copied. Install its tools with: [bold]force skills --workflow {output_path} install {name}[/bold]")
    console.print("It opens in the designer: run [bold]force[/bold] here." if result.editable else "It is run-only on the home screen.")
    console.print(f"Run it with: [bold]force run {output_path}[/bold]")


@app.command()
def settings(
    show: bool = typer.Option(False, "--show", help="Print the settings instead of opening the editor"),
) -> None:
    """Edit your preferences, or print them with --show."""
    config = load_config()
    current = get_settings(config)
    if show is False and _is_interactive():
        from force.preferences import PreferencesApp, save_preferences

        outcome = PreferencesApp(current).run()
        if outcome is None:
            console.print("No changes saved.")
            return
        save_preferences(outcome)
        console.print(f"[{GREEN}]Preferences saved.[/{GREEN}]")
        return
    console.print(f"Settings file: {get_config_path()}")
    for name, value in current.items():
        console.print(f"  {name}: {value if value != '' else '(not set)'}")
    saved_keys = sorted(load_credentials().keys())
    console.print(f"Saved keys: {', '.join(saved_keys) if len(saved_keys) > 0 else 'none'}")


@app.command()
def validate(file: Path = typer.Argument(..., help="Workflow definition file")) -> None:
    """Check that a workflow file can run on Force."""
    definition, _ = _load_or_exit(file)
    console.print(f"[{GREEN}]Valid.[/{GREEN}] {definition.title or definition.name}: {len(definition.steps)} steps.")


@app.command()
def run(
    file: Path = typer.Argument(..., help="Workflow definition file"),
    values: Optional[list[str]] = typer.Argument(None, help="Input values, in the order the workflow lists them"),
    input_file: Optional[Path] = typer.Option(None, "--input", help="JSON file passed to the run as its input"),
    assignments: Optional[list[str]] = typer.Option(None, "--set", help="One input as name=value (repeatable)"),
    simulate: bool = typer.Option(False, "--simulate", help="Use prepared agent output and call no model"),
    plain: bool = typer.Option(False, "--plain", help="Ask for inputs with plain prompts, not the form"),
    runs_dir: Path = typer.Option(Path(".force/runs"), "--runs-dir", help="Where run folders are written"),
    open_report: Optional[bool] = typer.Option(None, "--open/--no-open", help="Open the audit report when done"),
) -> None:
    """Run a workflow, stopping at each human review, and write the audit report."""
    definition, definition_hash = _load_or_exit(file)
    current = get_settings(load_config())
    print_banner(console, get_app_version())
    console.print(f"[bold]{definition.title or definition.name}[/bold]")

    fields = definition.triggerInput
    try:
        provided: dict[str, Any] = json.loads(input_file.read_text(encoding="utf-8")) if input_file is not None else {}
        provided.update(from_assignments(assignments or []))
        provided.update(from_arguments(fields, values or []))
        if len(fields) == 0 and len(values or []) > 0:
            console.print(
                "[yellow]This workflow lists no inputs, so its steps may ignore those values. "
                "They are passed as input.args.[/yellow]"
            )
        collected = collect(
            definition.title or definition.name, fields, provided, _is_interactive(), plain, str(current["theme"])
        )
    except InputError as error:
        console.print(f"[red]{error}[/red]")
        if len(fields) > 0:
            console.print("Inputs this workflow lists:")
            for field in fields:
                console.print(f"  - {field.name}: {field.description}")
        raise typer.Exit(1)
    if collected is None:
        console.print("Run cancelled. Nothing was started.")
        raise typer.Exit(1)
    workflow_input = collected
    for name, value in workflow_input.items():
        console.print(f"  [dim]{name}:[/dim] {value}")
    run_dir = run_workflow(
        definition=definition,
        definition_hash=definition_hash,
        workflow_path=file,
        runs_dir=runs_dir,
        workflow_input=workflow_input,
        simulate=simulate,
        reviewer=reviewer_name(current),
        model_override=str(current["model"]),
        on_progress=_print_progress,
    )
    report_path = write_report(run_dir, _step_lookup(definition))
    status = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))["status"]
    console.print(f"\nOutcome: [bold]{status}[/bold]")
    console.print(f"Run folder: {run_dir}")
    console.print(f"Audit report: {report_path}")
    should_open = open_report if open_report is not None else (current["open_report"] is True and _is_interactive())
    if should_open is True:
        webbrowser.open(report_path.resolve().as_uri())
    if status == "failed":
        raise typer.Exit(1)


@app.command()
def verify(run_dir: Path = typer.Argument(..., help="A run folder")) -> None:
    """Check that a run's audit trail has not been altered."""
    events = read_events(run_dir / "audit.jsonl")
    if verify_chain(events) is True:
        console.print(f"[{GREEN}]Intact.[/{GREEN}] {len(events)} events, head hash {events[-1]['hash'][:16]}.")
        return
    console.print("[red]Broken.[/red] The audit trail was changed after it was written.")
    raise typer.Exit(1)


@app.command()
def report(
    run_dir: Path = typer.Argument(..., help="A run folder"),
    open_report: bool = typer.Option(False, "--open", help="Open the audit report in the browser"),
) -> None:
    """Rebuild the HTML audit report for a run."""
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    workflow_file = Path(manifest["workflowFile"])
    lookup = _step_lookup(load_definition(workflow_file)[0]) if workflow_file.exists() else {}
    report_path = write_report(run_dir, lookup)
    console.print(f"Audit report: {report_path}")
    if open_report is True:
        webbrowser.open(report_path.resolve().as_uri())
