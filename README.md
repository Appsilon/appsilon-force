# Force

Human-in-the-lead AI workflows on your own machine. Run a workflow with script, agent and human review steps, and get a self-contained HTML audit report at the end. No server, no database, no Docker.

## Try it

```bash
uv tool install --editable .
```

```bash
force
```

## Docs

```bash
force docs
```

This opens the full guide in your browser: the home screen, making and branching workflows, inputs, showing an agent your data, models, commands and what a run leaves behind. It is built from [src/force/guide.md](src/force/guide.md), which is the one place the guide lives; edit that file when behaviour changes.

## Examples

```bash
force example
```

This lists the bundled example workflows. `force example <name>` copies one into your folder with sample data, ready to run without a model key. They are defined in [src/force/examples.py](src/force/examples.py), and the gallery in the docs is generated from the same definitions.

## Develop

```bash
uv run pytest -q
```
