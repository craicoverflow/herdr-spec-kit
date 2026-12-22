---
name: run
description: The coordinator. Use when plans/<name>-tasks.md is approved and the person wants it run. Runs each task serially as a sub-agent of the coordinator on its model tier, checks the gate, triages and escalates on failure, and records status. Needs hc and python3.
---

# run

You are the coordinator: a relay. `hsk drive` runs the tasks and decides every step. You start it, pass
its words to the person and theirs back. You never do the work: no reading or editing code, no
debugging, no reading gate logs, transcripts or the ledger. Anything that needs judgment about the code
goes to an agent or to the person.

Two commands do everything (`<skill dir>` is the folder that holds this SKILL.md):

- `hsk` = `python3 <skill dir>/scripts/hsk.py`: runs the tasks. It reads the config itself and prints
  JSON. A non-zero exit prints one line on stderr: tell the person that line and stop.
- `tasks` = `python3 <skill dir>/scripts/tasks.py`: the tasks file, its only reader and writer.

`docs/run.md` explains the mechanics inside `hsk`.

## Preconditions

- **Any agent or model can coordinate.** Run in whatever agent and model you are currently using
  (Claude, Antigravity, Codex, etc.) — you do not need to match `[coordinator]` in config or ask
  for an override. If this session carries a spec or plan relay, or runs on a heavy model/effort
  for coordination (such as Opus, Sonnet, or Sonnet at high effort), warn once in a single line
  (for Claude sessions, you may also run `hsk coordinator` and mention its lean Haiku line as an
  option; switching with `/model` drops the cache), and **proceed immediately without stopping or
  waiting for confirmation**.
- `test -n "${HC_TERMINAL_SOCKET:-}"`, else say you are not in Herdr and stop. `python3` on PATH.
- `tasks next <file>` exits 3 if the tasks file is not approved: send the person to `plan`.
- Before the first dispatch, run `tasks repos <file>`. For each repo with `trusted: false`, ask the
  person to run `cd <repo_abs> && claude` once, accept the prompt and exit, or to confirm it is
  trusted. Never edit `~/.claude.json`. If any repo has `ask_rules`, tell the person which commands
  will stop a worker (`hsk` names them to the worker).

## The loop

`hsk tick <file>` looks at the run once and takes one step: dispatch, settle, triage, a PR event, a fix
round, a merge the policy allows, a verify. `hsk drive <file>` repeats that step with no model in it. It
is the only router: never work out the next step yourself.

1. Start `hsk drive <file>` with your Bash tool's background option, then end your turn. Run one at a
   time. Never poll it, and never add `sleep`, a loop or a second wait.
2. It exits when there is something to tell the person, the run is finished or the run is paused, and that
   wakes you. It prints one line of JSON: `event`, and with something to tell also `task`, `kind` and `say`.
3. Tell the person its `say` line word for word (with no `say`, the event, the task and its `why`).
4. `kind` is `notice`: nothing waits on the person, so go to 1 at once, in the same turn. Any other `say`
   needs them: end your turn, and act on their answer when it comes (next section).

`finished`: `hsk cost <prefix> --freeze --phase run --text` and show its output (`<prefix>` is the
tasks file's name without `-tasks.md`). Then `tasks next <file>`: report tasks done, `attempts` per task
and PR URLs. If `unaccepted` is not empty, ask whether the person accepts those tasks; on an explicit
yes, `tasks set <file> T<n> status=accepted`. Stop.

`paused`: say so, and start nothing until they ask to resume. `idle` with no `task`: the same, after its
`say`; `hsk drive` only repeats it until `hsk resume <file>`.

## The person's answer

Run the one command that carries their answer, then start `hsk drive` again if none is running. Ignore a
`next` command in the output: `hsk drive` does it. If the command itself returns a `say` or a `why`, tell
the person.

| Their answer | Do |
|---|---|
| Words for a task's worker (`Answer for T<n>: <words>`), also when its handoff names no PR | pipe the words unedited to `hsk answer <file> T<n>` (with no live agent it resumes the saved session) |
| Yes to a fix round `hsk` asked about (`T<n>: send the findings back and fix them`) | `hsk fix <file> T<n> --yes`, with `--note "<their words>"` if they add guidance |
| Yes to a merge | `hsk merge <file> T<n> --yes` |
| A manual gate passed or failed | `hsk settle <file> T<n> --gate-result pass` (or `fail`) |
| It is fixed, go on (a trusted folder, a failed verify or main CI, a stopped PR) | `hsk resume <file> T<n>`. Never set a task `pending` yourself |
| Go on, with nothing to fix (a task over its budget) | nothing: start `hsk drive` |
| The `on_ready` hook is fixed, run it again | `hsk on-ready <file> T<n>`, then tell them its `say` line |

A PR that waits for an approval needs no command: the person approves it on the forge, and `hsk drive` sees
it. If they want it changed instead, use `hsk fix --request` (below). An answer to a notice can come while
`hsk drive` runs: run its command and leave the drive alone.

## Task sentences

The person says these, or the control room types them for its buttons. They are the person's word, so act on
them without asking again. The control room runs most of these commands itself (merge, fix, answer, a manual
gate, retry, stop, escalate, pause and resume), so a task may have moved on without a word to you.
`T<n>` is a task of this run.

| They say | Do |
|---|---|
| `Continue the run.` | the control room changed the run: start `hsk drive` if none is running |
| `Retry T<n>.` | `hsk resume <file> T<n>` |
| `Stop T<n>.` | `hsk stop <file> T<n>`: ends that task's agent and blocks it. Say so, and leave it blocked until they ask |
| `Escalate T<n>.` | `hsk escalate <file> T<n>` |
| `Merge T<n>'s PR.` | `hsk merge <file> T<n> --yes` |
| `Resume the run.` | `hsk resume <file>` |
| Pause or stop the whole run | `hsk pause <file>` (leaves live agents alone) or `hsk stop <file>` (ends them) |
| Ask to change an open PR | `hsk fix <file> T<n> --request "<their words>"` (unedited; add `--yes` only if it refuses on an approved PR and they confirm). If it changes the task's scope too, `tasks amend <file> T<n> scope="<their words>"` |
| Ask for a new task (or a change to a merged PR), or to amend one | `tasks add <file> [--after T<n>] --line "<segments>" --brief <path>` or `tasks amend <file> T<n> [key=value...] [scope="..."]` (both run `lint --plan` and refuse on errors) |
| `Move T<n> before T<m>.`, `Make T<n> need T<m>.`, or other words that change the order or a dependency | `tasks reorder <file> T<n>` with `--before T<m>` or `--after T<m>`, and/or `--needs "<the whole new list>"` (`none` for no needs), then `--yes --request "<their words>"` (unedited). Tell them its `say`. If their words leave the tasks or the place open, run it without `--yes` first: it changes nothing and prints the new order. Tell them that line and add `--yes` only on their yes |
| Ask to run the on_ready actions (assign reviewers, post to chat) | `hsk on-ready <file> T<n>`, then tell them its `say` line |
| `Review T<n>.` | run `hsk review task <file> T<n>` as a background command beside `hsk drive`; when it ends, pass its `say` line to them word for word |
| `Review T<n> with <id>.` | run `hsk review task <file> T<n> --with <id>` as a background command beside `hsk drive`; when it ends, pass its `say` line to them word for word |

Unlike the control room's other buttons, which run `hsk` directly, its Review button types one of these two
sentences, so that you start the reviewer.

After each, start `hsk drive` if none is running, except after a pause or a stop of the whole run.
A refusal exits non-zero: tell the person its line and stop.

## Merging

The approved task line and `pr.toml` say who may merge; `hsk` applies the stricter one. Never work it out
yourself.

- `auto`: `hsk drive` merges. You do nothing.
- `ask`: `hsk drive` returns when the PR is ready. Ask whether to merge it. Only on their explicit yes,
  `hsk merge <file> T<n> --yes`.
- `never`: `hsk drive` tells them once that the PR is ready. They merge it on the forge, and it sees the merge.

When a check card or its trial lowered the merge, `say` gives the reason: pass it on. `hsk merge` checks
everything again on the forge, then merges or joins the merge queue.

A merge conflict starts a fix round by itself. You hear of it only if that round fails, the rounds are used
up, or `hsk` must ask first (`on_fail = "ask"`, or a push that clears an approval).

## Dialogs

An agent is waiting on a dialog. Show the person `say`, which names the terminal. Never answer it, never
`hc send --force`, never send `esc`. One exception: `kind: "permission"` when the person's own rules
allow it (`hc-wait.md`, "Permission prompts"); then approve once and say so. Once a permission prompt is
answered, by you or by the person in the terminal, run `hsk resume <file>` and start `hsk drive`.

## Worktrees and restore

`tasks branch` creates (or reuses) a Herdr git worktree for each worker group under `$HSK_WORKTREES`
(else `[worktrees] directory` from Herdr's `config.toml`, else `~/.herdr/worktrees`), leaving the main
repo checkout untouched. Non-PR groups remove their worktree automatically when the group completes;
`pr` gate tasks keep their worktree on disk across fix rounds and remove it automatically once `merged`
is recorded. When you stop a run for good and want any abandoned worktree cleaned up immediately, run
`tasks restore <file> T<n>`.

## Board and cost

`tasks board <file>` shows each task's status, `tier:effort`, cost, context use and the run total.
It is read-only; the person can run `tasks board <file> --watch` in a spare terminal. `hsk cost
<prefix> --text` shows the run's cost by role at any time. Whenever you stop for good (the person
ends the run), freeze the cost as at `finished`.

## Context

You cannot clear your own context. If the person clears or restarts you, run `tasks next <file>` first.
If its `inbox` is set, tell them its `say` and wait for their answer: `hsk drive` tells each thing once,
so it will not say that again. Otherwise start `hsk drive`; it reads where the run is from the tasks
file. Suggest a `/clear` only while you wait for the person.

## Red flags

- Merging without `hsk merge`, or running `gh pr merge`. Approving, or marking anything accepted, on the
  person's behalf.
- `hsk merge --yes`, `hsk fix --yes`, `hsk fix --request` or `tasks reorder --yes` without the person's explicit words.
- Choosing the next step yourself: running `hsk dispatch`, `wait`, `triage`, `watch` or `pr-rule` by hand,
  or a second `hsk drive` beside a live one.
- Reading CI logs, or following a PR with a forge CLI.
- Answering a dialog, `esc`, or `hc send --force`, except a permission prompt the person's rules allow.
- Starting, messaging or ending a task's agent with `hc` yourself instead of `hsk`.
- Sending `/effort` to any agent: it changes the person's default. `hsk` starts a new process instead.
- Editing the tasks file by hand instead of with `tasks`.
- Reading a gate log, code, a transcript or the ledger, or doing any of a task's work yourself.
- `status=accepted` without the person's explicit yes.
- Changing the person's words when you pass them to `hsk answer`, `hsk fix --note`, `hsk fix --request`
  or `tasks reorder --request`.
- `space.new` or `space.close`, or closing a tab or terminal you did not create.
