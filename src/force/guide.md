# Force

Human-in-the-lead AI workflows on your own machine. Run a workflow with a script step, an agent step and a human review, and get a self-contained HTML audit report at the end. No server, no database, no Docker.

Force reads a subset of the [Mediforce](https://mediforce.ai) workflow format, so a workflow written for Force runs on Mediforce.

## Getting started and the home screen

```bash
uv tool install git+https://github.com/Appsilon/appsilon-force
```

Force is not on PyPI yet, so it installs from its repository, which you need access to. `pipx install git+https://github.com/Appsilon/appsilon-force` works too.

```bash
force
```

`force` on its own opens the home screen:

- **Left:** the workflows in your Force folder, with "+ new workflow" at the top. Move up and down to swap between them.
- **Middle:** the steps of the workflow you picked, or a run and what it needs from you.
- **Right:** "waiting for you", the runs that have stopped at a human step. Pick one to read the work and approve it, send it back or reject it. Runs that are still working or have finished are listed there too, dimmed.
- **Bottom:** the shortcuts for the panel you are in. Press `?` for the full list.

![The home screen, with a branching workflow open](screenshots/home.svg)

Force keeps your workflows and their runs in one folder, `~/Force` unless you change it in `force settings`. To work in another folder, such as a project that carries its own workflows, add `--dir`: `force --dir .` uses the folder you are in, and `force --dir ~/study-12 example lab-value-check` copies an example there.

Force remembers every folder you use this way, as a map of names to places under `folders` in its settings file. From then on the workflow list shows the workflows from all of them, each with its folder written underneath, and a workflow's runs are kept in the folder it lives in. New workflows go into your Force folder, or into the `--dir` folder when you gave one. `force folders` lists the map and how many workflows each place holds, and `force folders forget <name>` stops listing one without deleting anything. A folder that has been moved or deleted is skipped and shown as missing.

Files you name when a run starts are still looked up from the folder you are in.

Shortcuts follow the panel: with the workflow list in focus you get run, new, edit, duplicate, ask AI, skills, inputs, title and delete workflow; with the steps in focus you get edit, add, duplicate, move and delete step; with a run in focus you get your decision keys. A key from another panel does nothing.

You can start several runs and keep working while they wait. Changes to a saved workflow are saved as you make them. Tab, shift+Tab and the left and right arrows move between panels, and the panel you are in has a green border. Tab also moves between fields in a form. On the workflow list, `e` takes you into the steps to edit them, `c` duplicates the selected workflow as `<title> copy`, and `x` deletes it after asking you to confirm; past runs and their reports are kept. On the steps, `c` duplicates the selected step.

Esc quits, after asking: press `q` to confirm or Esc again to stay. If a new workflow has not been saved, the same prompt offers to save everything and quit. A run waiting for your review survives quitting: open Force again and it is back in the list, ready for your decision. A run that is still working when you quit carries on in the background: your terminal is free at once, the run keeps going even if you close the terminal window, and it is waiting for you the next time you open Force. Open Force again while it is still going and it is listed as working, with its progress so far. If its background process has died, it is shown as failed. A run that fails while Force is closed is marked failed in its run folder; you are not told at the moment it happens.

To try a bundled example without the home screen, copy it into your Force folder and run it:

```bash
force example adverse-event-triage
```

```bash
force run ~/Force/adverse-event-triage/workflow.wd.json --set listing="events.csv" --open
```

The example reads a small synthetic adverse event listing, summarises it by CTCAE grade, has an agent draft a safety narrative, and then stops for you to approve it, send it back with a comment, or reject it. If a decision needs a comment, Force puts you in the comment box and Enter sends it. Sending it back runs the agent step again.

![A run waiting for review, with the work to check and the decision keys](screenshots/review.svg)

## First run and settings

The first time you run `force` in a terminal it opens the preferences screen: your name for the audit trail, the folder your workflows are kept in, light or dark theme, which model agent steps should use and its key, and whether to open the report after each run. Save with `ctrl+s`. `force settings` opens the same screen whenever you want to change something, and `force settings --show` prints the settings.

Settings live in `~/.config/force/settings.json` (or `$XDG_CONFIG_HOME/force`, or wherever `FORCE_CONFIG_DIR` points). After an upgrade your settings are kept, and anything new takes its default until you change it.

Force never opens the preferences screen when it is not attached to a terminal, so scripts and pipes use the defaults.

## Models

The agent step calls a model from OpenRouter, OpenAI, Anthropic, Google Gemini or a local Ollama, named as `provider/model`. Pick a provider and model in `force settings`; if that provider has no key yet, type one there (hidden as you type) and press Enter to list its models. Type in the box above the model list to narrow it, for example `claude`; if nothing matches, the name you typed is offered as the model, for one the list does not have. The key is saved to `~/.config/force/credentials.json`, readable only by you. A key already set in your shell, such as `OPENROUTER_API_KEY`, is used first. Setting `FORCE_MODEL` overrides the model for one run.

A key is used by Force itself to call the model. It is never given to a script, or to the commands an agent runs.

With no key set, or with `--simulate`, the agent step uses the prepared output in `simulated/<step-id>.json` next to the workflow (`simulated/<step-id>-2.json` for a second attempt after a send-back, if present). The run log and the report both say so.

## Commands

| Command | Does |
|---|---|
| `force` | Opens the home screen: pick, create, edit and run workflows. `--dir <folder>` on any command uses that folder in place of your Force folder |
| `force import <file>` | Converts a Mediforce workflow so it runs on Force, and reports what changed |
| `force settings` | Opens the preferences screen (`--show` prints them instead) |
| `force reset` | Deletes your settings, your saved key and the past runs in your Force folder, so Force starts fresh (`--keep-runs`, `--yes`). Workflows are left alone |
| `force docs` | Opens this guide in your browser |
| `force example [name]` | Lists the bundled examples, or copies one into your Force folder ready to run |
| `force folders` | Lists the folders workflows are kept in; `force folders forget <name>` drops one from the list |
| `force skills` | Lists the skills Force can find and whether their tools are installed (`--workflow <file>`) |
| `force skills install [name]` | Downloads and installs the tools a skill needs, after asking (`--yes`) |
| `force validate <file>` | Checks that a workflow file can run on Force |
| `force run <file>` | Runs it in the terminal, asking for each review decision as a typed answer, and writes the report |
| `force verify <run-folder>` | Checks that the audit trail has not been altered |
| `force report <run-folder>` | Rebuilds the HTML report |

## What a run leaves behind

Runs are kept in the folder their workflow lives in, so for a workflow in your Force folder:

```
~/Force/.force/runs/<run-id>/
  manifest.json   workflow hash, package versions, models used
  audit.jsonl     one event per line, each carrying the hash of the one before
  steps/<step-id>-<attempt>/   input.json, result.json, logs
  report.html
  progress.jsonl  what the home screen reads to follow a run it started
```

![The audit report a run leaves behind](screenshots/report.png)

## Making a workflow

Press `ctrl+n` on the home screen.

- **Start from an example:** the same screen lists the bundled examples. Tab to the list, pick one and press Enter, and Force copies it into your folder with its sample data. You can also just ask, for example "load the lab value example".
- **Describe it:** if a model and key are set, it asks what you want in plain words. The AI draws the workflow, shows its steps, and writes a short summary under the title of what it made (or, after `g`, what it changed). The summary stays until you edit the workflow yourself. From there you can save it, press `g` to ask the AI to change it, or edit any step yourself.
- **Build it by hand:** choosing "build it by hand" at the prompt starts empty. Add script, agent and review steps, then edit, reorder or delete them. A fourth kind, a files step (`f`), asks for files or a folder when a run starts and copies them into the run, for work done on files you hand over. Every action is one key; press `?` to see them.

![The create screen, with the examples to start from](screenshots/create.svg)

![Editing a step](screenshots/step-form.svg)

![The shortcuts for the panel you are in](screenshots/shortcuts.svg)

`ctrl+s` saves a new workflow into its own folder, with the workflow file and a prepared agent output, so it runs straight away even with no model key. A workflow written by hand or by another tool shows in the list and can be run. If it holds something the designer has no form for, it is protected: it runs exactly as written and cannot be edited by accident. Press `u` on it to unlock it. Force shows what the rewrite changes (for example, a review with its own choices gets approve, send back and reject), and when you agree it rewrites the workflow so every step is editable and keeps the original beside it as `workflow.original.json`. A workflow with a step that has no equivalent at all stays protected.

![Unlocking a protected workflow: what the rewrite changes, before you agree](screenshots/unlock.svg)

## Branching

Steps run top to bottom unless a step says otherwise. To branch, edit a step and fill in "where next", one rule per line:

```
output.highest_grade >= 3 -> Draft Safety Narrative
otherwise -> Log Routine Events
```

A step can fork two ways at most: one condition, and otherwise. Force refuses a second condition in the step form, will not save a workflow that has one, and tells the AI the same; for a three-way decision, fork once and put the second decision on a later step. A workflow from elsewhere with a wider fork still runs, but is protected until you unlock it, which keeps only the first condition. When the condition is not true, the "otherwise" line applies, or the next step in the list when there is none. A line with no condition, such as `-> Final Summary`, always applies; put it on the last step of a branch to skip ahead and rejoin the main path. Use `done` as the target to finish the workflow there.

A condition can use the step's own result as `output.<field>` and the run's inputs as `variables.<name>`, with `==`, `!=`, `>`, `>=`, `<`, `<=`, `&&`, `||`, `!` and brackets. It cannot look at the result of an earlier step, so put the condition on the step that produces the value. A review step takes one line with no condition: where to go after approval.

In the step list, a step that branches is followed by its branches side by side, each a column of smaller cards headed by its condition, and the list returns to full width where they rejoin. Up and down move along a branch, left and right move between branches, and at the outer edge left and right change panel as usual. Branches that do not sit neatly between the deciding step and a rejoin point, such as a jump backwards, are shown as rules written under the step instead. The AI adds branches when your description calls for them. These are stored as `when` conditions on transitions, the same as Mediforce.

## Giving a workflow its inputs

A workflow can list what it needs from you, such as a few words, a file path or a study id. In the designer, pressing `i` edits that list, and the AI adds inputs itself when your description calls for them. They are stored as `triggerInput`, the same field Mediforce uses.

When you run a workflow that lists inputs, Force asks for them before the first step: in a short form on the home screen, or as typed answers with `force run`. You can also give them up front:

```bash
force run workflow.wd.json kahwa coffee cafe
```

```bash
force run workflow.wd.json --set words="kahwa coffee cafe"
```

```bash
force run workflow.wd.json --input values.json
```

Values after the file name fill the listed inputs in order, and anything left over joins the last one. Scripts read inputs under `input` in the file named by `FORCE_INPUT`; agents see them under `input` too. The inputs are shown in the audit report.

## Showing an agent your data

Name a file or folder and the agent sees what is in it. This works in three places:

- **Describing a workflow:** write the path in your description, such as `triage the events in data/` or `@data/events.csv`. The AI is shown the folder listing and the start of each file, so it draws a workflow that fits your data.
- **An agent step's instructions:** a path written in the prompt is read when the step runs.
- **An input:** if the value you give an input is a path, the agent step is shown that file or folder.

Paths are looked up from the folder you opened Force in, then from the workflow's own folder. A word counts as a path when it has a slash, a dot, or starts with `@` or `~`, and exists on disk.

What gets sent is limited: text files only, the first 6,000 characters of each and 30,000 in total, and never hidden files or anything under a hidden folder (so not `.env` or your Force settings). The files an agent was shown are recorded in the audit trail with a hash of each. Script steps are not given file contents; a script opens the path itself.

## Skills: agents that run commands and call APIs

A skill is a folder holding a `SKILL.md`: instructions for doing one job, such as running a validation tool or calling a service. It is the same format Mediforce and Claude Code use, so a skill written for either works here.

Give an agent step a skill and it stops being a single question to the model. The agent works through the job with four tools until it has written its result:

- **Run a command** on your machine, in a work folder inside the run.
- **Read a file** and **write a file**.
- **Call a web API** over http or https.

To use one, name it on the step: in the step form's "skills" box, which lists the skills found, or as `agent.skills` in the workflow file. Force finds skills in these places, nearest first:

- `skills/<name>/SKILL.md` beside the workflow, or in the folder you run Force from
- `.claude/skills` and `.agents/skills` in that folder
- `skills/` under Force's settings folder
- the folders other AI tools keep theirs in: `~/.claude/skills` (Claude Code), `~/.agents/skills` (shared by several tools) and `~/.codex/skills` (Codex)

Force only reads the other tools' folders; it never changes them. A skill found there is used only by a step that names it, so your personal skills are never handed to a step you did not choose them for. A skill written for another tool may rely on features Force does not have; Force uses its instructions and nothing more.

On the home screen, press `k` on the workflow list to see every skill Force found: where it came from, what it tells the agent, the `force.toml` that says what its tools are, and whether they are installed. `i` there installs a skill's tools after showing you what will be downloaded. The AI designer is told which skills exist and gives one to a step when your description calls for it; it never writes a `force.toml`.

![The skills view: a skill's instructions, what its tools are, and whether they are installed](screenshots/skills.svg)

```
my-workflow/
  workflow.wd.json
  skills/
    cdisc-core/
      SKILL.md
```

What to know before you run one:

- **Commands run as you, on your machine:** there is no container and no sandbox. An agent with a skill can do anything you can do in a terminal. Only use skills and workflows you trust.
- **Everything it does is recorded:** each command, file and API call goes into the audit trail with its outcome, along with a hash of every skill used, and shows in the run log as it happens.
- **Your model key is never given to the commands:** other secrets reach them only if the workflow asks: list them under `env` in the workflow file, as `"CDISC_LIBRARY_API_KEY": "{{CDISC_LIBRARY_API_KEY}}"`, and Force fills the value from your shell environment. In an API call the agent writes `{{NAME}}` and Force puts the value in, so the model never sees it.
- **The tools a skill expects must be installed:** A skill is only instructions; it does not bring its tool with it. A skill can say what it needs so Force installs it for you, which the next section covers. A skill written for a container may also name paths such as `/opt/core` or `/output`; Force tells the agent where the run's output and uploaded files really are.
- **It costs more:** A step like this makes many model calls, not one. `agent.timeoutMinutes` limits how long it may work (30 by default).

With no model key, or with `--simulate`, the step uses its prepared output like any other agent step and runs nothing.

## Skill environments: installing what a skill needs

A skill can state the tool it needs in a `force.toml` beside its `SKILL.md`. Force then installs that tool once, into a folder of its own, and every run of the skill uses it.

```toml
# skills/cdisc-core/force.toml
python = "3.12"
requirements = "requirements.txt"
stands_in_for = "/opt/core"

[source]
git = "https://github.com/verisianHQ/cdisc-rules-engine"
ref = "v1.0.0"
```

- **`python`:** the Python version the tool needs. Force fetches it if you don't have it.
- **`source`:** a git repository to download, with `ref` naming the tag or branch. Leave it out for a tool that is only Python packages.
- **`requirements`:** a requirements file inside the download to install.
- **`packages`:** Python packages to install, as a list, with or without a download.
- **`stands_in_for`:** the path the skill's instructions use for the tool. The agent is told to use the installed folder wherever the instructions say that path.

Nothing is installed without you asking. `force skills` lists the skills Force can find and whether each one's tools are installed. `force skills install` shows what it will download and install, asks you to confirm, and does it. Add `--workflow <file>` to either command to include skills kept beside a workflow elsewhere.

```bash
force skills install cdisc-core
```

A run that uses a skill whose tools are not installed stops at that step and tells you the command to run. On the home screen, starting such a run opens the skills view instead, so you can read what would be installed and install it.

What this gives you:

- **Each skill has its own copy:** two skills can need different Python versions and different packages without affecting each other or your own Python.
- **A change makes a new environment:** the folder is named after a hash of `force.toml`, so editing the file, for example to move to a newer version of the tool, installs a fresh copy and leaves the old one alone.
- **The run records it:** the audit trail stores that hash with the tool's source and version, so a run shows exactly which tool produced its result.

Environments are kept in `~/.cache/force/envs` (or `$XDG_CACHE_HOME/force`, or wherever `FORCE_CACHE_DIR` points) and can be deleted at any time; Force installs them again when asked. Installing needs `uv`, and `git` when there is a download.

This keeps tools apart, not behaviour: a skill's commands still run as you. Installing a skill's tools also downloads and runs code from the source it names, so only install skills you trust.

If you already have a tool installed, you can point Force at it instead by setting `FORCE_PATHS="/opt/core=/path/to/the/tool"` when you run.

## Isolation model

This is what Force keeps apart and what it does not. Everything in the first list works the same way on macOS, Linux and Windows, because it is done by Force itself and not by the operating system.

What is kept apart:

- **Runs:** every run has its own folder, and every step attempt its own folder inside it. A step's commands start in a work folder there.
- **Inputs:** files given to an upload step are copied into the run and hashed, so a run works on its own copy and the originals are not changed by it.
- **Your model key:** it is used by Force to call the model and is never placed in the environment of a script or of an agent's commands.
- **Other secrets:** a command sees one only if the workflow lists it under `env`. In an API call the model writes `{{NAME}}` and Force fills in the value. If a command prints a secret, Force puts `{{NAME}}` back in its place before the model sees the output.
- **What the model is shown:** only the step's inputs, earlier results and the files you named. Hidden files and folders are never sent.
- **The record:** every command, file and API call is written to the run's audit trail, with a hash of each skill used.

What is not kept apart:

- **Your files:** scripts and agent commands run as you. They can read and change anything you can, anywhere on the machine.
- **The network:** commands and API calls can reach any address.
- **Your shell's other variables:** apart from the model key, a command sees the environment Force was started in.
- **Installed software, mostly:** a skill with a `force.toml` gets its tool in a folder of its own. Everything else a command reaches for, such as `git` or `jq`, is whatever is on your machine, in the version you have.

So the rule is the same as for any script you run yourself: only run workflows and skills you trust, and read a skill before you use it.

Force has no sandbox, by design. It runs your workflows the way you would run them yourself in a terminal, with no container and no operating-system sandbox around them, and it behaves the same on every system because of that. What it gives you in place of a sandbox is a person in the lead and a full record: a human reviews the work, and the audit trail shows every action that produced it.

Two things differ by system. Agent commands are run with `bash`, so on Windows they need Git Bash or WSL. Saved model keys are kept in a file only you can read on macOS and Linux; on Windows the file relies on your user profile's own protection.

## What an agent step must return

An agent step can list the fields its reply must have, as `agent.outputSchema` in the workflow file. This is the same field Mediforce uses. In the designer, an agent step's form has a "What it must return" box, one field per line as `name (type): what it is`, and the AI fills it in when it draws a workflow.

Force checks every agent reply before the run continues: the listed fields must be there with the right types, and `confidence` (0 to 1) and `confidence_rationale` are always required. If a reply does not fit, the model is told what was wrong and gets one more try; after that the step fails with the reason.

## Bringing a workflow from Mediforce

`force import` reads a Mediforce workflow file and writes a folder Force can run: the workflow, its skills, and a report of what changed.

```bash
force import path/to/workflow.wd.json
```

Keep the workflow's skills in a `skills/` folder beside the file, or one level up, which is where a Mediforce app keeps them. Force copies them into the new folder and tells you whether their tools are installed, with the command to install them if not.

When every step is one the designer has a form for, the result opens in the designer like a workflow made in Force, so you can edit it. The report lists anything left out on the way, such as a step's own model. Each step lands in one of four groups:

- **Runs as is:** file-upload steps, review steps, inline scripts, commands that need no container, and agent steps, which keep their prompt and skills. An inline script written for Mediforce reads `/output/input.json` and writes to `/output`; Force points both at the run's own folder, so the script runs unchanged. A step that uses a registered agent gets the skills found beside the file.
- **Runs with less:** an agent step loses tool servers and its container image. Its commands run on your machine, so its skill's tools must be installed here.
- **Becomes a manual step:** forms, routing decisions, cowork sessions, built-in actions and container-bound scripts turn into a step where you do the work outside Force and then choose how to continue. A workflow with one of these runs, and is protected until you unlock it with `u`.
- **Added by Force:** where Mediforce reviews an agent's work implicitly, Force adds that review as its own step.

What changes on the way in:

- **Uploads:** Force asks for the files, as a folder or file paths, when the run starts. Sending a run back to the upload step reads the same place again, so correct the files there first.
- **Reviews:** a review that had only approve and send back gains a Reject choice.
- **Environment:** variables the workflow passes to its commands are kept and filled from your shell. Model settings are left out, because Force uses the model and key in your settings.
- **Roles:** dropped. Whoever runs Force is the reviewer.
- **Inputs:** kept, so Force asks for them when a run starts.

If the file you import sits loose in a folder Force lists, only the imported copy is shown, not both.

The import also prints, and saves in the report:

- **Warnings:** agent steps that have no model key to run with, a registered agent whose skills were not found, and any fan-out. Force does not support fan-out; where Mediforce starts several steps at once, Force follows only the first.
- **A migration guide:** numbered instructions for each container-bound script (how to make it run locally) and each form (how to pass its fields with `--input`). For forms it also writes an example input file to fill in.

Force reads Mediforce's `when` conditions on transitions and its inline scripts (Python, Bash, JavaScript, R) directly. `force run` also accepts a Mediforce workflow file without importing it when all its steps are ones Force has, but it is then protected on the home screen until you unlock it.
