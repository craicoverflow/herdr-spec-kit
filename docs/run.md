# How run works

The `run` coordinator only reads `event` fields and relays. The mechanics below live in
`skills/run/scripts/hsk.py` (on `hcio.py` for `hc` and `herdr-app`, and `tasks.py` for the tasks
file). This page is for people and for anyone changing the kit; no agent reads it at run time.

## Workers and groups

Tasks with the same `worker` run on one agent, in order, on one branch with one PR. A task without
`worker` is a group of one. The group's model is the highest tier in it (`worker_tier`); each task
runs at its own effort.

Every worker is an `hc` child of the coordinator (`--parent`, `--keep`, `--outlive-parent`), so it
shows in the coordinator's trail and survives a restarted coordinator. It has no tab. Every agent
`hsk` waits on or ends (workers, triage, reviewers, phase agents) starts with `--no-notify`: `hsk`
already reports its end, and exit notes would arrive in the coordinator as extra turns (probe 2).
Terminal names are made valid for `hc` (lower case, 1 to 32 of `a-z 0-9 - _ .`).

No `/effort` is ever sent to an agent: it saves the level as the person's default for that model in
`~/.claude/settings.json` (probe V1). An effort change starts a process with `--effort`.

## hsk dispatch

1. `tasks branch` with the base from the brief's Branch line. Git refusing (usually uncommitted
   changes) blocks the task. Nothing is stashed or reset.
2. **Hand-over** when the group's agent is alive, owned by this coordinator and at the same effort
   as the next task: `/clear` (unless the task has `carry`), then the "Next task" message. `/clear`
   goes without `HC_TERMINAL_ID`, so `hc send` does not wrap it (probe V1). The session id is the
   group's. The wait counts turns from the one read before the send. A message that does not start
   a turn falls back to a fresh start; a dialog is reported as at a fresh start. An agent at another
   effort, or owned by another coordinator terminal, is ended and a new one started.
3. **Fresh start** otherwise: a new session id, the start time taken before the start (so the cost
   window holds every request), `hsk argv --role worker` (lean start, `--session-id`, one
   `--settings` with the status line and `advisorModel` when the task or a tier-up from Haiku has an
   advisor), `hc run`, then a start check. A "trust this folder" dialog ends the agent, undoes the
   attempt (`attempts=-`) and restores the branch. A start that does not take is retried once; a
   second failure blocks.
4. One `tasks set`: `status=running attempts=+<tier>:<effort> owner term started session triage=`.

The first message names the build skill, the brief, the branch, the task id, the spec, plan and
tasks paths, the coordinator and, if the repo has `ask` rules, "Avoid commands matching: ...".

## hsk wait

The worker reports by file: `hsk finish <tasks> T<n> --status done|blocked` writes the handoff (at
most 15 lines, a Status line, a clean tree for `done`) and, only once every check passed, a report
marker (`.T<n>.report`). `hsk submit` writes `.<file>.ok` next to its file the same way. `hsk wait`
returns when the marker is newer than the attempt (or the last answer) and the agent's turn has
ended, so a handoff that `finish` refused is never settled, and the coordinator wakes once per event
(probe 3: `hc wait` returns at the turn end with the file written). Startup idle, `working` and early
returns are looped over inside `hsk`, not in the coordinator's context.

- A turn end with no report: one nudge, then `failed` (`silent`). Not while the agent is busy: an
  agent that ends its turn while a background command of its own runs (`hsk review round`, or a
  worker's code review between `hsk busy on` and `hsk busy off`) has a marker in
  `$XDG_STATE_HOME/herdr-spec-kit/busy/`, and the wait keeps waiting; the cap still applies. The
  marker is named by the session id the agent was started with (`$HSK_BUSY` in the agent, the task's
  or dispatch file's `session` for the coordinator), so it does not depend on terminal ids in tab
  mode. It holds the pid of the process that is waiting (the review round's `hsk`, or the agent's
  `claude` for `hsk busy on`); once that process is gone the marker is ignored and removed.
- Agents get the coordinator's `PATH`, `XDG_STATE_HOME` and `CLAUDE_CONFIG_DIR`, so their markers,
  registrations and transcripts land where the coordinator reads them.
- A dialog: `dialog` with the screen's last lines. A question dialog blocks the task.
- The cap (`agent_timeout_minutes`, or `[gates.pr] timeout_minutes` for a gate rule): `failed`. It
  counts from the attempt's start, or from the last `hsk answer`.
- `blocked` and `dialog` events with the agent kept say which branch the repo is on and give the
  `tasks restore` command for the person. When no agent is left (two failed starts, a refused
  reset), `hsk` restores the branch itself.
- The live budget check: `over_budget` at 3x the brief's budget, again at 6x, and so on.

## hsk settle and the ladder

`settle` records the PR URL from the handoff and runs the gate. A pass runs `tasks cost --result
pass`, `status=done` (with the commit), and ends the agent and restores the branch if the task is the
last of its group. A `pr` gate sends the rule (`tasks gate-rule`) to the same agent; it answers with
`hsk finish --gate pass|fail`. No rule, or no PR: `waiting`. A `manual` gate: `waiting`.

A task gets at most 3 worker attempts.

| Step | Trigger | Action |
|---|---|---|
| 1 | dispatch | the task's `tier:effort` and advisor |
| 2 | first gate failure | end the agent and resume its session (the last in its `/clear` chain) with `claude --resume <id> --effort <one level up>` (probe 8): same context, the gate-log tail and the debugging protocol. If the resume does not start: once, a fresh agent at the old effort with the same message, then the usual start rules. With no transcript to resume: the same agent at the same effort ("effort raise skipped") |
| 3 | second gate failure, or a timeout, exit or silent end at any step | triage |
| 4a | `brief` or `environment` | blocked with the triage reason |
| 4b | `flaky` | the gate once more; a pass is a pass, a fail goes to 4c |
| 4c | `capability` | end the agent, `tasks reset`, a new agent one tier up at the same effort (from haiku: sonnet with an Opus advisor; from opus: blocked) |
| 5 | any further failure | blocked |

Triage is a read-only `hc` child (`--no-notify`, `--disable-slash-commands`) that reads the brief,
handoff and gate-log tail and writes `T<n>-triage.md` with `hsk submit`. Its first line is the class.
No valid class in 10 minutes blocks the task. Each attempt gets one `tasks cost` line, before the
next attempt starts; the triage class is on it.

`tasks reset` puts the branch back at the last passed commit and keeps the failed attempt on a
backup branch. If it refuses, the task blocks and the coordinator says what git said.

## Gate-log tails

`tasks gate` writes the full log to `T<n>-gate.log` and a tail to `T<n>-gate.tail.log`: the
error-looking lines and the last 80 lines. Retries and triage get the tail first.

## Ending an agent

`hcio.end`: close its tab or pane if it has one, `hc kill`, `hc wait --timeout 10`, `hc rm` (retried
once on "still running"). Only agents the kit started are ended.
