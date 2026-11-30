# herdr-spec-kit

Spec-driven development skills and a task runner for agents in [Herdr](https://herdr.dev). Successor
to `herdr-specd`, without the Herdr.app mod or layout.

An idea becomes a spec, the spec becomes a plan and a tasks file, and a Herdr-aware coordinator
dispatches each task, serially and in dependency order, to the cheapest capable model. It checks a
gate, escalates a tier on failure, and records status in the tasks file. It uses only Herdr core
(`herdr pane`, `herdr agent`); it does not depend on `herdr-task`.

## Skills

| Step | Skill | What it does |
|---|---|---|
| 1 | `spec-kit-interview` | Asks one question at a time until the intent is clear, then hands off to `spec-kit-spec`. |
| 1 | `spec-kit-spec` | Writes the spec, runs `spec-kit-review` on it, and gets your approval. |
| 1 | `spec-kit-review` | Fresh-context spec review. Blockers and suggestions; never edits. |
| 2 | `spec-kit-plan` | Writes the plan, the tasks file (repo, tier, gate, needs per task) and one brief per task. Dispatches nothing. |
| 3 | `spec-kit-run` | The coordinator. Dispatches tasks in Herdr panes, checks gates, escalates tiers. **Draft.** |
| 3 | `spec-kit-build` | What each worker follows: thin slices, tests first, handoff note. |

Tiers are `haiku`, `sonnet`, `opus`. Effort is fixed per tier in your local config, not per task.
Gates are `cmd:<command>`, `pr` or `manual`. The `pr` gate's rule is not shipped: you supply it
locally (see [docs/extending-gates.md](docs/extending-gates.md)).

## Status

`spec-kit-interview`, `-spec`, `-review` are carried over from `herdr-specd` with a rename. `-plan`
and `-build` are rewritten for the tasks-file contract. `spec-kit-run` is a draft: its Herdr
behavior is marked UNVERIFIED until the spike in
[docs/ideas/herdr-task-runner.md](docs/ideas/herdr-task-runner.md) confirms it.

## Config

Copy `config.example.toml` to `~/.config/herdr-spec-kit/config.toml`. It holds machine-specific
settings such as per-tier effort and timeouts. The `pr` gate rule is a separate local file. Never commit your copy.
