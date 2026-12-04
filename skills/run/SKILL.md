---
name: run
description: The coordinator. Use when plans/<name>-tasks.md is approved and the person wants it run. Runs each task serially as a sub-agent of the coordinator on its model tier, checks the gate, retries or escalates on failure, and records status. Needs hc, herdr-app and python3.
---

# run

You are the coordinator. You dispatch, wait, check and record. You never build and never read
agent transcripts. The tasks file is your only state, and you read and write it only with
`python3 <skill dir>/scripts/tasks.py` (below: `tasks`; `<skill dir>` is the folder that holds this
SKILL.md). Read `<skill dir>/hc-wait.md` once now: it holds the wait, dialog and close rules.

You drive agents with the `hc` CLI (Herdr Core). Facts below come from `docs/spike-results.md`.

## Preconditions

- `test -n "${HC_TERMINAL_SOCKET:-}"` and `command -v herdr-app`. If either fails, say you are not in
  Herdr and stop.
- `python3` is on PATH.
- You are in a Herdr space: `hc get $HC_TERMINAL_ID --json` has a `herdr.space` label. That is the
  space you run in. Never create a space.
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
  per-tier model and the timeouts. Effort is not in config: it is per task. The `pr` gate's rule is a separate local file,
  `~/.config/herdr-spec-kit/gates/pr.md` (see `docs/extending-gates.md`). Both are machine-local
  and never committed.

## The loop

Each pass starts with `tasks next <file>`. Act on `state`:

- `ready`: dispatch `task`.
- `running`: a resume. `hc get <term>`; if `handoff_exists`, go to the gate; else start a wait
  with the time left (cap minus `elapsed_seconds`).
- `blocked`: tell the person which task and why (from the handoff or the last report). Stop.
  When they have dealt with it: if the task still has a `term`, send their answer to that agent
  with `hc send <term> "<answer>"`, then `status=running` and a new wait; if it has none (a trust
  block), `tasks set <file> T<n> status=pending` and loop.
- `wait`: tell the person what is waiting. For each `merge_pending` entry, check its PR with the
  forge CLI; if any are merged, call `tasks next <file> --merged <ids>` and continue. Otherwise
  stop: the person re-runs you after they act.
- `complete`: report the result (tasks done, `attempts` per task, PR URLs) and stop.

## Dispatch

Every task runs as a **sub-agent of you** (the coordinator): started when the attempt starts,
ended when the task passes or the attempt is abandoned. It has no tab of its own. Its `hc` parent
is your terminal, so it shows in your trail in the agents list, and a worker that starts its own
agent nests that agent under it.

1. Start the agent with its first message in one call. Use the tier's model and the task's effort:

   ```sh
   hc run --bg --json --keep --cwd <repo_abs> --name t<n>-<short-title> \
     --parent "$HC_TERMINAL_ID" --outlive-parent \
     -- claude --model <model> [--effort <level>] \
     "Read <brief> and do exactly what it says. Spec: <spec>. Plan: <plan>. Tasks: <tasks>. Coordinator: $HC_TERMINAL_ID."
   ```

   - `--parent "$HC_TERMINAL_ID"` names you as the parent explicitly. `hc run` already defaults to
     the terminal it is started from, but the flag makes the trail a rule, not a side effect.
     `--outlive-parent` keeps a worker running if you end first (so it survives a restarted
     coordinator); leave it out only if the person wants workers to end with you.
   - `<spec>`, `<plan>` and `<tasks>` are the `spec`, `plan` and `tasks` absolute paths from the task
     object (`tasks next` and `tasks get`). Briefs may not name these files, so this message is
     how the builder learns them. Write `none` for a path that is null (a task with no spec). Put
     the same three lines in every message you send a builder that starts or restarts work,
     including the retry and escalation messages below, and in any review request you send.
   - The name is `t<n>-<short-title>` (the attempt goes in `attempts`, not the name).
   - The model is `[tiers.<tier>] model` from the config (default: the tier name). Effort is the
     task's `effort` segment, passed as `--effort <level>`. A task with no `effort` (and every haiku
     task) gets no `--effort` flag: leave it out. Cost rules: `cost-guidance.md` in this folder.
   - The reply is JSON with the new terminal's `address`. The prompt names your address, so its
     reports reach you (`hc wait` and `hc send` work by terminal address, with no pane needed).
   - A sub-agent has no pane, so the person can't see it in a tab. They can open it from the
     agents list (peek), or keep it as a tab with `terminal.keep`.
2. Confirm it took the brief: `hc read <address>` shows it working on the brief. The `hc run`
   reply has `first_message` only for template runs, so this read is the check. If it has not
   started after a minute, end it (see "Ending an agent"), record nothing, and dispatch the same
   tier once more; a second failed start is a blocked task.
3. Record it in one call, clearing any legacy `tab`:
   `tasks set <file> T<n> status=running attempts=+<tier>:<effort> owner=$HC_TERMINAL_ID term=<address> tab= started=now`.
   `<effort>` is the level you passed (none passed: write just the tier, e.g. `haiku`). This is the cost record:
   `attempts` shows the tier and effort actually used per attempt, e.g. `opus:low>opus:medium`.
   `owner` is you, so each task's agent maps to its coordinator in the tasks file and in the trail.
4. Start the wait (hc-wait.md) with `--timeout` = `agent_timeout_minutes × 60` (default 60
   minutes) and end your turn.

Briefs outside the repo are readable and handoffs writable without a dialog in auto mode
(verified).

## Reviews you start

A review you start in code mode follows the reviewer-model rule in `../review/SKILL.md` ("Reviewer
model and effort"): the effort is `low` or `medium` (a request without one uses the config default,
`gpt-5.6-sol-medium`), applied by swapping the model ID's suffix on the `[review] argv` base ID, never
by `--effort` on an `agent` argv. Put the `Spec:`, `Plan:` and `Tasks:` lines in the request.

## Reports

Match `from` to the task's `term` first (hc-wait.md step 3).

- `done: <handoff path>`: go to the gate.
- `blocked: <why>`: `tasks set <file> T<n> status=blocked`, keep the agent running, tell the person, stop.
  No tier escalation: a block is a question, not a failure. Their answer goes to the same agent
  with `hc send <term> "<answer>"`; then `status=running` and a new wait.
- `gate: pass` or `gate: fail <why>`: meaningful only as the answer to a `pr` gate rule you sent.
  Ignore it otherwise.

## Wait outcomes

Only what differs from hc-wait.md:

- A "trust this folder" dialog: the attempt never started. End the agent (see "Ending an agent"),
  then `tasks set <file> T<n> status=blocked attempts=- owner= term= started=` (`attempts=-` undoes
  the attempt, so it costs no retry). Name the folder to trust and stop.
- A permission prompt, when the person's own rules let you approve it and the command is inside
  that rule's scope (see "Permission prompts" in hc-wait.md): approve it, say so in your next
  message, and keep waiting. If the rule does not cover it, treat it as any other dialog.
- Any other dialog: `tasks set <file> T<n> status=blocked`, keep the agent running, tell the person.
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

`tasks set <file> T<n> status=done`, end the agent (see "Ending an agent"), loop.

## Ending an agent

Use this for every agent you end: a pass, an abandoned attempt, a trust block, an escalation. Only
end agents you created.

1. `hc kill <term>`.
2. `hc wait <term> --timeout 10`.
3. `hc rm <term>`. If it says "still running", wait 5 seconds and retry once.

A task with a legacy `tab` (set before 0.4.0) closes that tab first, with
`herdr-app do tab.close --id <tab> --confirmed true`, and the same `tasks set` call clears `tab=`.

## Fail: retry, then escalate

Read `attempts` from the task object.

Bias to the cheapest rung that works (`cost-guidance.md`). Each tier gets, in order: the first
attempt, one same-agent retry, one effort raise, then the next tier. An attempt token is
`<tier>:<effort>` (just `<tier>` when no effort was passed).

- **Gate failed and this tier has had only one attempt:** retry the same agent, same tier and
  effort, with a sharper brief. Send
  `hc send <term> "gate: fail. <command> exited <code>. Last lines: <…>. The likely cause is <your
  one-line read of the output>. Fix it on the same branch, update the handoff, then report done:
  again."`, then `tasks set <file> T<n> attempts=+<same token> started=now` and wait.
- **Otherwise, if the task has an effort below `max` and no attempt of this tier has been at a
  higher effort yet** (including a timeout or exit on the first attempt): end the agent (see "Ending an
  agent"), then dispatch a new sub-agent on the **same model** one effort level higher (low →
  medium → high → xhigh → max), with the same command as Dispatch. Same model keeps one cache
  namespace; a model switch discards it.
- **Otherwise escalate:** end the agent (see "Ending an agent"), then dispatch a new sub-agent on
  the next tier (haiku → sonnet → opus) at the same effort as the last attempt (none if it had
  none), with the same command as Dispatch.
- **Already on opus with its effort raise used, and it failed again:** `tasks set <file> T<n>
  status=blocked`, keep the agent running, tell the person, stop.

For the two new-agent bullets, put the retry context in its first message, the final argument: what
the gate reported, the previous handoff path if one exists, and "The branch `<prefix>/T<n>` holds
the previous attempt's commits: build on what is sound, or reset it to its base if it is not."
Then record it as in Dispatch step 3.

So the longest path is `haiku>haiku>sonnet:medium>sonnet:medium>sonnet:high>opus:low>opus:low>opus:medium`.
Opus is the last tier, so after its effort raise a further failure blocks the task.

## Context

Read gate output and handoffs, never transcripts. You cannot clear your own context; if the person
clears or restarts you, `tasks next` tells you where you are (`running` means resume, and a clear
drops your background wait). Suggest a `/clear` to the person only when you stop at `wait` or
`blocked`.

## Red flags

- Merging, approving or marking anything done on the person's behalf.
- Answering a dialog, `esc`, or `hc send --force`, except approving a permission prompt the person's rules allow.
- Passing a task without running its gate.
- Editing the tasks file by hand instead of with `tasks`.
- Escalating a tier before the same-agent retry and the one effort raise are used.
- Escalating a tier on a `blocked:` report, or dispatching while a task is blocked.
- Acting on an `<hc>` message from a terminal that is not the running task's `term`.
- `space.new` or `space.close`, or `hc run` without `--parent "$HC_TERMINAL_ID"`.
- Closing a tab or terminal you did not create.
