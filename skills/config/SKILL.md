---
name: config
description: Shows or changes the machine-local herdr-spec-kit settings (tier, planner and spec models, reviewer command, timeouts) in ~/.config/herdr-spec-kit/config.toml. No arguments for a guided session, or one key = value. In Claude Code invoke it as /herdr-spec-kit:config.
---

# config

Edits `~/.config/herdr-spec-kit/config.toml`. That file is machine-local: it is never committed, and it
holds no secrets. The kit's scripts read it: `hsk` (`skills/run/scripts/hsk.py`) and `tasks.py`, each time they
run, so a change applies to the next agent started. This skill reads and writes it. The other skills never open
it. Changing it does not change any spec, plan or task.

## Presets

`cost = "lean" | "balanced" | "quality"` sets the model and effort of the agents the kit starts, in one word:

| `cost` | Planner | Spec | Idea | Triage | Reviewer |
|---|---|---|---|---|---|
| `lean` | `sonnet:medium` | `sonnet:medium` | `sonnet:medium` | `haiku:medium` | `sonnet:low` |
| `balanced` | `sonnet:high` | `opus:medium` | `sonnet:high` | `haiku:medium` | `sonnet:medium` |
| `quality` | `opus:high` | `opus:high` | `opus:high` | `sonnet:medium` | `opus:medium` |

`balanced` is the default. An explicit key below (`planner.model`, `review.argv`, ...) beats the preset, and
`[[review.rounds]]` beat it for spec reviews. A preset does not touch workers (the planner sizes each task), the
tiers, the coordinator or the interview depth. The model and effort are still confirmed at each start.

## Keys

| Key | Meaning | Default |
|---|---|---|
| `cost` | The preset (above) | `balanced` |
| `tiers.haiku.model` | Model the `run` skill uses for the trivial tier | `haiku` |
| `tiers.sonnet.model` | Model for the standard tier | `sonnet` |
| `tiers.opus.model` | Model for the complex tier | `opus` |
| `coordinator.model`, `coordinator.effort` | Optional lean Claude coordinator model and effort, in the line `hsk coordinator` prints (any current agent/model can coordinate without matching this) | the haiku tier's model, `low` |
| `planner.model` | Default model the `plan` skill starts its planner agent on (`--model`), confirmed at each start | `sonnet` |
| `planner.effort` | Default effort the planner starts with, confirmed at each start (`--effort`; `[planner] effort`): `low`, `medium`, `high`, `xhigh` or `max` | `high` |
| `planner.argv` | Command that starts the planner on another agent CLI instead of claude. `{prompt}`, at most once, marks where the prompt goes (else it is last). `planner.model` is then not used; a `--model` from the `plan` skill replaces the one in it | unset (claude); for example `["agy","--model","gemini-4-carbon-high","--prompt-interactive","{prompt}"]` |
| `workers.argv` | Command that starts workers on another agent CLI instead of claude. `{prompt}`, at most once, marks where the prompt goes (else it is last). The tier model, task effort, `workers.extra_args` and `workers.code_mode` are then not used | unset (claude); for example `["agy","--model","gemini-4-carbon-high","--prompt-interactive","{prompt}"]` |
| `triage.model` | Model the `run` skill starts its read-only triage agent on after a second gate failure (`--model`) | `haiku` |
| `triage.effort` | Effort the triage agent starts with (`--effort`; `[triage] effort`): `low`, `medium`, `high`, `xhigh` or `max` | `medium` |
| `spec.model` | Default model the `spec` skill starts its spec agent on (`--model`), confirmed at each start; the agent interviews the person through the coordinator, then drafts | `opus` |
| `spec.effort` | Default effort the spec agent starts with, confirmed at each start (`--effort`; `[spec] effort`): `low`, `medium`, `high`, `xhigh` or `max` | `medium` |
| `spec.depth` | The interview depth the spec agent recommends in its first question: `low`, `medium`, `high`, `xhigh` or `max`. The person chooses there | the `spec.effort` that is set, else `medium` |
| `idea.model`, `idea.effort` | Model and effort for an opt-in `idea-refine` sub-agent (`relay.md`, when explicitly requested; by default `idea-refine` runs in your current agent) | `sonnet`, `high` |
| `review.argv` | Command that starts the reviewer (the prompt is appended last) | `["claude","--model","sonnet","--effort","medium"]`, Sonnet 5.5 at medium; use Opus for a hard or high-stakes spec (or `["agent","--model","gpt-5.6-sol-medium"]` for the Cursor agent CLI) |
| `review.models` | The reviewers you can pick from the control room's Review dropdown: a table of CLI name to a list of entries. A `claude` entry may end in `:<effort>` (`opus:medium`), any effort; any other CLI's entry is its model ID as written. Edit the file directly (see below) | unset: the dropdown shows `Default` only |
| `review.commands` | A command per CLI for `review.models`, with `{model}` and optionally `{prompt}`, to add a CLI or replace a built-in command. Edit the file directly | unset: built-ins for `claude`, `agy` and `agent` |
| `profiles.dirs` | Folders searched (recursively) for domain profile files. Unset means `~/.config/herdr-spec-kit/profiles/` and `profiles/` in the current working folder; setting it replaces both; relative entries resolve against the current working folder | unset |
| `workers.extra_args` | Extra `claude` arguments appended to every worker the `run` skill starts (after `--model`/`--effort`, before the prompt) | `[]` |
| `workers.code_mode` | Claude Code's experimental Code Mode for workers: `false` never, `"task"` only tasks marked `code on`, `true` every worker except tasks marked `code off`. Needs a one-time opt-in in Claude Code (`CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude`, pick "Yes, turn on Code Mode") | `false` |
| `workers.carry_max_pct` | Context percentage (`1`..`100`) at or above which a worker-group hand-over sends `/clear` instead of carrying context (lower this below Claude Code's `autoCompactWindow` ratio so clearing lands between tasks) | `55` |
| `workers.carry_max_tokens` | Context token ceiling (`> 0`) on Haiku at or above which a worker-group hand-over clears context | `65000` |
| `lean.connectors` | Keep claude.ai connectors in the agents the kit launches (`true`), or turn them off (`false`). A `[lean.<role>]` table overrides it for one role | `false` |
| `lean.skill_budget` | `SLASH_COMMAND_TOOL_CHAR_BUDGET` for launched agents: caps the skills list; `0` leaves it unset | `1500` |
| `lean.exclude_dynamic` | Pass `--exclude-dynamic-system-prompt-sections` to launched agents | `true` |
| `lean.strict_mcp` | Pass `--strict-mcp-config`, which also drops the project's own MCP servers | `false` |
| `lean.tools` | `--tools` for launched agents: `true` gives each role its list (workers, spec, idea, planner: `Bash,Read,Edit,Write,Glob,Grep,ToolSearch`; reviewers and triage: `Bash,Read,Glob,Grep,ToolSearch`), `false` no flag. `[lean.<role>] tools = [...]` replaces one role's list | `true` |
| `cache.<role>` | Prompt cache lifetime a role's agent starts with (`CLAUDE_CODE_PROMPT_CACHE_TTL`): `5m` or `1h` | `1h` for `spec`, `idea`, `planner`; `5m` for `worker`, `spec-review`, `plan-review`, `code-review`, `triage` |
| `ledger.billing` | How `hsk cost` labels dollars: `api` (real, at list price), `subscription` (notional) or `cursor` | from the login: `api` with an API key, an `apiKeyHelper`, a Console login or Bedrock, Vertex or Foundry; else `subscription` |
| `layout.agent_tabs` | Whether the spec agent and the planner get a tab in your space, with each reviewer a pane beside its agent (`true`). `false` starts them with no tab, so the spaces list stays clean; open them from the agents list. Either way the person talks only to the coordinator | `true` |
| `agent_timeout_minutes` | How long one attempt may run before it fails (then triage); also the wait timeout | `60` |
| `gates.pr.timeout_minutes` | How long the `run` skill waits for a `pr` gate rule to report | `120` |
| `run.stop_task_over_budget` | At 3x its brief's budget, end the task's worker and block the task (`true`), or only tell the person (`false`) | `false` |
| `run.idle_hours` | Hours a run may sit unchanged before `hsk tick` stops watching it, until `hsk resume`; `0` never stops | `24` |
| `run.max_dynamic_tasks` | Reserved: nothing acts on it yet | `5` |
| `run.use_gh_events` | Reserved: nothing acts on it yet | `false` |

Role effort (`[coordinator] effort`, `[planner] effort`, `[spec] effort`, `[idea] effort`, `[triage] effort`) is in config. Worker effort is not: the `plan` skill
sets it on each task. Always use the current model of each
tier, never an older one. See `../run/cost-guidance.md` for rates, and re-verify the pricing there
before relying on it.

`[[review.rounds]]` (a reviewer per spec review round, each with `argv` and an optional `label`) is
not set by this skill: the person edits the file directly (see `config.example.toml`). Show any
rounds that exist, say that they, not `review.argv`, are what spec reviews use, and keep them when
you write the file.

## With no arguments: interactive session

1. Read the file. If it does not exist, say so and start from the defaults above.
2. Show the current values as one table.
3. Ask, with `AskUserQuestion` (or a numbered list when you don't have that tool), one question per group.
   Start with **Cost**: `balanced` (Recommended), `lean`, `quality` or "set each model". Unless they pick the
   last, ask **Models** only about the tiers and the coordinator, and skip **Reviewer command**.
   - **Models:** for each of the haiku, sonnet and opus tiers, the coordinator, the planner and the spec agent, the model to use, and the coordinator's, planner's and spec agent's effort. Offer the default first, marked
     "(Recommended)", and free text for any other model ID, for example one for the Cursor CLI.
   - **Reviewer command:** keep the current value, or type a new argv (a TOML array of strings, with no
     `{prompt}`). If there are `[[review.rounds]]`, say spec reviews use those instead.
   - **Timeouts:** keep the current values, or type new minutes.
4. Show the full set of changes as a before and after list and ask for confirmation.
5. Write the file (step 6 below).

## With an argument: set one key

`/config <key> = <value>` (or `/config <key> <value>`) sets one key and nothing else.

1. Resolve the key. A full dotted path (`tiers.sonnet.model`) always works. A bare leaf name
   (`timeout_minutes`) works when exactly one key has that leaf name. If it matches several, list them and
   ask which one. If it matches none, list the keys above and stop.
2. Validate the value:
   - `cost`: `lean`, `balanced` or `quality`. If the file has keys that beat it (`[planner]`, `[spec]`, `[idea]`,
     `[triage]` model or effort, `[review] argv`), list them and ask whether to remove them.
   - `spec.depth`: one of `low`, `medium`, `high`, `xhigh`, `max`.
   - minutes: a positive whole number;
   - a model: any non-empty string;
   - `review.argv`: a non-empty TOML array of strings, and the first item must start an interactive agent.
     `{prompt}` is refused here: plan and code reviews append the prompt and would pass it through as text.
   - `planner.argv`: a non-empty TOML array of non-empty strings, and the first item must start an
     interactive agent. `{prompt}` at most once. Tell the person `planner.model` is not used while it is set.
   - `workers.argv`: a non-empty TOML array of non-empty strings, and the first item must start an
     interactive agent. `{prompt}` at most once. Tell the person tier models are not used while it is set.
   - `workers.extra_args`: a TOML array of strings (may be empty). Refuse `--disable-slash-commands`: it breaks `/clear` and `/effort`.
   - `workers.code_mode`: `false`, `true` or `"task"`. When the person turns it on, tell them to run
     `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude` once and pick "Yes, turn on Code Mode"; never edit
     `~/.claude.json` for them.
   - `workers.carry_max_pct`: a whole number from `1` to `100`.
   - `workers.carry_max_tokens`: a positive whole number (`> 0`).
   - `review.rounds`, `review.models`, `review.commands`: refused; tell the person to edit the file.
   - `lean.connectors`, `lean.exclude_dynamic`, `lean.strict_mcp`, `lean.tools`: `true` or `false`.
     `lean.skill_budget`: a whole number, `0` or more. A per-role `[lean.<role>]` table (a tool list, or the
     coordinator's `[lean.coordinator]`) is not set by this skill: the person edits the file, and you keep it
     when you write the file.
   - `cache.<role>`: `5m` or `1h`, for one of the roles in the table above.
   - `ledger.billing`: one of `api`, `subscription`, `cursor`. To go back to the login's value, remove the key.
   - `run.stop_task_over_budget`, `run.use_gh_events`: `true` or `false`. `run.idle_hours`: a number, `0` or
     more. `run.max_dynamic_tasks`: a whole number, `0` or more.
   - `coordinator.effort`, `planner.effort`, `spec.effort` and `triage.effort`: one of `low`, `medium`, `high`, `xhigh`, `max`. Per-task effort is
     not config: refuse any other key ending in `effort` and say `plan` sets it on each task.
3. Show the old and new value, write the file (step 6), and confirm.

## Step 6: write the file

Read the file first, so existing values are kept. Then write the whole file with the **Write tool** (never a
shell redirect or `cat`: in this person's shell `cat` is an alias for `bat`, and a redirect has written empty
files before). Use this layout, with every key set explicitly except `[ledger] billing`: write that table only
when the person set it, so the default keeps following their login. Write `[coordinator]` (`model`, `effort`)
and `[spec] depth` only with the keys the person set. When `cost` is `lean` or `quality`, write it at the top, and of `[planner]`,
`[triage]`, `[spec]`, `[idea]` and `[review]` only the keys the person set themselves: a written key beats the preset.

```toml
# Machine-local herdr-spec-kit settings. Written by the config skill. Never commit this file.

cost = "balanced"
agent_timeout_minutes = 60

[tiers.haiku]
model = "haiku"

[tiers.sonnet]
model = "sonnet"

[tiers.opus]
model = "opus"

[planner]
model = "sonnet"
effort = "high"

[triage]
model = "haiku"
effort = "medium"

[spec]
model = "opus"
effort = "medium"

[idea]
model = "sonnet"
effort = "high"

[review]
argv = ["claude", "--model", "sonnet", "--effort", "medium"]

# Existing [review.models], [review.commands] and [[review.rounds]] blocks go here, copied unchanged.

[workers]
extra_args = []
code_mode = false
carry_max_pct = 55
carry_max_tokens = 65000

[lean]
connectors = false
skill_budget = 1500
exclude_dynamic = true
strict_mcp = false
tools = true

# Existing [lean.<role>] tables go here, copied unchanged.

[cache]
spec = "1h"
idea = "1h"
planner = "1h"
worker = "5m"
spec-review = "5m"
plan-review = "5m"
code-review = "5m"
triage = "5m"

# [ledger] billing only if the person set it; unset, it follows the login.

[layout]
agent_tabs = true

[gates.pr]
timeout_minutes = 120

[run]
stop_task_over_budget = false
idle_hours = 24
max_dynamic_tasks = 5
use_gh_events = false
```

Copy any other table the file has (`[kb]`, `[profiles]`) unchanged.

Top-level keys such as `cost` and `agent_timeout_minutes` must come before the first table. After a `[table]`
header, a key belongs to that table, so writing it lower down would change its meaning.

Create the folder first with `mkdir -p ~/.config/herdr-spec-kit` (a Bash call). Comments in the file are
rewritten each time, so keep any notes the person wants in the repo docs, not in this file.

## The review model list

`[review.models]` and `[review.commands]` are not set by this skill either: the person edits the file, and
you keep both when you write it.

```toml
[review.models]
claude = ["sonnet:low", "sonnet:medium", "opus:medium"]
agy = ["gemini-4-carbon-high", "gemini-4-neon-medium"]

[review.commands]   # only for a CLI with no built-in command, or to replace one
codex = ["codex", "--no-daemon", "--model", "{model}", "{prompt}"]
```

- The built-in commands are `claude --model {model}`, `agy --model {model} --prompt-interactive {prompt}` and
  `agent --model {model}`. Without `{prompt}`, the prompt is last. A `claude` entry's `--effort` is added to
  an overridden command too.
- An entry's ID is `<cli>/<entry>` (`claude/sonnet:low`).
- `Default` in the dropdown is `review.argv` as written, with no effort added.
- A bad list leaves `Default` only, with the error as the dropdown's tooltip.

## Red flags

- Writing the file with a shell redirect or `cat`.
- Setting a key that is not in the table above.
- Setting an effort key other than `[planner] effort`, `[spec] effort` or `[triage] effort`.
- Writing the file without the `[review.models]`, `[review.commands]`, `[[review.rounds]]` or `[lean.<role>]` blocks it had.
- Printing a value that looks like a token or key. None should be in this file. If one is there, say so and
  leave it alone.
- Committing the file, or copying it into the repo.
