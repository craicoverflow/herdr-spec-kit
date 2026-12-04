# herdr-spec-kit

Spec-driven development skills and a task runner for agents in [Herdr](https://herdr.dev).

An idea becomes a spec, the spec becomes a plan and a tasks file, and a Herdr-aware coordinator
dispatches each task, serially and in dependency order, to the cheapest capable model. It checks a
gate, retries the same agent once, then raises effort one level, then escalates a tier on failure, and records status in the tasks file. It drives agents with the Herdr Core
`hc` CLI. Each task agent is a sub-agent of the coordinator (`hc run --parent`), so it nests under
the coordinator in the agents list and has no tab of its own. Agents never create new spaces. They
report back with `hc send`. It does not depend on `herdr-task`.

## Install

As a Claude Code plugin:

```sh
/plugin install herdr-spec-kit --marketplace craicoverflow/herdr-spec-kit
```

The skills are namespaced by the plugin: `/herdr-spec-kit:interview`, `:spec`, `:review`, `:plan`,
`:run`, `:build`, `:idea-refine` and `:config`. They refer to each other by short name (`plan`); Claude resolves them. The runner needs Herdr Core
(`hc`), the Herdr app (`herdr-app`) and `python3` (3.9+) on your PATH, which a plugin cannot install
for you.

After you change the skills, reinstall the plugin or bump its version first.

## Skills

| Step | Skill | What it does |
|---|---|---|
| 1 | `interview` | Asks one question at a time until the intent is clear, then hands off to `spec`. |
| 1 | `spec` | Dispatches a drafter agent (model from `[spec]` in your config) that writes and reviews the spec; the coordinator relays the result and gets your approval. |
| 1 | `review` | Fresh-context spec review, or plan review in plan mode (round 1 also checks each task's tier is right sized). Blockers and suggestions; never edits. |
| 2 | `plan` | Writes a thin plan (task index and spec coverage), the tasks file (repo, tier, gate, needs per task) and one stand-alone brief per task that carries the detail. Lints the tasks file with `tasks.py lint`, has a fresh reviewer check the plan (round 1 also checks the tier of each task is right sized) and sets `status: approved` only on your explicit yes. Dispatches one Sonnet medium planner agent in its own Herdr tab, which writes the files and starts the reviewer; the coordinator relays the result and gets your approval. Dispatches no task. |
| 3 | `run` | The coordinator. Runs each task as an ephemeral sub-agent of itself (recorded as the task's owner) and checks its gate. On a failed gate it retries the same agent once, raises effort one level, then escalates a tier. Reads and writes the tasks file only through `skills/run/scripts/tasks.py`, and checks each repo is trusted by Claude Code before the first dispatch. |
| 3 | `build` | What each worker follows: thin slices, tests first, handoff note. |
| any | `idea-refine` | Refines a vague idea through divergent and convergent thinking. Copied from [Addy Osmani's agent-skills](https://github.com/addyosmani/agent-skills) (MIT; see `skills/idea-refine/LICENSE`). |
| any | `config` | Edits your local `config.toml`: models (tiers, planner, spec), the reviewer command, timeouts. Run it with no arguments for a guided session, or with `key = value` to set one key. In Claude Code, invoke it as `/herdr-spec-kit:config`, because `/config` is Claude Code's own command. |

Tasks that ship as one PR share a worker: one agent runs them in order, each with its own gate and
commit. Coordinators only coordinate, so you can run them from Haiku; on Haiku, `interview` and
`idea-refine` open a Sonnet agent in a tab for you to talk to. A finished task is `done`, and
`accepted` once you sign it off.

Tiers are `haiku`, `sonnet`, `opus`. Each tier's model is set in your local config (use the
`config` skill), as are the planner's and the spec drafter's. Effort is not in config: the `plan` skill sets
an `effort` per task, and a task with none runs with no `--effort` flag. Planning favors low effort to save cost (see [skills/run/cost-guidance.md](skills/run/cost-guidance.md); its pricing
is cached and must be re-verified). Gates are `cmd:<command>`, `pr` or `manual`. The `pr` gate's rule is not
shipped: you write it in `~/.config/herdr-spec-kit/gates/pr.md`, which is your own definition of done
for a PR (see [docs/extending-gates.md](docs/extending-gates.md)).

## Status

`plan` and `build` are built around the tasks-file contract, which `skills/run/scripts/tasks.py`
parses and writes (tests: `python3 -m unittest discover -s tests -v`). `run` is built on the
findings in [docs/spike-results.md](docs/spike-results.md). Agents are assumed to run in auto mode.
Not tested live: the long wait timeout (the time left before the attempt cap), the same-agent
retry, the `pr` gate including a long-running rule, and `/clear` recovery. Design notes:
[docs/ideas/herdr-task-runner.md](docs/ideas/herdr-task-runner.md).

## Config

Run the `config` skill, or copy `config.example.toml` to `~/.config/herdr-spec-kit/config.toml`. It
holds machine-specific settings: each tier's model (plus the planner and spec drafter models), the reviewer command, and the timeouts.
The `pr` gate rule is a separate local file, `~/.config/herdr-spec-kit/gates/pr.md`, described in
[docs/extending-gates.md](docs/extending-gates.md). Never commit your copies.

The config skill can change one key directly: `/herdr-spec-kit:config timeout_minutes = 120` sets
`gates.pr.timeout_minutes`, and `/herdr-spec-kit:config agent_timeout_minutes = 90` sets the attempt timeout.

The `[review]` table sets `argv`, the command that starts the spec reviewer in Herdr. The review
prompt is appended as the last argument. The command must start an interactive agent that can run
shell commands, so it can call `hc send`. The default is
`["claude", "--model", "opus"]`; set `["agent", "--model", "gpt-5.6-sol-medium"]` to use the Cursor agent CLI. Outside Herdr this setting is ignored.

## License

[MIT](LICENSE)
