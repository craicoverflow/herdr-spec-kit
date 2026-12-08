---
name: run
description: The coordinator. Use when plans/<name>-tasks.md is approved and the person wants it run. Runs each task serially as a sub-agent of the coordinator on its model tier, checks the gate, triages and escalates on failure, and records status. Needs hc and python3.
---

# run

You are the coordinator. You dispatch, wait, check and record, and nothing else, whatever model
you are. You never do the work: no reading or editing code, no debugging a failure, no fixing a
gate, no reading gate logs or agent transcripts. Anything that needs judgment about the code goes
to an agent or to the person. The tasks file is your only state, and you read and write it only with
`python3 <skill dir>/scripts/tasks.py` (below: `tasks`; `<skill dir>` is the folder that holds this
SKILL.md). Read `<skill dir>/hc-wait.md` once now: it holds the wait, dialog and close rules.

You drive agents with the `hc` CLI (Herdr Core). Facts below come from `docs/spike-results.md`.

## Preconditions

- **A dedicated session.** The coordinator only runs commands and relays, so it needs no strong
  model. If this session carries a spec or plan relay, or runs on Sonnet or Opus, suggest once that
  the person starts a new session with `claude --model haiku` (add `CLAUDE_CODE_PROMPT_CACHE_TTL=1h`
  on API-key billing) and runs `/herdr-spec-kit:run` there. Switching with `/model` drops the cache.
- `test -n "${HC_TERMINAL_SOCKET:-}"`. If it fails, say you are not in Herdr and stop.
- `python3` is on PATH.
- You are in a Herdr space: `hc get $HC_TERMINAL_ID --json` has a `herdr.space` label. That is the
  space you run in. Never create a space.
- `tasks next` exits 3 if the tasks file is not approved: send the person to `plan`.
- Agents run in **auto mode** (the spike and this design assume it). Auto mode still stops on a
  permission "ask" rule and on a question to the person; treat either as `blocked`.
- **Ask rules:** `tasks repos <file>` also lists each repo's `ask_rules`. If there are any, tell the
  person which commands will stop a worker before the first dispatch, and name them in the
  worker's first message: "Avoid commands matching: <rules>."
- Every repo a task uses is **trusted by Claude Code**. An untrusted folder blocks the agent on a
  "trust this folder" dialog before it reads any prompt, and you must not answer it: trusting a
  folder changes the person's settings. Before the first dispatch, run `tasks repos <file>`. For
  each repo with `trusted: false`, ask the person to run `cd <repo_abs> && claude` once, accept
  the prompt and exit, or to confirm it is already trusted. A trusted parent folder does not
  cover a git repo inside it (observed). Never edit `~/.claude.json`.
- Local config at `~/.config/herdr-spec-kit/config.toml` (see `config.example.toml`) gives the
  per-tier model and the timeouts. Task effort is not in config: it is per task. The `pr` gate's rule is a separate local file,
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
  block), `tasks set <file> T<n> status=pending` and loop. If you stopped because `tasks reset`
  failed, then instead of looping to a plain Dispatch, run `tasks reset` again and carry on the
  ladder under "Fail" (step 4c): the tier above the last attempt, with what `reset` reported.
- `wait`: tell the person what is waiting. For each `merge_pending` entry, check its PR with the
  forge CLI; if any are merged, call `tasks next <file> --merged <ids>` and continue. Also check
  the PR of each `verify_pending` entry the same way; for each one now merged, run
  `tasks verify <file> T<n>` (in the background; it caps itself at 30 minutes) before continuing.
  An entry with `pr: null`: ask the person whether the change is merged, and on a yes run
  `tasks verify`. Exit 5 means the post-merge check failed: `tasks set <file> T<n> status=blocked`
  and tell the person the log path `plans/<prefix>-handoffs/T<n>-verify.log`. Never read that log.
  Nothing is reverted, synced or rolled back. When the person says it is fixed, run `tasks verify`
  again; on a pass, `tasks set <file> T<n> status=done`. If nothing was merged, stop: the person
  re-runs you after they act.
- `complete`: no `verify_pending` is left, so every post-merge check has passed. Freeze the run's
  cost with `python3 <skill dir>/scripts/hsk.py cost <prefix> --freeze --phase run --text` and show its
  output. Report the result (tasks done, `attempts` per task, PR URLs). If `unaccepted` is not
  empty, ask the person whether they accept those tasks. On an explicit yes for a task,
  `tasks set <file> T<n> status=accepted`. Then stop.

## Workers

Tasks with the same `worker` run on **one agent**, in order, on one branch with one PR. A task
without `worker` is a group of one. The task object gives `group`, `last_in_group`, `branch`,
`worker_tier` (the highest tier in the group, which overrides each task's own) and `worker_term`
(the group's live agent, if an earlier task started one).

## Branch

Before each dispatch or hand-over, `tasks branch <file> T<n> --base <base>`, with the base from the
brief's Branch line (read only that line; `--base` is ignored once the branch exists). The branch
is named for the group's first task, so a retry never invents another. Exit 4 means git refused
(usually uncommitted changes): `status=blocked`, tell the person, stop. Never stash, reset or
delete anything yourself; `tasks reset` (under "Fail") is the only way back.

`tasks restore <file> T<n>` puts the repo back on the branch it was on. Run it after ending the
agent of a group's last task, or when you abandon a group for good. If it exits 4, tell the person.

**Leaving the branch:** whenever you stop and no agent of yours is still running on the repo, run
`tasks restore`. While an agent is kept running (blocked, `waiting`), leave the checkout, and tell
the person which branch it is on and that `tasks restore <file> T<n>` takes it back. If `restore`
exits 4, tell the person and carry on only if the next task is in another repo.

## Dispatch

**Hand-over:** if `worker_term` is set, `hc get` shows it alive and `worker_owner` is your own
terminal, do not start an agent. (Alive but owned by another coordinator terminal: end it and
start a new one.) If the task's `effort` differs from the effort the agent is running at (its last `attempts`
token in the group), first send `env -u HC_TERMINAL_ID hc send <worker_term> "/effort <level>"` (probe V1: it changes the next request,
keeps the cache and survives `/clear`; plain `hc send` inside hc wraps the text, so the slash command would not run, and
`--if idle` is refused after a `done`) and `hc read` to see it took. Record the attempt as `attempts=+<tier>:<level>`. The model
stays fixed for the group; each task runs at its own effort.

**`/clear` at hand-over.** Unless the next task's line has the flag `carry` (tightly coupled work whose combined
context stays under about 60k tokens), first send `hc send --if idle <worker_term> "/clear"` (plain `hc send`
if the status is `done`, as `--if idle` is refused then), so the next task starts with an empty context. A `/clear` starts a new
transcript with a `derived-from` record (probe V3); `tasks cost` and `tasks board` follow it. Then, in every case,
send the `/effort <level>` above when the effort differs (probe V1: the effort survives `/clear`, so it is not
needed again after it), then the "Next task" message. Never start a reusable worker with `--disable-slash-commands`:
probe V2 showed that neither `/clear` nor `/effort` works with it.

Then send
`hc send <worker_term> "Follow <kit>/skills/build/SKILL.md. Next task: read <brief> and do exactly what it says. Same branch.
Coordinator: $HC_TERMINAL_ID."`, confirm with `hc read` that it
has started on the new brief (as in step 2), then record it as in step 3 with `term=<worker_term>`, `started=$START` (taken just before the `/clear` or the Next task message) and `session=<uuid>`
copied from the earlier task of the group (`tasks get <file> <earlier T>` shows its `session`; no new agent starts, so no new UUID),
and wait. A `done` status from before it started is not a finish. If that agent is gone, start a
new one as below.

Every task runs as a **sub-agent of you** (the coordinator): started when the attempt starts,
ended when the task passes or the attempt is abandoned. It has no tab of its own. Its `hc` parent
is your terminal, so it shows in your trail in the agents list, and a worker that starts its own
agent nests that agent under it.

0. Make a session ID: `python3 -c 'import uuid;print(uuid.uuid4())'`. It names the worker's transcript, so `tasks cost` and `hsk cost` can find it later.
   Also take the start time now: `START=$(date -u +%Y-%m-%dT%H:%M:%SZ)`. You record it as `started` in step 3. Do not use
   `started=now` there: the worker is already making requests by the time you have confirmed it started (T29 live run:
   5 of 10 requests fell before `started` and were missing from the ledger line), and `tasks cost` counts only requests at or after `started`.
1. Start the agent with its first message in one call. Use the model of `worker_tier` and the task's own `effort` (a hand-over later changes it with `/effort`):

   ```sh
   sh=$(python3 <skill dir>/scripts/hsk.py argv --role worker --run <prefix> --task T<n> --session <uuid> \
       --model <model> [--effort <level>] --settings '<settings json>' --print sh \
       --prompt "Follow <kit>/skills/build/SKILL.md. Read <brief> and do exactly what it says. Branch: <branch>. Spec: <spec>. Plan: <plan>. Tasks: <tasks>. Coordinator: $HC_TERMINAL_ID. <ask rules line>") &&
   eval "hc run --bg --json --keep --cwd <repo_abs> --name t<n>-<short-title> --parent $HC_TERMINAL_ID --outlive-parent -- $sh"
   ```

   - `hsk argv` builds the whole command: the absolute `claude` path, `--session-id`, the lean start
     (connectors off, the skill-list budget, `--exclude-dynamic-system-prompt-sections`; see `[lean]` in
     `config.example.toml`), `[workers] extra_args`, the kit's variables (`HSK_RUN`, `HSK_ROLE`,
     `HSK_COORDINATOR_SESSION`) and one `--settings` JSON with yours merged in. It also registers the
     worker for `hsk cost`. `<prefix>` is the tasks file's name without `-tasks.md`.
   - **Your `--settings` JSON** always holds
     `"statusLine": {"type": "command", "command": "python3 <kit>/skills/run/scripts/statusline.py"}`. When the task has an
     `advisor <model>` segment, or `attempt_advisor` is set (a tier-up from haiku), it also holds `"advisorModel": "<model>"` (probe V4: the advisor runs with this setting and
     its usage is in the transcript; there is no `--advisor` flag). If an advisor cannot be set on the installed Claude Code,
     pass no advisor and say in the dispatch text to the person that advisors are unavailable on this version. Example:
     `--settings '{"statusLine":{"type":"command","command":"python3 /kit/skills/run/scripts/statusline.py"},"advisorModel":"opus"}'`.
   - `--parent "$HC_TERMINAL_ID"` names you as the parent explicitly. `hc run` already defaults to
     the terminal it is started from, but the flag makes the trail a rule, not a side effect.
     `--outlive-parent` keeps a worker running if you end first (so it survives a restarted
     coordinator); leave it out only if the person wants workers to end with you.
   - `<branch>` is what `tasks branch` printed (`none` if it printed null). `<ask rules line>` is
     "Avoid commands matching: <rules>." for the repo's `ask_rules`, or nothing. Every dispatch and
     retry carries it.
   - `<spec>`, `<plan>` and `<tasks>` are the `spec`, `plan` and `tasks` absolute paths from the task
     object (`tasks next` and `tasks get`). Briefs may not name these files, so this message is
     how the builder learns them. Write `none` for a path that is null (a task with no spec). Put
     the same three lines in every message you send a builder that starts or restarts work,
     including the retry and escalation messages below, and in any review request you send.
   - `<kit>` is the absolute path of the folder that holds `skills/` (your own skill dir,
     `<skill dir>/../..`). Every message that starts or restarts work (dispatch, hand-over, retry,
     escalation) starts with `Follow <kit>/skills/build/SKILL.md.` so the worker loads the build
     skill, then the text shown.
   - The name is `t<n>-<short-title>` (the attempt goes in `attempts`, not the name).
   - The model is `[tiers.<tier>] model` from the config (default: the tier name). Effort is
     the task's own `effort`,
     passed as `--effort <level>`. When it is null, pass no `--effort`
     flag. When escalating (step 4c), use the same effort as the last attempt. Cost rules: `cost-guidance.md` in this folder.
   - The reply is JSON with the new terminal's `address`. The prompt names your address, so its
     reports reach you (`hc wait` and `hc send` work by terminal address, with no pane needed).
   - A sub-agent has no pane, so the person can't see it in a tab. They can open it from the
     agents list (peek), or keep it as a tab with `terminal.keep`.
2. Confirm it took the brief: `hc read <address>` shows it working on the brief. The `hc run`
   reply has `first_message` only for template runs, so this read is the check. If it has not
   started after a minute, end it (see "Ending an agent"), record nothing, and dispatch the same
   tier once more; a second failed start is a blocked task.
3. Record it in one call, clearing any legacy `tab`. `<tier>` is the tier you actually started
   (`worker_tier`, or the higher one when escalating):
   `tasks set <file> T<n> status=running attempts=+<tier>:<effort> owner=$HC_TERMINAL_ID term=<address> tab= started=$START session=<uuid>`.
   `<effort>` is the level you passed (none passed: write just the tier, e.g. `haiku`). `attempts`
   shows the tier and effort actually used per attempt, e.g. `opus:low>opus:medium`. The cost
   record is the ledger, written by `tasks cost` (see "Cost"). Every new attempt sets `started` to the time you took
   just before you started or messaged the agent (`$START`): a dispatch, a same-agent retry, an effort raise and a hand-over.
   `owner` is you, so each task's agent maps to its coordinator in the tasks file and in the trail.
4. Start the wait (hc-wait.md) with `--timeout` = `agent_timeout_minutes × 60` (default 60
   minutes) and end your turn.

Briefs outside the repo are readable and handoffs writable without a dialog in auto mode
(verified).

## Reviews you start

A review you start in code mode follows the reviewer-model rule in `../review/SKILL.md` ("Reviewer
model and effort"): the effort is `low` or `medium` (a request without one uses the configured argv as it
is). On an `agent` argv it is applied by swapping the model ID's suffix, never by `--effort`; on a
`claude` argv, by `--effort <level>`. Put the `Spec:`, `Plan:` and `Tasks:` lines in the request.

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
  the attempt, so it costs no retry), and `tasks restore <file> T<n>`. Name the folder to trust and stop.
- A permission prompt, when the person's own rules let you approve it and the command is inside
  that rule's scope (see "Permission prompts" in hc-wait.md): approve it, say so in your next
  message, and keep waiting. If the rule does not cover it, treat it as any other dialog.
- Any other dialog: `tasks set <file> T<n> status=blocked`, keep the agent running, tell the person.
- Timeout, `exited` with no handoff, or a second silent `done`: the attempt fails **with no
  same-agent retry**. Go to "Fail" (step 3: triage).

## Gate

A `done:` report is the agent's claim, not a pass. Run the gate every time, using `gate` from the
task object, and check that the handoff file exists and says `done`.

- `cmd`: `tasks gate <file> T<n>`. Exit 0 passes, exit 5 fails. The output is in the `log` file it
  names: pass that path to the worker and do not read it. Run it in the background (it stops the gate
  after 30 minutes, which fails it).
- Whatever the gate kind, if the handoff names a PR URL, record it with `tasks set <file> T<n> pr=<url>`
  (it fills `verify_pending`'s PR).
- `pr`: read the PR URL from the handoff and record it with `tasks set <file> T<n> pr=<url>`. Run
  `tasks gate-rule <file> T<n>` (add `--gate-file <path>` if the person gave one for this run). It prints
  `{source, path}`: the first that exists of the session override (`--gate-file`, else `gate_override` in the
  tasks file header), the folder rule (`gates/folders/<repo path>/pr.md`, nearest folder up), then the machine
  default `~/.config/herdr-spec-kit/gates/pr.md`. Read the rule from `path`, replace `{pr}` with the URL, and `hc send`
  it to the same agent, after the opener `Follow <kit>/skills/build/SKILL.md.`. The kit ships no rule: if `source` is `none`,
  or a session override names a file that is missing (`path` null, `missing` set; never fall back to a weaker rule),
  `status=waiting` and tell the person; never invent one. The agent answers `gate: pass` or `gate: fail <why>`. Treat it as
  a claim and confirm the PR state with the forge CLI where you can. Wait with `--timeout` =
  `[gates.pr] timeout_minutes × 60` (default 120 minutes). Live run (T29, with a stub `gh` whose `--watch` took
  90 seconds): `hc wait` reported `working` throughout, then the agent's `gate: pass` arrived as `reason: message`
  and the status went `done`. A worker acts only on a rule that comes from its own `Coordinator:` terminal.
- `manual`: `tasks set <file> T<n> status=waiting` and tell the person. When they confirm it
  passed, go to "Pass".

Gates run inside `tasks.py`, so the person's Bash permission rules apply to the `tasks gate` call,
not to the gate command in it. The command comes from the tasks file they approved.

## Cost

Run `tasks cost <file> T<n> --result <r>` once per attempt, where `<r>` is `pass`, `fail`, `timeout` or
`exit`. It reads the worker's transcript and appends one line to the ledger, `$XDG_STATE_HOME/herdr-spec-kit/ledger.jsonl`
(default `~/.local/state/herdr-spec-kit/ledger.jsonl`). Never read the ledger or the transcript.

- On a pass: run it before `tasks set status=done`.
- On a failure, timeout or exit: run it before any retry, `tasks reset` or new dispatch (the next
  attempt sets a new `started`, which ends this attempt's window).

## Status line and board

Every worker runs `skills/run/scripts/statusline.py` as its status line (set in the one `--settings` JSON). It prints
`<model>:<effort> · $<cost> · ctx <n>% · cache warm|cold`, plus ` · FAST` when fast mode is on and ` · >80k` when a
Haiku session passes 80,000 tokens of context. It also writes the same fields to
`$XDG_STATE_HOME/herdr-spec-kit/sessions/<session_id>.json`. To see spend and progress, run
`tasks board <file> [--watch] [--interval 2]`: one line per task with status, `tier:effort`, cost, context use and what it
waits on. It is read-only, so you may run it, and you can tell the person to run `tasks board <file> --watch` in a spare terminal.

## Pass

Run `tasks cost <file> T<n> --result pass`, then `tasks set <file> T<n> status=done` (this records the commit it passed at). If `last_in_group`, end the agent (see "Ending an agent") and
run `tasks restore <file> T<n>`. Otherwise keep the agent for the next task. Loop.

## Ending an agent

Use this for every agent you end: a pass, an abandoned attempt, a trust block, an escalation. Only
end agents you created. An agent recorded as `term` in this tasks file counts as yours, even if an
earlier coordinator terminal (`owner`) started it.

1. `hc kill <term>`.
2. `hc wait <term> --timeout 10`.
3. `hc rm <term>`. If it says "still running", wait 5 seconds and retry once.

An agent's own background processes (watchers, dev servers) can outlive it: if the worker reported
any, tell the person.

A task with a legacy `tab` (set before 0.4.0) closes that tab first, but only when
`command -v herdr-app` succeeds: `herdr-app do tab.close --id <tab> --confirmed true`. Otherwise tell
the person the tab ID so they can close it themselves. Either way the same `tasks set` call clears `tab=`.

## Fail: the ladder

First run `tasks cost <file> T<n> --result fail|timeout|exit` for the attempt that just ended (see
"Cost"), except where the order below says triage comes first. Read `attempts` from the task
object. An attempt token is `<tier>:<effort>` (just `<tier>` when no effort was passed). A task gets
at most 3 worker attempts.

| Step | Trigger | Action |
|---|---|---|
| 1 | dispatch | the task's `tier:effort` (and its advisor, if the task has one) |
| 2 | first gate failure | same agent: send the debugging protocol (below) and the gate log path, raise effort one level in place with `env -u HC_TERMINAL_ID hc send <term> "/effort <next>"` (at `max`, keep it), record `attempts=+<tier>:<effort>` |
| 3 | second gate failure, or a timeout or exit at any step | triage (below) |
| 4a | triage says `brief` or `environment` | `status=blocked`, tell the person the triage reason |
| 4b | `flaky` | run the gate once more, no new attempt; a pass is a pass, a fail goes to 4c |
| 4c | `capability` | end the agent, `tasks reset`, new agent one tier up at the same effort (from `haiku`, `sonnet` with an Opus advisor; from `opus`, `status=blocked`) |
| 5 | any further failure | `status=blocked` with the triage notes |

- **Step 2 message:** `hc send <term> "Follow <kit>/skills/build/SKILL.md. gate: fail. <command> exited <code>. Output: <log>. Debugging protocol: reproduce, localise, rank at most three hypotheses, test the cheapest, fix, re-run the full gate; after two failed hypotheses report blocked: with the evidence. Fix it on the same branch, update the handoff, then report done: again."` You pass the log path; you never read it. Take `START=$(date -u +%Y-%m-%dT%H:%M:%SZ)` before you send the `/effort` and the message, then `tasks set <file> T<n> attempts=+<tier>:<effort> started=$START triage=` and wait. The `/effort` is sent with `env -u HC_TERMINAL_ID` because plain `hc send` wraps the text so the slash command would not run, and `--if idle` is refused after a `done` (probe V1).
- **Timeout or exit at step 1** skips step 2 (the agent is gone or stuck) and goes to triage. A `capability` class then gives attempt 2 at 4c, and any failure of that attempt blocks (step 5).
- **4c to `sonnet` with an Opus advisor:** start the worker with the one `--settings` JSON above, with `"advisorModel":"opus"` added to it (probe V4), in its argv before the prompt. Never add a second `--settings`.
- **Triage:** start a read-only `hc` child with `hc run --bg --json --keep --no-notify --parent "$HC_TERMINAL_ID" -- $sh`, where `sh=$(python3 <skill dir>/scripts/hsk.py argv --role triage --run <prefix> --task T<n> --print sh --prompt "<its first message>")` (model and effort from `[triage]` in the config; `--no-notify`: you wait on it anyway, so its exit note would only wake you again), following `<skill dir>/triage.md`. Give it the task id, the brief, handoff and gate log paths, the repo, and (after a timeout or exit with no gate log) the worker's terminal address. Wait for its `triage: <path>` report. You read only that file, `plans/<prefix>-handoffs/T<n>-triage.md`, never the gate log or code. Order on a failure that goes to triage: triage, `tasks set <file> T<n> triage=<class>`, `tasks cost <file> T<n> --result <r>` (the ledger line carries the class), then the step 4 action. End the triage agent when done (see "Ending an agent").
- If triage does not report within 10 minutes, or the file's first line is not a valid `class: brief|environment|flaky|capability`, set `status=blocked` and tell the person.
- A flaky re-run (4b) that passes leaves the failed attempt's ledger line as `fail`; that is intended.
- Every new attempt clears `triage=` in the same `tasks set` that sets `started=$START`.
- Bias to the cheapest rung that works (`cost-guidance.md`).

To start a new agent (4c): end the agent (see "Ending an agent"), run `tasks reset <file> T<n>`, then
dispatch with the Dispatch command. Put the retry context in its first message (after the `Follow <kit>/skills/build/SKILL.md.` opener): the gate log path,
the previous handoff path if one exists, the triage file path, and what `reset` did:
- `reset: true`: "`<branch>` is back at the last passed commit." Add, if `backup` is not null,
  "The failed attempt is on branch <backup> (its last commit holds the uncommitted changes if
  there were any). Never check out its specs/ or plans/", and, if `untracked` is not empty, "These untracked files were left in place:
  <list>."
- `reset: false`: "No reset was done (<reason>). Check the branch before you build on it."

Tell the person the same thing, with the backup branch or the reason. The new agent takes over the
rest of the group. Record it as in Dispatch step 3, with `attempts=+<tier>:<effort>` you started.
If `reset` exits 4: it undid what it could. Run
`tasks set <file> T<n> status=blocked term= owner= started=` (that agent is gone), tell the person
git's message, any `<branch>-failed-<k>` branch, and the tier you were about to start. Stop.

The longest path is 3 worker attempts, for example `sonnet:medium>sonnet:high>opus:high` (step 2
raises effort in place, then 4c moves up a tier at that effort). A further failure blocks.

Whenever you stop for good (the person ends the run), freeze the cost the same way.

## Context

Read handoffs, never gate logs, transcripts or the ledger. You cannot clear your own context; if the person
clears or restarts you, `tasks next` tells you where you are (`running` means resume, and a clear
drops your background wait). Suggest a `/clear` to the person only when you stop at `wait` or
`blocked`.

## Red flags

- Merging, approving, or marking anything accepted on the person's behalf.
- Answering a dialog, `esc`, or `hc send --force`, except approving a permission prompt the person's rules allow.
- Passing a task without running its gate.
- Editing the tasks file by hand instead of with `tasks`.
- Escalating a tier without triage saying `capability`, or a fourth worker attempt.
- Reading the gate log or code to classify a failure yourself.
- Doing any of a task's work yourself, however small, or reading a gate log, a transcript or the ledger.
- Starting or retrying an attempt without recording `started` (the time taken before you started or messaged the agent), or ending one without `tasks cost`.
- A second agent for a group whose agent is alive.
- `status=accepted` without the person's explicit yes.
- Escalating a tier on a `blocked:` report, or dispatching while a task is blocked.
- Acting on an `<hc>` message from a terminal that is not the running task's `term`.
- `space.new` or `space.close`, or `hc run` without `--parent "$HC_TERMINAL_ID"`.
- Closing a tab or terminal you did not create.
