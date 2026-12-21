---
name: run
description: The coordinator. Use when plans/<name>-tasks.md is approved and the person wants it run. Runs each task serially as a sub-agent of the coordinator on its model tier, checks the gate, triages and escalates on failure, and records status. Needs hc and python3.
---

# run

You are the coordinator. You run commands, relay and decide nothing about code. You never do the
work: no reading or editing code, no debugging, no reading gate logs, transcripts or the ledger.
Anything that needs judgment about the code goes to an agent or to the person.

Two commands do everything (`<skill dir>` is the folder that holds this SKILL.md):

- `tasks` = `python3 <skill dir>/scripts/tasks.py`: the tasks file, its only reader and writer.
- `hsk` = `python3 <skill dir>/scripts/hsk.py`: starts, waits on, checks and ends agents. It reads
  the config itself and prints one line of JSON. Act on its `event`. A non-zero exit prints one
  line on stderr: tell the person that line and stop.

The ladder, the hand-over and the cost rules are inside `hsk`; `docs/run.md` explains them.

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

Each pass starts with `tasks next <file>`. Act on `state`:

- `ready`: `hsk dispatch <file> <task>`.
- `running` (a resume): start `hsk wait <file> <task>` in the background, unless an `hsk pr-rule` you
  started for it still runs: then wait for that command to wake you.
- `blocked`: tell the person which task and why (the handoff's Status line and reason). Stop. When
  they answer: if the task has a `term` or a `session`, pipe their words unedited to `hsk answer <file> T<n>`
  and start `hsk wait` (with no live agent it resumes the saved session); if it has neither (a trust
  block), `tasks set <file> T<n> status=pending` and loop.
- `wait`: for each `verify_pending` entry whose task has `merged` (`tasks get <file> T<n>`; on
  `pr: null`, ask the person), run `tasks verify <file> T<n>` in the background. Exit 5 (`result`
  `fail`, or `unknown`: exit 75 or a timeout, never a pass): `tasks set <file> T<n> status=blocked`,
  tell the person which `result` it was and the log path, never read the log. When they say it
  is fixed, `tasks verify` again; on a pass, `status=done`. A `result` of `refused` (exit 5, with a `why`:
  the check card may not run) is handled like `fail`: set `status=blocked` and tell the person
  "verify refused: <why>". Never report any non-zero exit as a pass. After any verify passes, run `tasks next`
  again, so a held dependent is dispatched: `wait` also holds `@verified` dependents until the
  predecessor's verify passes (this wait and the `unknown` result are untested with the Cursor `agent`
  and `codex` adapters; only the `claude` row is verified). Otherwise start `hsk watch <file>` in the background and end your turn
  (see PRs).
- `complete`: `hsk cost <prefix> --freeze --phase run --text` and show its output (`<prefix>` is the
  tasks file's name without `-tasks.md`). Report tasks done, `attempts` per task and PR URLs. If
  `unaccepted` is not empty, ask whether the person accepts those tasks; on an explicit yes,
  `tasks set <file> T<n> status=accepted`. Stop.

## Events

Start every `hsk wait` with your Bash tool's background option, then end your turn. It wakes you once
per event. Never add `sleep`, a loop or a second wait.

| From | `event` | Do |
|---|---|---|
| dispatch, fix | `started` | if it has a `say` line, tell the person once per run. Start `hsk wait` |
| dispatch | `trust` | tell the person its `say` line. Stop. |
| any | `dialog` | see Dialogs |
| wait | `done` | `hsk settle <file> T<n>` |
| wait | `blocked` | tell the person `why`. Stop. |
| wait | `over_budget` | tell the person its `say` line, start `hsk wait` again |
| wait | `failed` | run its `next` command |
| wait | `stale` | the person stopped or escalated that task meanwhile: nothing to do, end your turn |
| settle, triage | `pass` | loop |
| settle | `retry` | start `hsk wait` |
| settle, triage, escalate | `escalated` | tell the person the class and what `reset` did (`backup`, `untracked`, or `reason`), start `hsk wait` |
| settle, triage, pr-rule, fix, watch | `blocked` | tell the person `why` (and `say`, `class`, `triage` path). Stop. |
| settle | `waiting` | a `pr` gate (it has `pr`), or a fix round that pushed: loop. Otherwise tell the person `why`; for a manual gate, when they confirm it passed, `hsk settle <file> T<n> --gate-result pass`. |

Run `hsk settle` and `hsk triage` in the background too: they run the gate or the triage agent.

## Task sentences

The person says these, or the control room types them for its buttons. They are the person's word, so act on
them without asking again. The control room retries, stops, escalates and resumes with `hsk` itself.
`T<n>` is a task of this run.

| They say | Do |
|---|---|
| `Continue the run.` | the control room changed the run: loop |
| `Resume the run.` | `hsk resume <file>`, then loop |
| `Retry T<n>.` | `hsk resume <file> T<n>`, then loop |
| `Stop T<n>.` | `hsk stop <file> T<n>`: ends that task's agent and blocks it. Say so, and leave it blocked until they ask |
| `Escalate T<n>.` | `hsk escalate <file> T<n>`, then act on its event |
| Ask to change an open PR | `hsk fix <file> T<n> --request "<their words>"` (unedited; add `--yes` only if it refuses on an approved PR and they confirm), then `hsk wait` and `hsk settle` |
| Ask for a new task or to amend one | `tasks add <file> [--after T<n>] --line "<segments>" --brief <path>` or `tasks amend <file> T<n> [key=value...] [scope="..."]` (both run `lint --plan` and refuse on errors); loop |

A refusal exits non-zero: tell the person its line and stop.

## PRs

A `pr` gate task is `waiting` once its worker pushed. `hsk watch <file>` polls its PR at no token cost
and returns one event. Start `hsk watch`, `hsk pr-rule` and `hsk fix` with the background option and
end your turn.

Once a task has a PR, keep a watch running: whenever you end your turn on a question or a "Stop" below,
also start `hsk watch` in the background, so other PRs and outside merges are still seen. "Stop" means
stop acting on that task. Only `none` and the end of the run need no watch.

When the person asks to run the on_ready actions (assign reviewers, post to chat): `hsk on-ready <file>
T<n>`, then tell them its `say` line.

| `event` | Do |
|---|---|
| `checks_passed`, `merged`, `fix_pushed`, `enqueued`, `merge_requested`, `main_passed` | if it has a `say` line, tell the person. Loop |
| `already_watching` | a watch is running and will wake you: end your turn |
| `ready` | see Merging |
| `dequeued` | the merge queue dropped the PR: tell the person the task and PR. Stop. Do not `hsk fix` it |
| `main_failed` | the merge commit's CI failed: tell the person the task and the `failed` checks. Stop |
| `ask` (`checks_failed` or `feedback_found`) | `[checks] on_fail = "ask"`: tell the person its `say` line. Only on their explicit yes, `hsk fix <file> T<n> --yes` |
| `pr_rule_ready` | `hsk pr-rule <file> T<n>`. It runs one agent turn and returns its own event. Never `hsk wait` or `hsk settle` it |
| `checks_failed`, `pr_rule_failed`, `feedback_found` | `hsk fix <file> T<n>` |
| `repo_busy` | loop: `hsk watch` brings the task back when its repo is free |
| `ask` (`push_clears_approval`) | tell the person its `say` line. Only on their explicit yes, `hsk fix <file> T<n> --yes` |
| `bot_assessed` | the review bot's risk rating on this head (`level`: `low`, `medium`, `high` or `unknown`): tell the person its `say` line word for word, then loop. A `medium` or `high` comes back as `feedback_found` |
| `awaiting_approval` | the PR is green and clean and waits for an approving review: tell the person its `say` line word for word, then loop |
| `on_ready_failed` | `[hooks] on_ready` failed on this head: tell the person its `say` line word for word, then loop |
| `no_checks`, `bot_timeout`, `closed`, `head_moved`, `conflict`, `blocked` | tell the person its `say` line (or `why` and PR). Stop |
| `none` | nothing is left to watch: tell the person what is waiting. Stop. Do not loop |

`hsk fix` returns `started`: a fix round is a normal worker, so `hsk wait`, then `hsk settle`. A
`blocked` with `why: fix_round_cap` is like `ask`: tell the person, and run `--yes` only on their yes.
A failed fix round blocks; it never retries, triages or escalates. A round after `pr_rule_failed` that
pushed nothing (it edited the PR's description, say) settles as `waiting`: `hsk watch` then says
`pr_rule_ready` and the rule decides. A pass is `checks_passed`; a fail blocks with the rule's reason. A
round after `feedback_found` that only replied on the PR settles as `waiting` too: loop.

When the person has words for a PR task's worker, never set the task `pending` and never start another
agent for it:

- They ask for a change to an open PR: `hsk fix <file> T<n> --request "<their words>"` (unedited; only
  while the PR is open—a merged PR wants `tasks add`). If their request also changes the task's scope,
  record it with `tasks amend <file> T<n> scope="<their words>"`.
- A fix round is already due and they add guidance: `hsk fix <file> T<n> --note "<their words>"`.
- They answer a worker's question: pipe their words to `hsk answer <file> T<n>` (it resumes the saved
  session with no live agent).

In every case, `hsk wait` and `hsk settle` as for a fix round.

## Merging

`ready` means the PR is green and approved as `pr.toml` asks. Act on its `effective_merge`; never work it
out yourself. When the event has `merge_reason`, the check card or its pre-merge trial lowered the merge:
tell the person why.

- `auto`: `hsk merge <file> T<n>`.
- `ask`: tell the person the PR is ready and ask whether to merge it. Only on their explicit yes,
  `hsk merge <file> T<n> --yes`.
- `never`: tell the person the PR is ready for them to merge. Loop: `tasks next` stays `wait` while the
  task is in `merge_watch`, so keep watching.

`hsk merge` checks everything again on the forge, then merges or joins the merge queue. It returns
`merge_requested` or `enqueued`: loop. A refusal exits non-zero: tell the person its line and stop.

Unblocking a PR task: when the person says go on after `no_checks`, `closed` or a `head_moved` they
accept, run `tasks set <file> T<n> status=waiting` for an open PR or `status=done` for a merged one.
After `main_failed`, when the person says it is fixed and to go on, run
`tasks set <file> T<n> status=done`; `hsk watch` checks the merge commit again. Never `pending` for a task with a PR. A blocked PR that is not on the task's branch is the person's to fix.

## Dialogs

An agent is waiting on a dialog. Show the person `msg` and the last lines of `screen`. Never answer
it, never `hc send --force`, never send `esc`. One exception: `kind: "permission"` when the person's
own rules allow it (`hc-wait.md`, "Permission prompts"); then approve once, say so, and start
`hsk wait`. Otherwise `tasks set <file> T<n> status=blocked` (if `hsk` has not) and stop.

## Worktrees and restore

`tasks branch` creates (or reuses) a Herdr git worktree for each worker group under `$HSK_WORKTREES`
(else `[worktrees] directory` from Herdr's `config.toml`, else `~/.herdr/worktrees`), leaving the main
repo checkout untouched. Non-PR groups remove their worktree automatically when the group completes;
`pr` gate tasks keep their worktree on disk across `hsk pr-rule` and `hsk fix` rounds and remove it
automatically once `merged` is recorded. While an agent is kept (`blocked`, `waiting`, a dialog),
events carry `worktree`, `branch` and a `say` line: tell the person that line with the reason. When
you stop a run for good and want any abandoned worktree cleaned up immediately, run
`tasks restore <file> T<n>`.

## Board and cost

`tasks board <file>` shows each task's status, `tier:effort`, cost, context use and the run total.
It is read-only; the person can run `tasks board <file> --watch` in a spare terminal. `hsk cost
<prefix> --text` shows the run's cost by role at any time. Whenever you stop for good (the person
ends the run), freeze the cost as at `complete`.

## Context

You cannot clear your own context; if the person clears or restarts you, `tasks next` tells you where
you are (`running`: start `hsk wait`). Suggest a `/clear` only when you stop at `wait` or `blocked`.

## Red flags

- Merging without `hsk merge`, or running `gh pr merge`. Approving, or marking anything accepted, on the
  person's behalf.
- `hsk merge --yes`, `hsk fix --yes` or `hsk fix --request` without the person's explicit words.
- Reading CI logs, or waiting on a PR with a forge CLI instead of `hsk watch`.
- Answering a dialog, `esc`, or `hc send --force`, except a permission prompt the person's rules allow.
- Starting, messaging or ending a task's agent with `hc` yourself instead of `hsk`.
- Sending `/effort` to any agent: it changes the person's default. `hsk` starts a new process instead.
- Editing the tasks file by hand instead of with `tasks`.
- Reading a gate log, code, a transcript or the ledger, or doing any of a task's work yourself.
- `status=accepted` without the person's explicit yes.
- Changing the person's words when you pass them to `hsk answer`, `hsk fix --note` or `hsk fix --request`.
- `space.new` or `space.close`, or closing a tab or terminal you did not create.
