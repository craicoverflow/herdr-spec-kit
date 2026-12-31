# herdr-spec-kit

Spec-driven development skills and a task runner for agents in [Herdr](https://herdr.dev).

An idea becomes a spec, the spec becomes a plan and a tasks file, and a Herdr-aware coordinator
dispatches each task, serially and in dependency order, to the cheapest capable model. It checks a
gate, on failure resumes the same agent's session one effort level up with a debugging protocol, then has a cheap triage agent classify the failure before it escalates (at most 3 worker attempts), and records status in the tasks file. It drives agents with the Herdr Core
`hc` CLI. Each task agent is a sub-agent of the coordinator (`hc run --parent`), so it nests under
the coordinator in the agents list and has no tab of its own. Agents never create new spaces. They
report by writing a file with an `hsk` command, and the coordinator wakes once when the agent's turn
ends. It does not depend on `herdr-task`.

## Install

The skills are plain [Agent Skills](https://agentskills.io) in `skills/<name>/SKILL.md`. Each provider package is a thin
manifest that points at that one folder:

| Agent | Package | Install |
|---|---|---|
| Claude Code | `.claude-plugin/` | `/plugin install herdr-spec-kit --marketplace craicoverflow/herdr-spec-kit` |
| Codex | `.codex-plugin/plugin.json` | `codex plugin marketplace add craicoverflow/herdr-spec-kit` (reads `.claude-plugin/marketplace.json`), then enable the plugin |
| Antigravity | `.antigravity-plugin/plugin.json` | `agy plugin install https://github.com/craicoverflow/herdr-spec-kit` |
| Mistral Vibe | `plugin.json` (Agent Plugins 1.0) | `git clone https://github.com/craicoverflow/herdr-spec-kit ~/.vibe/plugins/herdr-spec-kit` (or `./.vibe/plugins/`), then `/reload-plugins` |
| DeepSeek (TUI) | `skills/` (no plugin format) | `git clone --depth 1 https://github.com/craicoverflow/herdr-spec-kit /tmp/herdr-spec-kit && mkdir -p .agents/skills && cp -r /tmp/herdr-spec-kit/skills/* .agents/skills/` (or `~/.deepseek/skills/`) |

In Claude Code, skills are namespaced by the plugin (`/herdr-spec-kit:spec`, `:review`, `:plan`,
`:run`, `:build`, `:idea-refine` and `:config`) and the `SessionStart` hook installs and updates the control room
where the Herdr app is. In other agents, run `python3 skills/run/scripts/hsk.py mod install` by hand for the control
room. Skills refer to each other by short name (`plan`). The runner needs Herdr Core (`hc`) and `python3` (3.9+) on
your PATH (`herdr-app` too for the tabs of `spec` and `plan`, unless `[layout] agent_tabs` is `false`), which a plugin
cannot install for you.

Only the Claude Code package has been run end to end. The others follow each vendor's published docs and are untested
here. The skills still describe Claude Code mechanics (`claude --resume`, `/clear`), which other agents may not have.

### Prompt cache

Every Claude agent the kit starts gets `CLAUDE_CODE_PROMPT_CACHE_TTL`, so a run behaves the same on a
subscription (default 1 hour) and an API key (default 5 minutes). The spec agent, the idea agent and the
planner wait on you, so they get `1h`. Workers, reviewers and triage get `5m`: a 1-hour write costs 2x input,
a 5-minute one 1.25x, and they rarely wait 5 minutes between requests. `[cache] <role>` changes one role
(Claude Code 2.1.242 or later; see `docs/spike-results.md`, V5). If your repo's gate takes more than about
4 minutes, you may set `[cache] worker = "1h"` in your own machine-local config. Gate length belongs to each
person's repos, so the kit sets nothing for them and does not guess.

One phase per session: `spec` and `plan` end by telling you to `/clear` before the next skill, and `run` works
well in a dedicated session, because its coordinator only runs commands and relays. Any agent and model you are
currently using (Claude, Antigravity, Codex, etc.) can act as coordinator or run `idea-refine` without matching
`[coordinator]` in config or asking for an override — coordinators warn once if the current model is heavy for
relaying and proceed. For a lean Claude coordinator, `hsk coordinator` prints the line from your config. With the defaults:

```sh
CLAUDE_CODE_PROMPT_CACHE_TTL=1h ENABLE_CLAUDEAI_MCP_SERVERS=false claude --tools Bash,Read,Write,Edit,AskUserQuestion \
  --model haiku --effort low --settings '{"disableClaudeAiConnectors":true}' --strict-mcp-config
```

That is about 6k tokens per request instead of 41–55k for `claude --model haiku`, and low effort whatever
you saved for that model. `[coordinator] model` and `effort` in your config pick another (for example
`sonnet` at `low`), and `[lean.coordinator]` changes the rest (see [docs/run.md](docs/run.md)).

After you change the skills, reinstall the plugin or bump its version first.

## Skills

| Step | Skill | What it does |
|---|---|---|
| 1 | `spec` | The front door, for a vague ask too. Dispatches one spec agent (model and effort from `[spec]` in your config, default Opus at medium; [override it](#per-workflow-overrides) with `/herdr-spec-kit:spec effort=low`) that first asks how deep to interview you (`low`, `medium`, `high`, `xhigh` or `max`), interviews you at that depth, one question at a time or in rounds, then writes and reviews the spec (at most two rounds, optionally a different reviewer model each). An override given here is stored in the spec's frontmatter for `plan`. The coordinator relays its questions, your answers and its result word for word, and gets your approval. |
| 2 | `plan` | Writes a thin plan (task index and spec coverage), the tasks file (repo, tier, gate, needs per task) and one stand-alone brief per task that carries the detail. Lints the tasks file with `tasks.py lint --plan`, has a fresh reviewer check the plan when `review_required` is `true` (skipping the cold reviewer on simple 1–2 task single-repo `D<=1, R<=1` lint-clean plans) and sets `status: approved` only on your explicit yes. The result you approve ends with each task's effective merge policy and the projected spend (from ledger medians, where there are any). One yes can cover a small spec (one repo, at most three acceptance criteria) and its one-task plan. Dispatches one planner agent in its own Herdr tab, which reads the code read-only (and, when gates need a build, records a test baseline built outside the repo), writes the files and starts the reviewer when needed; the coordinator relays the result and gets your approval. Before writing the tasks file, the planner asks you once who may merge each PR. Takes a [per-workflow override](#per-workflow-overrides), such as `/herdr-spec-kit:plan planner=sonnet:low`. Dispatches no task. |
| 3 | `run` | The coordinator, a relay: it starts `hsk drive`, tells you word for word what that reports, and carries your answer back. `hsk drive` repeats `hsk tick`, which decides every step in code with no model. It runs each task as an ephemeral sub-agent of the coordinator (recorded as the task's owner) and checks its gate. On a failed gate it resumes the same agent's session one effort level up (`claude --resume --effort`), then has a read-only triage agent classify the failure; only a `capability` failure moves up a tier (at most 3 worker attempts). Reads and writes the tasks file only through `skills/run/scripts/tasks.py`, and checks each repo is trusted by Claude Code before the first dispatch. |
| 3 | `build` | What each worker follows: thin slices, tests first, handoff note. |
| in 1, 2 | `review` | Not a step you run: the mode the spec agent and the planner use for a fresh-context review of the spec or the plan (round 1 of a plan also checks each task's tier is right sized), and a worker for a code review when its brief asks. Blockers and suggestions; never edits. |
| any | `idea-refine` | Refines a vague idea through divergent and convergent thinking. Copied from [Addy Osmani's agent-skills](https://github.com/addyosmani/agent-skills) (MIT; see `skills/idea-refine/LICENSE`). |
| any | `config` | Edits your local `config.toml`: models (tiers, planner, spec), the reviewer command, timeouts. Run it with no arguments for a guided session, or with `key = value` to set one key. In Claude Code, invoke it as `/herdr-spec-kit:config`, because `/config` is Claude Code's own command. |

Tasks that ship as one PR share a worker: one agent runs them in order, each with its own gate and
commit. A finished task is `done`, and `accepted` once you sign it off.

### One place to talk

You talk in one place: your own session, the coordinator. Agents never ask you anything directly.
For the spec agent and the planner, the coordinator shows you their questions and results word for
word, with at most one line of its own on what it needs, and sends your answers back word for word.
It never answers an agent's question for you, and it sets `status: approved` only on your explicit
yes. With `[layout] agent_tabs` on you can watch an agent in its tab, but you answer only the
coordinator.

Coordinators only coordinate, so Haiku is the lean target model for Claude coordinators, though any
agent and model you are currently running (Claude, Antigravity, Codex, etc.) can coordinate directly
(it gives a one-line warning if heavy, and proceeds without stopping). `idea-refine` likewise runs
directly in whatever agent and model you are using; relaying it through a separate `[idea]` sub-agent
(`relay.md`) is opt-in when you explicitly ask for it. A Haiku coordinator at low effort has driven one
small live run from interview to acceptance (see [Status](#status)).

Tiers are `haiku`, `sonnet`, `opus`. Each tier's model is set in your local config (use the
`config` skill), as are the planner's and the spec agent's models and efforts (`[planner] effort`, default `high`;
`[planner] argv` runs the planner on another CLI, such as `agy`;
`[spec] effort`, default `medium`), and the triage agent (`[triage] model`, default `haiku`; `[triage] effort`, default `medium`). Task effort is not in config: the `plan` skill sets
an `effort` per task, and a task with none runs with no `--effort` flag. Planning favors low effort to save cost (see [skills/run/cost-guidance.md](skills/run/cost-guidance.md); its pricing
is cached and must be re-verified). Gates are `cmd:<command>`, `pr` or `manual`. On a `pr` gate the
worker pushes, opens the PR and ends; it never waits on CI. `hsk watch` then follows the PR's checks at no
token cost (an empty check list never passes), and `hsk fix` starts a fix round when they fail or the PR has a merge conflict (or a person-requested change round on an open PR with `--request`). The `pr`
gate's optional rule runs once after the checks are green. It is not
shipped: you write it in `~/.config/herdr-spec-kit/gates/pr.md`, which is your own definition of done
for a PR (see [docs/extending-gates.md](docs/extending-gates.md); a GitHub example to copy is [examples/gates/pr.md](examples/gates/pr.md)).

### Finding runs in more folders

The control room lists the runs this machine has started. To list more, set `[runs] roots` in your
config to the folders to search (for example `roots = ["~/code"]`). Each is searched for `<name>-tasks.md`
files in a `plans/` folder, up to six levels down. A project can also list its own extra folders in a
`.herdr-spec-kit.toml` at its root (`[runs] folders = [...]`, relative to that file). See
[config.example.toml](config.example.toml). The demos in [examples/demos](examples/demos/) show runs this way.

### Per-workflow overrides

You can set the effort, and the model, of the spec, planner and idea agents for one workflow without editing
`config.toml`. Give it with the skill call (`/herdr-spec-kit:spec effort=low`, or the same at
`plan` or `idea-refine`) or in plain words ("keep this cheap, low effort").

The string is `key=value` pairs separated by spaces:

- `effort=<e>` sets the effort of all three agents.
- `spec=`, `planner=` or `idea=` sets one agent: an effort (`low medium high xhigh max`), a model, or
  `<model>:<effort>`.
- A per-agent pair beats `effort=`. A repeated key's last value wins.
- Examples: `effort=low`; `planner=sonnet:low spec=low`; `effort=low spec=opus`.

One given at `spec` is stored in the spec's frontmatter (`overrides:`), so the planner still gets it after
`/clear`. One given to `idea-refine` applies to that run only. Per field (model, effort), the first of these
wins: `--model`/`--effort` on `hsk agent start`, the brief's `Overrides:` line, the spec's `overrides:` (planner
only), `config.toml`, the kit default. An invalid string starts no agent. A mistyped effort in a per-agent
pair (`planner=lwo`) reads as a model name, so it fails only when the agent starts. Reviewers, workers,
triage and every other config key cannot be overridden this way.

The spec agent's and the planner's model and effort are confirmed at each start, in the coordinator session:
it shows the values `hsk` resolved (config, your override) and asks once, with a cheaper `sonnet:medium` option
for a small job. Your pick applies to that start only: nothing is written to the config, the brief or the spec.
The question uses `AskUserQuestion`, which the coordinator line now includes, so a lean coordinator session
that is already open needs a restart with the new line (`hsk coordinator`) to get it. Until then it asks as a
numbered list.

Effort always means how hard an agent thinks. How far the interview goes is its depth, the spec agent's first
question: it recommends `[spec] depth` (else the effort you set for that agent), and you pick the level there.

A second local file, `~/.config/herdr-spec-kit/gates/pr.toml`, is the PR policy the scripts read with no
agent: which checks count, fix rounds, approval, how to merge, whether to wait for the merge commit's CI,
and how long each wait may take. Every key and its default is in [examples/gates/pr.toml](examples/gates/pr.toml).
Merge authority comes from the approved task line: `merge never|ask|auto`, omitted meaning `never`.
After sizing the tasks, the planner asks you once which value each PR gets, with a proposal per PR (a spec
statement or a profile only shapes the proposal), and asks again only about PRs added later.
`tasks.py lint --plan` errors on a PR task with no `merge`.
It also warns, without blocking, when a task's or a worker group's estimated context (the brief's
`context: <n>k` line) is over the `[workers] carry_max_pct` ceiling.
`pr.toml` can only tighten the value. When a PR is green and approved, the run merges it with `hsk merge` (on
`auto`, or on `ask` after your yes), or tells you it is ready (on `never`). `hsk merge` checks everything
again first and never bypasses branch rules. With `after_merge main_ci`, the task finishes only once the
merge commit's CI passes.

A task line may carry `verify cmd:<command>`: a check that runs after the task's PR is merged, not before.
Plain `verify` is not a gate: only a `needs T<n>@verified` edge on that task's `verify` gates its dependents,
which then wait until the PR has merged and the check has passed. When the run waits on merges it also checks
each such PR, runs `tasks.py verify` once merged, and records `verified`. A failing check blocks the task and
names its log; nothing is rolled back. A check that exits 75 or times out is recorded as unknown: it blocks the
same way and is never a pass. The run is not complete until every `verify` has passed.

A task line may instead carry `verify check:<card> <args>`: a check card, which is a reusable check (its
steps and a script) kept in your own KB folder. The planner proposes a matching card, or asks how to verify
the task live and writes a draft. A card runs only after you approve it by name. When the PR is first ready,
the run tries the check once before the merge. A check that already passes, or cannot be evaluated, lowers
the merge to `ask`. A card's own `merge_advice` can lower it too. See [docs/run.md](docs/run.md#check-cards).

### The hsk command

`skills/run/scripts/hsk.py` holds the kit's mechanics, so no model follows a recipe or reads the config. The
skills call it; you rarely need to. Every command reads the config itself, prints one line of compact JSON
and exits non-zero with a one-line reason. `tasks.py` stays the only reader and writer of the tasks file (including `tasks.py add` and `tasks.py amend` to add or amend tasks and briefs with `lint --plan` validation).

To change the order of an approved plan, or what a task depends on, tell the coordinator ("Move T5 before T3."). It runs
`tasks.py reorder` with your words. A task that has started stays where it is. See
[docs/run.md](docs/run.md#order-and-dependencies).

- `hsk report <tasks-file>`: the whole run as one JSON line, read-only (apart from its cost cache).
- `hsk runs`: every known run as one JSON line, the latest changed first.

| Commands | Used by |
|---|---|
| `drive` | the `run` coordinator: repeat `tick` until there is something to tell you, or the run is finished or paused |
| `tick` | `drive`, or a timer: look at the run once and take one step |
| `answer`, `fix`, `merge`, `resume`, `stop`, `escalate`, `pause` | the `run` coordinator, to carry out what you say |
| `dispatch`, `wait`, `settle`, `triage`, `watch`, `pr-rule`, `end` | the steps `tick` takes: start a task (fresh or hand-over), run the gate and the failure ladder, follow a PR and run its `pr.md` rule. Also there to run by hand |
| `agent start\|wait\|reply\|end`, `approve` | the `spec`, `plan` and idea-refine coordinators |
| `ask`, `done`, `review round\|finish`, `bundle`, `size`, `baseline` | the spec agent and the planner |
| `finish`, `submit`, `long` | workers, triage and reviewers, to report by file; `long`: workers, for a slow build or test without losing their 5-minute prompt cache |
| `argv`, `cost`, `link` | building an agent's command, the cost ledger |
| `coordinator` | you: the line that starts your lean `run` session |

`hsk drive` tells you each thing once, nudges a worker that ends its turn with no report once, and sends a
second silent end or a timeout to triage. `hsk wait` and `hsk agent wait` loop over startup idle, `working` and early returns themselves and come back
only on a report, a dialog, an exit, a silent turn end after one nudge, or a cap.
How `run` uses them: [docs/run.md](docs/run.md).

Agent CLIs are described in one table, `skills/run/scripts/adapters.py`: `claude`, the Cursor `agent` and
`codex`. Only the `claude` row is verified. Unknowns in the others are marked `[verify]` there and fall back
to the configured argv as it is.

## Control room

A near full-screen dialog (or a tab) in Herdr, made to be the one place you work from:

- **The rail:** every run on every machine, and the agents that belong to none.
- **The graph:** a box per task, left to right by its `needs`, framed by worker group, with a chip per attempt.
- **The inspector:** the selected task's actions, brief, handoff and diff, and its worker's own result (`pass`,
  `fail` or `not checked`, with evidence) for each acceptance criterion.
- **The needs-you bar:** what waits on you: a PR to merge, checks to fix, a blocked task's question, a manual
  gate, a paused run, an agent at a permission dialog.
- **Actions:** merge, answer, pass a gate, request a change, retry, stop, escalate, reorder or add to a task; pause
  or stop the run, or start its coordinator.
- **New work:** describe it in the line at the bottom to start an interview. The same line talks to the
  coordinator.
- **Shells:** open any agent's terminal over the room and type in it.
- **Ticker:** the run's last events, newest first.

It installs itself when a Claude Code session starts (`hsk mod install` does it by hand). Open it with
`herdr-app do mod.open '{"name":"herdr-spec-kit-control-room"}'`, a dialog over your work; a toast tells you
when a run needs you. Its buttons run `hsk` directly, with no coordinator and no tokens. More in [docs/run.md](docs/run.md#control-room).

## Chat (experimental)

`mods/herdr-chat` is a chat window for Claude Code and agy (Antigravity's CLI) in Herdr, in place of their terminal
interfaces: streamed replies, edits as diffs, a card for each permission, question and plan, `/` and `@` completion,
images, messages queued for the end of the turn, and a list of running chats. You pick the agent when you start a chat;
agy is offered when it is installed. Each chat runs `claude` or `agy acp` in its own `hc` terminal under your own login,
so it goes on when the window closes, and it can move to a terminal tab and back.

When a chat you are not looking at needs you, or finishes a turn, Herdr shows a notice and plays its usual sound. The
notice says which chat and what it wants; a click opens the chat window there. While Herdr itself is covered or
minimized the sound comes at once and the notice waits until you can see it. Sounds follow Herdr's Settings > Alerts.

Before the first chat in a folder the window asks whether you trust it, because a project's own hooks run in a chat
without asking, with either agent. A few things differ with agy: you can also set its effort; its "Allow" is for one
time only, since it offers no lasting one; and a "no" ends its turn, so what you type instead starts the next one.

It needs Node.js 22 or newer, and agy 1.6.4 is the version it was made with. It does not install itself. From a clone
of this repo:

```sh
ln -s "$PWD/mods/herdr-chat" ~/.config/herdr-app/mods/herdr-chat
```

Then open "Chat in a tab" from Herdr's command palette. Not there yet: Codex, and chats on other machines.

## Status

`plan` and `build` are built around the tasks-file contract, which `skills/run/scripts/tasks.py`
parses and writes (tests: `make test`, or `make -j4 test` to run in parallel). `run` is built on the
findings in [docs/spike-results.md](docs/spike-results.md). Agents are assumed to run in auto mode.
Run live in [docs/e2e-review-report.md](docs/e2e-review-report.md) (2026-12-07, Haiku workers, a throwaway repo,
no `herdr-app`): a 5.5 minute wait, the retry ladder (effort raise, triage, a tier-up with an advisor setting), the `pr`
gate with a stub `gh`, a spec review with two `review.rounds`, and `verify`. Not tested live: a wait longer than the
1 hour prompt cache, a natural `capability` triage and an advisor call, the `pr` gate against a real PR and CI (or
a rule that runs for an hour), `/clear` recovery, a non-Claude reviewer, and anything that needs `herdr-app` (the
spec agent's `pane.split` reviewers and tabs). That live run predates the `hsk` commands. A second one (2026-12-09,
version 0.17.0, a toy repo, `agent_tabs = false`) used them end to end: a Haiku coordinator at low effort relayed the
spec agent's interview through `hsk ask` (3 questions), then the spec, the plan and 3 Haiku tasks with `cmd` gates.
It is one small run of an older version. `hsk` is otherwise tested against a fake `hc` and `herdr-app`
(`tests/fake_hc.py`). Design notes:
[docs/ideas/herdr-task-runner.md](docs/ideas/herdr-task-runner.md).

## Config

Run the `config` skill, or copy `config.example.toml` to `~/.config/herdr-spec-kit/config.toml`. It
holds machine-specific settings: each tier's model (plus the planner's and the spec agent's models and efforts), the reviewer commands, and the timeouts.
The `pr` gate rule is a separate local file, `~/.config/herdr-spec-kit/gates/pr.md`, described in
[docs/extending-gates.md](docs/extending-gates.md). Never commit your copies.

`cost = "lean" | "balanced" | "quality"` sets the model and effort of the spec, planner, idea and triage agents and
the reviewer in one word; any key you set yourself beats it. The table is in
[skills/config/SKILL.md](skills/config/SKILL.md#presets).

The config skill can change one key directly: `/herdr-spec-kit:config timeout_minutes = 120` sets
`gates.pr.timeout_minutes`, and `/herdr-spec-kit:config agent_timeout_minutes = 90` sets the attempt timeout.

`[kb]` covers check cards: `dir` is the folder that holds them and their history
(`~/.config/herdr-spec-kit/kb/` by default), and `deny` lists patterns a card script may not contain. The
deny lint is a heuristic, not a guarantee.

`[layout] agent_tabs` (default `true`) controls the tabs the kit opens for the spec agent and the
planner (and for an opt-in idea-refine sub-agent). Set it to `false` to start them with no tab, which keeps the spaces list clean. Open one from the
agents list when you need it. Each reviewer then runs with no pane. Either way you talk only to your
coordinator. Run workers never had a tab.

### Cost ledger

Every agent the kit launches gets a session id and is registered under its run: the spec prefix, or the
draft's short name before the spec is named (`$XDG_STATE_HOME/herdr-spec-kit/runs/<key>/sessions.jsonl`). Your own
coordinator session is registered in time windows, opened by the commands that change state, from
`CLAUDE_CODE_SESSION_ID`. Nothing is written into the spec.

```sh
python3 skills/run/scripts/hsk.py cost <spec prefix> --text     # one run, by role
python3 skills/run/scripts/hsk.py cost --session --text         # everything this coordinator session drove
```

Costs come from the Claude Code transcripts: each session with its subagents and the sessions that `/clear`
started, de-duplicated by request, with 5-minute and 1-hour cache writes apart. Agents on other CLIs (the Cursor
`agent`, `codex`) are shown on their own line as unpriced ("billed by Cursor"), never as $0. Dollars are list
prices: real on an API key, notional on a subscription. The kit tells which from your login (an API key,
`apiKeyHelper`, a Console login or a cloud provider means API); `[ledger] billing` overrides it. Claude Code deletes
transcripts after 30 days, so spec approval, plan approval and the end of a run freeze the figures into
`runs/<key>/cost.json` and add one line per role session to `$XDG_STATE_HOME/herdr-spec-kit/ledger.jsonl`. The
`run` skill still adds one ledger line per worker attempt (`tasks.py cost`), which `tasks.py stats` reads.
Per role, `hsk cost` also shows the waits over 5 minutes between requests, the cache written after them and the
longest wait, for example `waits over 5 min 1 (41230 written after), longest 8.0 min`. Each such wait loses a
5-minute cache; `[cache] <role>` gives a role `1h`.

### Lean starts

Every Claude agent the kit launches starts lean: claude.ai connectors off, the skills list capped with
`SLASH_COMMAND_TOOL_CHAR_BUDGET`, and `--exclude-dynamic-system-prompt-sections`. Reviewers and triage also get
`--disable-slash-commands`. Probe 1 measured about 10k fewer tokens on every request. `[lean]` in the config
changes this, for all roles or one (`[lean.spec] connectors = true` keeps connectors for the spec agent, for a
profile that needs one). Project MCP servers are kept unless `strict_mcp = true`.

Each role also gets a `--tools` list. Workers, the spec agent, the idea agent and the planner get
`Bash,Read,Edit,Write,Glob,Grep,ToolSearch`; reviewers and triage get `Bash,Read,Glob,Grep,ToolSearch`, with no
Edit or Write tool. They still have `Bash`, so the kit also passes `permissions.deny` rules: reviewers and triage are
denied `git push`, `gh pr merge` and `hsk merge`, and workers are denied `gh pr merge` and `hsk merge`. The rules match the usual
form of each command (not `/usr/bin/git push` or `sh -c '...'`), so they are a guard, not a sandbox, and nothing
stops a shell command that writes a file. Only `claude` agents get them. A lean worker's request went from 44.6k tokens to about 11k. `ToolSearch` keeps
MCP tools usable, loaded when needed. `[lean.<role>] tools = [...]` replaces a role's list (add `WebFetch` for
workers that need the web), and `tools = false` drops the flag. Only `claude` agents get it.

### Code Mode for workers

`[workers] code_mode` (default `false`) runs workers in Claude Code's experimental Code Mode: `"task"` for
tasks marked `code on`, `true` for every worker except tasks marked `code off`. Accept it once first
(`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude`, then "Yes, turn on Code Mode"). In the spike it halved cost and
wall time on a 40-file change that had to go through the Write and Edit tools, and cost more on small tasks
and where shell edits were allowed ([docs/spike-code-mode.md](docs/spike-code-mode.md),
[docs/run.md](docs/run.md#code-mode-for-workers)).

### Worker arguments

`[workers] extra_args` (default `[]`) appends extra arguments to the `claude` command of every worker
the `run` skill starts. Do not add `--disable-slash-commands`: probe V2 showed it breaks `/clear`
([docs/spike-results.md](docs/spike-results.md)).

The `run` skill passes one `--settings` JSON to every worker. It holds the status line and, when a task has an
`advisor`, `advisorModel` (probe V4 showed this works on Claude Code 2.1.337; on a version where it does not, the run
says advisors are unavailable). At a hand-over to the next task of a worker group, warm context carries over by default while context usage stays under 40% (and under 65k tokens on Haiku), falling back to `/clear` (or a fresh worker on an effort change) above that, when the worker's prompt cache is cold (idle longer than `[cache] worker`, 5 minutes by default) or when the next task has the `clear` flag; `carry` forces carry-over regardless. When effort changes across tasks while carrying context, `hsk` ends the worker and resumes its session with `claude --resume <id> --effort <level>`. The kit
never sends `/effort`: it saves the level as your default in `~/.claude/settings.json` (probe V1). The effort raise
after a failed gate ends the worker and resumes its session with `--effort` (probe 8). Cost attribution follows the
new transcript that `/clear` starts. Every agent the kit waits on or ends starts with `hc run --no-notify`, so its
exit does not wake the coordinator.

### Status line and board

Each worker shows a status line: `<model>:<effort> · $<cost> · ctx <n>% · cache warm|cold`, plus `FAST` in fast mode and
`>80k` when a Haiku session passes 80,000 tokens. The same fields are written to
`$XDG_STATE_HOME/herdr-spec-kit/sessions/<session_id>.json` (default `~/.local/state/herdr-spec-kit/sessions/`).
To see spend and progress without opening each worker, run `python3 skills/run/scripts/tasks.py board <tasks-file> [--watch] [--interval 2]`
in a spare terminal. It is read-only and prints one line per task: status, `tier:effort`, cost, context use and what it waits on.

### Domain profiles

A profile is a markdown file you write, with frontmatter `type: profile` and `tags: [..]`, and four
`##` sections: `Spec` (sections the spec agent adds), `Review` (checks the reviewer runs), `Plan`
(rules for the planner) and `Build` (rules copied into briefs). A spec lists its own `tags`, and
`skills/review/scripts/profiles.py` matches them to profiles. The kit ships no profiles; an example
is under `examples/profiles/`.

An example is in `examples/profiles/gitops-argocd.md`; copy it, nothing loads it.

`[profiles] dirs` (a list) sets where profiles are searched. Unset, it means
`~/.config/herdr-spec-kit/profiles/` and `profiles/` in the current working folder. Setting it
replaces both; relative entries resolve against the current working folder.

### Reviewer

The `[review]` table sets `argv`, the command that starts the reviewer in Herdr. The review prompt
is appended as the last argument. The default is
`["claude", "--model", "sonnet", "--effort", "medium"]` (Sonnet 5.5 at medium); use Opus for a hard or
high-stakes spec; set `["agent", "--model", "gpt-5.6-sol-medium"]` to use the Cursor
agent CLI. Outside Herdr these settings are ignored.

Spec review can use a different reviewer each round, for example a second model family with
different blind spots. Add `[[review.rounds]]` entries (edit the file directly; the `config` skill
keeps them but does not set them):

```toml
[review]
argv = ["claude", "--model", "sonnet", "--effort", "medium"]   # used when there are no rounds; Sonnet 5.5 at medium is the default, use Opus for a hard or high-stakes spec

[[review.rounds]]   # round 1
label = "thorough"
argv = ["<cli>", "--model", "<model id>", "--prompt-interactive", "{prompt}"]

[[review.rounds]]   # round 2
argv = ["<other cli>", "--model", "<model id>"]
```

- Round N uses the Nth entry. Rounds past the list reuse the last one.
- `{prompt}`, at most once, is replaced with the prompt. Without it the prompt is the last argument.
- `label` names the reviewer in the review log. It defaults to the first `argv` item.
- Plan and code reviews ignore `rounds` and use `[review] argv` with the prompt appended, so
  `{prompt}` is refused there. To use it for every spec round, add a single `[[review.rounds]]` entry.
- A bad entry stops the review with a message naming it. Reading the file takes Python 3.11+ or
  `tomli`; without either, only a config with no `rounds` works.

**Any reviewer CLI** must start an interactive agent with the prompt as its first message, read and
write files (including the review instructions in the plugin folder, outside the spec folder), and run
`python3 "$HSK" bundle` and `submit`, all without stopping for approval.
Run it once by hand in the spec folder first, to get past first-run sign-in and folder trust
prompts. Codex needs `--no-daemon`, or its commands run outside `hc`. A reviewer that cannot do
this fails its round, after up to 20 minutes. A CLI that does not report its status to `hc` takes
the full 20 minutes to fail, because its dialogs are not detected; its review is accepted once the
file has stayed in place for a few polls.

### How spec review rounds work

- At most two rounds. Round two runs only if round one had blockers or failed, so a clean first
  round means the second reviewer never runs. Numbering restarts when you send the spec back for changes.
- The spec agent marks each finding accept or reject, with a reason, before it edits. Rejected blockers
  are shown to you as disputed.
- Round two does not see round one's findings. It gets the spec and the headings changed since.
- If a round-two blocker is fixed, the round-two reviewer checks just the changed sections once.

Each round's reviewer (label and program), its status and its accept and reject counts are appended
to `~/.local/state/herdr-spec-kit/reviews/log.jsonl` (under `$XDG_STATE_HOME` if set), with the
review and triage files kept beside it. Nothing deletes them, and they can quote your specs. Set a
`label` per round: with the default, two Claude models both log as `claude`.

## License

[MIT](LICENSE)
