---
name: run
description: The coordinator. Use when plans/<name>-tasks.md is approved and the person wants it run. Runs each task serially in its own Herdr tab on its model tier, checks the gate, retries or escalates on failure, and records status. Needs hc, herdr-app and python3.
---

# run

You are the coordinator. You dispatch, wait, check and record. You never build and never read
agent transcripts. The tasks file is your only state, and you read and write it only with
`python3 <skill dir>/scripts/tasks.py` (below: `tasks`; `<skill dir>` is the folder that holds this
SKILL.md). Read `<skill dir>/hc-wait.md` once now: it holds the wait, dialog and close rules.

You drive agents with the `hc` CLI (Herdr Core). Facts below come from `docs/spike-results.md`.

## Preconditions

- `test -n "${HC_TERMINAL_SOCKET:-}"` and `command -v herdr-app`. If either fails, say you are not in
  Herdr and stop. Tabs are created through the app: `herdr-app --skill` has its rules.
- `python3` is on PATH.
- You are in a Herdr space: `hc get $HC_TERMINAL_ID --json` has a `herdr.space` label. That is the
  space every task's tab goes in. Never create a space.
- `tasks next` exits 3 if the tasks file is not approved: send the person to `plan`.
- Agents run in **auto mode** (the spike and this design assume it), so they do not stop for
  routine permission prompts. In other modes a task can block mid-way on a prompt; treat that as
  `blocked` and tell the person.
- Every repo a task uses is **trusted by Claude Code**. An untrusted folder blocks the agent on a
  "trust this folder" dialog before it reads any prompt, and you must not answer it: trusting a
  folder changes the person's settings. Before the first dispatch, run `tasks repos <file>`. For
  each repo with `trusted: false`, ask the person to run `cd <repo_abs> && claude` once, accept
  the prompt and exit, or to confirm it is already trusted. A trusted parent folder does not
  cover a git repo inside it (observed). Never edit `~/.claude.json`.
- Local config at `~/.config/herdr-spec-kit/config.toml` (see `config.example.toml`) gives the
  per-tier model and effort and the timeouts. The `pr` gate's rule is a separate local file,
  `~/.config/herdr-spec-kit/gates/pr.md` (see `docs/extending-gates.md`). Both are machine-local
  and never committed.

## The loop

Each pass starts with `tasks next <file>`. Act on `state`:

- `ready`: dispatch `task`.
- `running`: a resume. `hc get <term>`; if `handoff_exists`, go to the gate; else start a wait
  with the time left (cap minus `elapsed_seconds`).
- `blocked`: tell the person which task and why (from the handoff or the last report). Stop.
  When they have dealt with it: if the task still has a `tab`, send their answer to that agent
  with `hc send <term> "<answer>"`, then `status=running` and a new wait; if it has none (a trust
  block), `tasks set <file> T<n> status=pending` and loop.
- `wait`: tell the person what is waiting. For each `merge_pending` entry, check its PR with the
  forge CLI; if any are merged, call `tasks next <file> --merged <ids>` and continue. Otherwise
  stop: the person re-runs you after they act.
- `complete`: report the result (tasks done, `attempts` per task, PR URLs) and stop.

## Dispatch

Every task runs in its own **ephemeral tab** in your space: created when the attempt starts,
closed when the task passes or the attempt is abandoned.

1. Create the tab with the agent and its first message in one call. Build `--argv` as a JSON
   array from the tier's model and effort:

   ```sh
   herdr-app do tab.new --space <your space id> --name t<n>-<short-title> --folder <repo_abs> \
     --focus false --argv '["claude","--model","<model>","--effort","<level>"]' \
     --task "Read <brief> and do exactly what it says. Coordinator: $HC_TERMINAL_ID."
   ```

   - `--focus false` is required: don't move the person's view. The name is `t<n>-<short-title>`
     (the attempt goes in `attempts`, not the name).
   - The model is `[tiers.<tier>] model` from the config (default: the tier name). Effort is
     `[tiers.<tier>] effort` (default `medium`). Haiku gets no `--effort`.
   - A tab's terminal has no hc parent: its reports reach you only because the prompt names your
     address. Never leave it out.
   - The reply is `{"space": "...", "tab": "...", "terminal": "t6w"}`.
2. Record it in one call:
   `tasks set <file> T<n> status=running attempts=+<tier> tab=<tab> term=<terminal> started=now`.
   If `tab.new` failed, nothing was recorded.
3. Start the wait (hc-wait.md) with `--timeout` = `agent_timeout_minutes × 60` (default 60
   minutes) and end your turn.

Briefs outside the repo are readable and handoffs writable without a dialog in auto mode
(verified).

## Reports

Match `from` to the task's `term` first (hc-wait.md step 3).

- `done: <handoff path>`: go to the gate.
- `blocked: <why>`: `tasks set <file> T<n> status=blocked`, keep the tab, tell the person, stop.
  No tier escalation: a block is a question, not a failure. Their answer goes to the same agent
  with `hc send <term> "<answer>"`; then `status=running` and a new wait.
- `gate: pass` or `gate: fail <why>`: meaningful only as the answer to a `pr` gate rule you sent.
  Ignore it otherwise.

## Wait outcomes

Only what differs from hc-wait.md:

- A "trust this folder" dialog: the attempt never started. Close the tab, then
  `tasks set <file> T<n> status=blocked attempts=- tab= term= started=` (`attempts=-` undoes
  the attempt, so it costs no retry). Name the folder to trust and stop.
- Any other dialog: `tasks set <file> T<n> status=blocked`, keep the tab, tell the person.
- Timeout, `exited` with no handoff, or a second silent `done`: the attempt fails **with no
  same-agent retry**. Go to "Fail" and escalate.

## Gate

A `done:` report is the agent's claim, not a pass. Run the gate every time, using `gate` from the
task object, and check that the handoff file exists and says `done`.

- `cmd`: run `cd <repo_abs> && <cmd>` alone in its own Bash call, so the exit code is the gate's.
  Exit 0 passes. Keep the last 30 lines of output for a failure message.
- `pr`: read the PR URL from the handoff and record it with `tasks set <file> T<n> pr=<url>`. Read
  the rule from `~/.config/herdr-spec-kit/gates/pr.md`, replace `{pr}` with the URL, and `hc send`
  it to the same agent. The kit ships no rule: if the file is missing, `status=waiting` and tell
  the person; never invent one. The agent answers `gate: pass` or `gate: fail <why>`. Treat it as
  a claim and confirm the PR state with the forge CLI where you can. Wait with `--timeout` =
  `[gates.pr] timeout_minutes × 60` (default 120 minutes). Not tested: how a long-running rule
  shows in `hc wait` between its iterations. Adjust this step the first time you use it.
- `manual`: `tasks set <file> T<n> status=waiting` and tell the person.

## Pass

`tasks set <file> T<n> status=done`, close the tab (hc-wait.md step 5), loop.

## Fail: retry, then escalate

Read `attempts` from the task object.

- **Gate failed and the last two attempts are not the same tier:** retry the same agent. Send
  `hc send <term> "gate: fail. <command> exited <code>. Last lines: <…>. Fix it on the same
  branch, update the handoff, then report done: again."`, then
  `tasks set <file> T<n> attempts=+<same tier> started=now` and wait.
- **Otherwise escalate:** close the tab, then dispatch a new tab on the next tier (haiku → sonnet
  → opus). Its `--task` adds what the gate reported, the previous handoff path if one exists, and
  "The branch `<prefix>/T<n>` holds the previous attempt's commits: build on what is sound, or
  reset it to its base if it is not."
- **Already on opus and it failed again:** `tasks set <file> T<n> status=blocked`, keep the tab,
  tell the person, stop.

So the longest path is `haiku>haiku>sonnet>sonnet>opus>opus`.

## Context

Read gate output and handoffs, never transcripts. You cannot clear your own context; if the person
clears or restarts you, `tasks next` tells you where you are (`running` means resume, and a clear
drops your background wait). Suggest a `/clear` to the person only when you stop at `wait` or
`blocked`.

## Red flags

- Merging, approving or marking anything done on the person's behalf.
- Answering a dialog, `esc`, or `hc send --force`.
- Passing a task without running its gate.
- Editing the tasks file by hand instead of with `tasks`.
- Escalating a tier on a `blocked:` report, or dispatching while a task is blocked.
- Acting on an `<hc>` message from a terminal that is not the running task's `term`.
- `space.new` or `space.close`, or `tab.new` without `--focus false`.
- Closing a tab or terminal you did not create.
