# Changelog

All notable changes to Force are recorded here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and Force uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.1.0] - 2026-12-18

The first version of Force: AI workflows with a person in the lead, on your own machine.

### Added

- **Home screen:** a terminal interface that lists your workflows, shows their steps, and runs them. Arrow keys and Tab move between panels, and `?` lists the shortcuts for the panel you are in.
- **Workflow designer:** build a workflow from four kinds of step: files you hand over, scripts, AI agent steps and human reviews. Steps can be edited, duplicated, moved and deleted, and a step can fork two ways on a condition.
- **AI assistant:** describe a workflow in words and Force draws it, with a short summary of what it made. The create screen also offers the bundled examples to start from.
- **Human review:** a run stops at each review and waits. You approve, send back with a comment, or reject.
- **Background runs:** quitting frees the terminal at once and the run carries on. Reopening Force shows runs still working and reviews waiting for you.
- **Audit record:** every run keeps a hash-chained audit trail and one self-contained HTML report. `force verify` checks the trail, including that nothing was cut off the end.
- **Skills:** an agent step with a skill can run commands, read and write files and call APIs, with every action recorded. Secrets a workflow declares are kept from the model and from the record.
- **Skill environments:** a skill can declare its own tools in a `force.toml`, installed once with uv and kept apart from the rest of your machine. `force skills` lists and installs them.
- **Skills from other tools:** skills in `~/.claude/skills`, `~/.agents/skills` and `~/.codex/skills` are found and can be used by a step that names them.
- **Mediforce import:** `force import` brings in a Mediforce workflow with its skills, inputs and inline scripts, and writes a report of what changed.
- **Protected workflows:** a workflow the designer cannot fully show runs as written and cannot be edited by accident. Pressing `u` shows what a rewrite would change, then makes it editable and keeps the original.
- **Files in prompts:** an agent step is shown the files and folders named in its prompt or inputs.
- **Model providers:** OpenRouter, OpenAI, Anthropic, Gemini and Ollama, chosen in `force settings` with a searchable model list. Without a model key, agent steps return a canned sample answer so you can try the flow; the run is marked as such.
- **Force folder:** workflows and runs live in `~/Force` by default. `force --dir` uses another folder, and `force folders` lists the ones Force knows.
- **Examples:** Adverse Event Triage, Lab Value Check and Document Brief, each with sample data, through `force example`.
- **Docs:** `force docs` opens the full guide as one offline page, with screenshots, an examples gallery and this changelog. The same page is published at [force.mediforce.ai](https://force.mediforce.ai).
- **Tests on three systems:** the suite runs on macOS, Linux and Windows for Python 3.10 to 3.13. A change that adds or fixes something must also add a line here, or the checks fail.

[Unreleased]: https://github.com/Appsilon/appsilon-force/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/Appsilon/appsilon-force/releases/tag/v0.1.0
