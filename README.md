# Force

AI workflows with a person in the lead, on your own machine. No server, no database, no Docker.

![The home screen, with a branching workflow open](src/force/screenshots/home.svg)

## Install and run

```bash
uv tool install git+https://github.com/Appsilon/appsilon-force
```

```bash
force
```

The first run asks for your name and which model to use. Workflows and runs are kept in `~/Force`; change that in `force settings`. `force --dir <folder>` uses another folder, and Force lists its workflows from then on. Without a model key, agent steps use prepared replies, so you can try everything first.

## What it does

- **Workflows as steps:** files you hand over, scripts, AI agent steps and human reviews, with forks where the path depends on a result.
- **You decide:** a run stops at each review and waits. Approve, send back with a comment, or reject.
- **Describe it or build it:** tell the AI what you want and it draws the workflow, or add steps by hand.
- **Skills:** give an agent step a skill and it runs commands, uses files and calls APIs, with every action recorded.
- **Runs in the background:** quit and your terminal is free at once; the run carries on and waits for your review.
- **An audit record:** each run leaves a tamper-evident trail and a self-contained HTML report.
- **Mediforce workflows:** `force import` brings one in, with its skills, as a workflow you can run. One the designer can't fully show is protected until you press `u`; Force then says what the rewrite changes and keeps the original.

![The audit report](src/force/screenshots/report.png)

## Try an example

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

`force docs` opens the guide in your browser. It is built from [src/force/guide.md](src/force/guide.md); edit that file when behaviour changes.

## Develop

```bash
uv tool install --editable .
```

```bash
uv run pytest -q
```

```bash
python scripts/screenshots.py
```

The second command regenerates the screenshots after a change to the interface.
