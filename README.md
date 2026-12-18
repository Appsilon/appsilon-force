[![CI](https://github.com/Appsilon/appsilon-force/actions/workflows/ci.yml/badge.svg)](https://github.com/Appsilon/appsilon-force/actions/workflows/ci.yml)
[![Docs](https://github.com/Appsilon/appsilon-force/actions/workflows/docs.yml/badge.svg)](https://force.mediforce.ai)
![Python 3.10 to 3.13](https://img.shields.io/badge/python-3.10%20to%203.13-3776ab.svg)
![macOS, Linux and Windows](https://img.shields.io/badge/runs%20on-macOS%20%7C%20Linux%20%7C%20Windows-64748b.svg)

[![Force by Appsilon. AI workflows with a person in the lead.](src/force/screenshots/banner.png)](https://force.mediforce.ai)

[Docs](https://force.mediforce.ai) | [Install And Run](#install-and-run) | [How It Works](#how-it-works) | [Try An Example](#try-an-example) | [Commands](#commands) | [Mediforce](https://mediforce.ai)

# Force

AI workflows with a person in the lead, on your own machine. No server, no database, no Docker.

![The home screen, with a branching workflow open](src/force/screenshots/home.svg)

## Install And Run

```bash
uv tool install git+https://github.com/Appsilon/appsilon-force
```

```bash
force
```

The first run asks for your name and which model to use. Without a model key, agent steps return a canned sample answer so you can try the flow; the run is marked as such.

## How It Works

### 1. Describe A Workflow, Or Build It By Hand

Tell the AI what you want and it draws the steps, or start from an example and add steps yourself. A workflow is made of files you hand over, scripts, AI agent steps and human reviews, with forks where the path depends on a result.

![The create screen, with the examples to start from](src/force/screenshots/create.svg)

### 2. Run It, And Decide At Each Review

A run stops at every review and waits for you. You see the work, then approve, send it back with a comment, or reject. Quit whenever you like: the run carries on in the background and is waiting when you come back.

![A run waiting for review, with the work to check and the decision keys](src/force/screenshots/review.svg)

### 3. Keep The Record

Every run leaves a tamper-evident audit trail and one self-contained HTML report: who decided what, what each step produced, and which model and files were used.

![The audit report a run leaves behind](src/force/screenshots/report.png)

## Also In The Box

- **Skills:** give an agent step a skill and it runs commands, reads and writes files and calls APIs, with every action recorded. Each skill can bring its own tools, installed once and kept apart from the rest of your machine.
- **Mediforce workflows:** `force import` brings one in, with its skills, as a workflow you can run. One the designer can't fully show is protected until you press `u`; Force then says what the rewrite changes and keeps the original.
- **Your folders:** workflows and runs live in `~/Force`. `force --dir <folder>` uses another folder, and Force lists its workflows from then on.

![The skills view: a skill's instructions, what its tools are, and whether they are installed](src/force/screenshots/skills.svg)

## Try An Example

```bash
force example lab-value-check
```

```bash
force
```

Pick "Lab Value Check", press `ctrl+r`, type `labs.csv` and press `ctrl+s`. `force example` on its own lists the bundled examples. Each comes with sample data.

## Commands

| Command | Does |
|---|---|
| `force` | Opens the home screen |
| `force run <file>` | Runs a workflow in the terminal |
| `force example [name]` | Lists the examples, or copies one out |
| `force import <file>` | Brings in a Mediforce workflow |
| `force folders` | Lists the folders your workflows are in |
| `force skills` | Lists skills and installs their tools |
| `force settings` | Changes your name, theme, model and key |
| `force docs` | Opens the full guide |

## Docs

The guide is at [force.mediforce.ai](https://force.mediforce.ai), and `force docs` opens the same page offline in your browser. It is built from [src/force/guide.md](src/force/guide.md); edit that file when behaviour changes.

## Develop

```bash
uv tool install --editable .
```

```bash
uv run pytest -q
```

```bash
uv run --with pillow python scripts/screenshots.py
```

The last command regenerates the screenshots after a change to the interface. A change that adds or fixes something also needs a line under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md); the checks fail without one.
