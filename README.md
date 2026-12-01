# herdr-spec-kit

Spec-driven development skills and a task runner for agents in [Herdr](https://herdr.dev).

An idea becomes a spec, the spec becomes a plan and a tasks file, and a Herdr-aware coordinator
dispatches each task, serially and in dependency order, to the cheapest capable model. It checks a
gate, escalates a tier on failure, and records status in the tasks file. It drives agents with the Herdr Core
`hc` CLI and the app's `herdr-app do tab.new` / `tab.close`. Agents open tabs in the coordinator's
space, never new spaces. They report back with `hc send`. It does not depend on `herdr-task`.

## Install

As a Claude Code plugin:

```sh
/plugin install herdr-spec-kit --marketplace craicoverflow/herdr-spec-kit
```

The skills are namespaced by the plugin: `/herdr-spec-kit:interview`, `:spec`, `:review`, `:plan`,
`:run` and `:build`. They refer to each other by short name (`plan`); Claude resolves them. The runner needs Herdr Core
(`hc`) and the Herdr app (`herdr-app`) on your PATH, which a plugin cannot install for you.

After you change the skills, reinstall the plugin or bump its version first. The installed copy
keeps the old `spec-kit-*` names and its space-per-task dispatch until you do.

## Skills

| Step | Skill | What it does |
|---|---|---|
| 1 | `interview` | Asks one question at a time until the intent is clear, then hands off to `spec`. |
| 1 | `spec` | Dispatches a drafter agent (model and effort chosen from the spec) that writes and reviews the spec; the coordinator relays the result and gets your approval. |
| 1 | `review` | Fresh-context spec review. Blockers and suggestions; never edits. |
| 2 | `plan` | Writes the plan, the tasks file (repo, tier, gate, needs per task) and one brief per task. Dispatches nothing. |
| 3 | `run` | The coordinator. Runs each task in its own ephemeral tab of the coordinator's Herdr space, checks gates, escalates tiers. |
| 3 | `build` | What each worker follows: thin slices, tests first, handoff note. |

Tiers are `haiku`, `sonnet`, `opus`. Effort is fixed per tier in your local config, not per task.
Gates are `cmd:<command>`, `pr` or `manual`. The `pr` gate's rule is not shipped: you supply it
locally (see [docs/extending-gates.md](docs/extending-gates.md)).

## Status

`plan` and `-build` are built around the tasks-file contract. `run` is built on the findings in
[docs/spike-results.md](docs/spike-results.md). Agents are assumed to run in auto mode. Not tested: timeout and error reasons, and a
long-running `pr` gate rule. Design notes:
[docs/ideas/herdr-task-runner.md](docs/ideas/herdr-task-runner.md).

## Config

Copy `config.example.toml` to `~/.config/herdr-spec-kit/config.toml`. It holds machine-specific
settings such as per-tier effort and timeouts. The `pr` gate rule is a separate local file. Never commit your copy.

The `[review]` table sets `argv`, the command that starts the spec reviewer in Herdr. The review
prompt is appended as the last argument. The command must start an interactive agent that can run
shell commands, so it can call `hc send`. The default is
`["claude", "--model", "opus", "--effort", "high"]`. Outside Herdr this setting is ignored.

## License

[MIT](LICENSE)
