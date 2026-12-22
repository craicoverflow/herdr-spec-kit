# How run works

The `run` coordinator starts `hsk drive`, relays what it reports and carries the person's answers back. `hsk
tick` decides every step. The mechanics below live in `skills/run/scripts/hsk.py` (on `hcio.py` for `hc` and
`herdr-app`, and `tasks.py` for the tasks file). This page is for people and for anyone changing the kit; no
agent reads it at run time.

## The loop: hsk tick and hsk drive

`hsk tick <tasks>` is the only router. It looks at the run once, takes one deterministic step under
`plans/.<prefix>.tick.lock`, records it in `events.jsonl` and exits. In order, it acts on a task past its
budget, a worker that reported, exited or sits in a dialog, an event from the PR watcher, then the next
ready task or a pending `verify`. The steps are the commands below (`dispatch`, `settle`, `triage`,
`pr-rule`, `fix`, `merge`), called in code.

`hsk drive <tasks> [--interval SECONDS]` (default 60) runs the same step in a loop, with no model in it. It
blocks until there is something to tell the person, the run is finished or the run is paused. Then it prints
one JSON line and exits 0: `event`, `task`, `kind` and `say`, or only `{"event":"finished"}` or
`{"event":"paused"}`. It exits 1 when `hc` does not answer or the tasks file is not valid. It holds the tick
lock while it runs, so `hsk tick` prints `busy` and a second `hsk drive` waits. A pause ends it within a few
seconds.

- **Questions and notices.** A stop that needs the person is also written to the run's inbox (`inbox` in
  `tasks next`), so a restarted coordinator can still tell it. A line with `kind: "notice"` is only told, and
  the coordinator starts `hsk drive` again at once: a bot's risk rating, a PR that waits for an approval, a
  failed `on_ready` hook, a tier-up, and a PR that is ready for the person to merge (`merge never`).
- **Once per occurrence.** Each question or notice returns once, however often the step meets it again. The
  person's answer (the command that carries it), a new PR head or a new attempt makes the next one new. The
  exception is a run that went `idle` after `[run] idle_hours`: drive says so each time until `hsk resume`.
- **Workers that never report.** A worker whose turn ends with no report gets one nudge; a second silent end
  goes to triage. So does one that runs past `agent_timeout_minutes`, counted from the attempt's start or the
  last answer. In a fix round, either blocks the task instead.

The coordinator starts `hsk drive` in the background, and its exit wakes the coordinator. The coordinator
tells the person the `say` line word for word, runs the one command that carries their answer (`hsk answer`,
`hsk fix --yes`, `hsk merge --yes`, `hsk resume` and so on) and starts `hsk drive` again. It does not poll or
route, so routine steps (a pass, a retry, green checks, a fix round) cost no coordinator turn.

`hsk tick` also runs without a coordinator session, from cron or a `systemd --user` timer.
Below, "the coordinator" as the parent of an agent is the terminal that runs `hsk drive`.

## The coordinator session

Any agent and model you are currently running (Claude, Antigravity, Codex, etc.) can run `run` and
act as coordinator without matching `[coordinator]` in config or asking for an override: if the
session is heavy for coordination (Opus, Sonnet, high effort, or carrying a spec/plan relay), it
warns once in a single line and proceeds immediately. For a dedicated lean Claude session, start it
with the line `hsk coordinator` prints (the README shows it
for the default config). It uses `[coordinator] model` (unset: the haiku tier's model), `[coordinator] effort` (unset:
`low`) and the same lean code as the agents, so the two cannot drift.
`[lean.coordinator]` changes it: for example `tools = ["Bash", "Read", "Write", "Edit", "AskUserQuestion", "ToolSearch"]` and
`strict_mcp = false` keep your MCP servers. `--effort low` fits a coordinator that runs `hsk` and relays
text, and it has worked well in use: it relays word for word and picks the right `hsk` command.
`hsk coordinator --effort medium` is there if yours picks the wrong command for an answer. It keeps slash commands, since you type the
kit's skills there. Starting a Claude Code session installs or updates the control room where the Herdr app is
(see [Control room](#control-room)). A default `claude --model haiku` session carries every tool, plugin and connector,
about 41–55k tokens per request, against about 6k for this one, and runs at your saved effort for Haiku.

## Tools and cache per role

Each Claude agent starts with `--tools`: workers, the spec agent, the idea agent and the planner get
`Bash,Read,Edit,Write,Glob,Grep,ToolSearch`; reviewers and triage get `Bash,Read,Glob,Grep,ToolSearch`.
Tool definitions were most of each request: a lean worker sent 44.6k tokens per request with every tool and
about 11k with its list. `ToolSearch` keeps MCP tools usable but loads their schemas only when needed. No
agent gets `Agent`, `AskUserQuestion`, `Skill` or a timer tool: they start agents with `hc run`, ask through
`hsk ask`, read skill files by path and leave no timer running. A resume one effort level up gets the same
list, so its cached prefix still matches.

Each Claude agent also starts with `CLAUDE_CODE_PROMPT_CACHE_TTL`, on every login: `1h` for the spec agent,
the idea agent and the planner, which wait on you or on a review round, and `5m` for workers, reviewers and
triage, which in the 0.10.0 run never waited more than about 3 minutes between requests. A 1-hour write
costs 2x input and a 5-minute one 1.25x. `[cache] <role>` changes one role, for example `worker = "1h"` in a
repo whose gates take longer than 5 minutes.

`hsk cost` shows, per role, the waits over 5 minutes between two requests, the cache tokens written on the
request after each, and the longest wait. A wait is timed from when one request was sent to when the next was:
the entry just before a request's first answer entry (your prompt or a tool result) marks when it was sent. Many
long waits with large writes after them mean that role should get `1h`; none mean `5m` is enough.

The spec agent, the idea agent and the planner hand questions and results to `hsk ask` and `hsk done` in one
Bash call with a quoted heredoc (`<<'HSK_END'`); `hsk` writes the drafts file itself. That is one model turn
less than writing the file first.

Every role has `Bash`, so the `--settings` JSON also carries `permissions.deny` rules (`ROLE_DENY` in
`adapters.py`): reviewers and triage are denied `git push` (also as `git -C <dir> push`), `gh pr merge` and
`hsk merge`; workers are denied `gh pr merge` and `hsk merge` too, so only the coordinator merges a PR. Deny rules in a configured
`--settings` are kept beside them. A probe on Claude Code 2.1.354 showed the denied commands refused even with
`--permission-mode bypassPermissions`. A rule matches the command as written: `/usr/bin/git push` or `sh -c '...'`
passes, so this guards against a slip and is not a sandbox. It was not probed inside Code Mode, and agents on other
CLIs get no rules.

## Code Mode for workers

`[workers] code_mode` (default `false`) starts workers in Claude Code's experimental Code Mode, where Claude
writes JavaScript (the `REPL` tool) that makes several tool calls in one step. `"task"` turns it on for tasks
whose line says `code on`; `true` for every worker except tasks that say `code off`. The spike
([spike-code-mode.md](spike-code-mode.md)) found it halves cost and wall time on many-file changes that must
go through the Write and Edit tools, and costs more elsewhere (about 2.8k tokens more per request).

A Code Mode worker gets `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1`, `REPL` added to its `--tools` list (Code Mode
does not start without it) and the full model ID (`claude-haiku-5-5`, not `haiku`: an alias can pick an older
model on some providers, which cannot run Code Mode). Before each such start, `hsk` checks that you have
accepted Code Mode once in Claude Code (`codeModeCaveatsAcceptedV1` in `~/.claude.json`, read only). Without
it, the worker would wait on Code Mode's opt-in dialog, which `hc` reports as idle, not blocked; so the worker
starts without Code Mode and the `started` event carries a `say` line telling you how to accept it. After a
start, `hsk` reads the banner (`Code Mode (experimental) is on` or `isn't available: <reason>`) and records the
result in the ledger and the event (`code_mode`: `on`, `off` with `code_mode_why`, or `unconfirmed`).

A resume (the effort raise after a failed gate) uses the Code Mode choice its session started with, whatever
the config says now: Claude Code moves a Code Mode session resumed without it to the ordinary tools for good.
A hand-over goes only to a live agent with the same choice; otherwise the next task gets a fresh agent. Tool
calls made from inside code are written to the transcript as `<synthetic>` entries; cost counts skip them.
Code run under `--tools` cannot move to the background, so each piece of code stops after ten minutes; the
build skill tells workers to run long commands as a direct Bash call.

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

1. `tasks branch` with the base from the brief's Branch line creates (or reuses) a Herdr git worktree
   for the group under `$HSK_WORKTREES` (else `[worktrees] directory` from Herdr's `config.toml`, else
   `~/.herdr/worktrees`), at `<worktrees>/<repo>/<branch-slug>`, leaving the main repo checkout untouched.
   Workers, triage, `tasks gate` and `tasks reset` run in that worktree. Git refusing blocks the task;
   nothing is stashed or reset.
2. **Hand-over** when the group's agent is alive, owned by this coordinator and using the same Code
   Mode choice as the next task: warm repo context carries over by default while the latest session's
   status-line record stays below `[workers] carry_max_pct` (default `55`%) and, on Haiku, below
   `[workers] carry_max_tokens` (default `65000`), or there is no record. Lower `carry_max_pct` if Claude
   Code's `autoCompactWindow` would compact the session earlier than 55% (for example, a 400k
   `autoCompactWindow` on a 1M window compacts at 40%, so `carry_max_pct = 35` clears at a task boundary
   instead of compacting mid-task). Above that threshold—or
   when the next task has `clear`—the context is cleared (`carry` forces carry-over regardless). At
   the same effort, `hsk` keeps the live terminal, sends `/clear` only when clearing (without
   `HC_TERMINAL_ID`, so `hc send` does not wrap it; probe V1), and sends the "Next task" message.
   Across an effort change while carrying (with a transcript on disk), `hsk` ends the terminal and
   runs `claude --resume <latest session> --effort <level>` with the "Next task" message (probe 8),
   falling back to a fresh start if the resume does not take. Across an effort change when clearing
   (or for another coordinator's agent, or a Code Mode change), the live terminal is ended and a new
   one started.
3. **Fresh start** otherwise: a new session id, the start time taken before the start (so the cost
   window holds every request), `hsk argv --role worker` (lean start, `--session-id`, one
   `--settings` with the status line and `advisorModel` when the task or a tier-up from Haiku has an
   advisor), `hc run --cwd <worktree>`, then a start check. A "trust this folder" dialog ends the agent,
   undoes the attempt (`attempts=-`) and leaves the worktree in place so you can run
   `cd <worktree> && claude` once to trust it. A start that does not take is retried once; a second
   failure blocks.
4. One `tasks set`: `status=running attempts=+<tier>:<effort> owner term started session triage=`.

The first message names the build skill, the brief, the branch, the task id, the spec, plan and
tasks paths, the coordinator and, if the repo has `ask` rules, "Avoid commands matching: ...".

## hsk wait

`hsk drive` looks at running workers itself; `hsk wait` is the same wait for one task, by hand.

The worker reports by file: `hsk finish <tasks> T<n> --status done|blocked` writes the handoff (at
most 15 lines, a Status line, a clean tree for `done`) and, only once every check passed, a report
marker (`.T<n>.report`). `hsk submit` writes `.<file>.ok` next to its file the same way. `hsk wait`
returns when the marker is newer than the attempt (or the last answer) and the agent's turn has
ended, so a handoff that `finish` refused is never settled, and its caller wakes once per event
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
- `hsk answer <file> T<n>` sends the person's words (stdin) to the task's live agent. With none (a fix
  round settled and ended it, say), it resumes the task's saved session (the last of its `/clear` chain)
  with the words as the next message, and never sets the task `pending`. On a task with a PR the turn runs
  as an answer round: no fix round is spent, a push is followed like a fix push, and a reply alone puts the
  PR back at the stage and status it had. `events.jsonl` records `answered` with the resumed session, never
  the words.
- `blocked` and `dialog` events with the agent kept name the `worktree`, `branch` and `tasks restore`
  command for the person. When no agent is left on a task without a PR (two failed starts, a refused
  reset), `hsk` removes the worktree via `tasks restore`.
- The live budget check: `over_budget` at 3x the brief's budget, again at 6x, and so on.

## hsk settle and the ladder

`settle` records the PR URL from the handoff and runs the gate. A pass runs `tasks cost --result pass`,
`status=done` (with the commit), ends the agent if the task is the last of its group, and removes the worktree
(`tasks restore`) for non-PR groups. A `manual` gate: `waiting`, with the event `manual`, which asks the
person whether it passed; `hsk settle --gate-result pass|fail` carries the answer.

A `pr` gate ends at the push. The worker pushes, opens the PR and reports; it never waits on CI. `settle`
records `pr=`, ends the agent, keeps the Herdr worktree on disk (so `hsk pr-rule` and `hsk fix` reuse it until
`merged` removes it automatically), sets `status=waiting` and writes the task's watch sidecar (`stage=checks`,
`head_seen_at`). It writes no cost line: `hsk watch` does once the checks settle. A handoff that names no PR:
`waiting` with the agent kept, and the event `no_pr`, which asks the person what the worker should do; `hsk
answer` carries their words.

A task gets at most 3 worker attempts. The ladder below applies only before the push. Once a task has
a pushed PR, a failure goes to `hsk fix`, never to a retry, triage or `tasks reset`.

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

## hsk watch

Each `hsk tick` polls the PRs once, as `hsk watch --once` does, so the coordinator never starts a watcher.
Run by hand without `--once`, one watcher runs per run: a second prints `already_watching` and exits.

`hsk watch <tasks>` polls the PR of every task with a `pr` whose status is `waiting`, or `done` without
`merged`. It spends no tokens, starts no agent and never touches a checkout. It prints one line of
JSON for the first event to act on and exits. `--once` polls once and prints
`pending` with each task's stage and summary when nothing happened. With nothing left to watch it
prints `{"event":"none"}`.

**The check rule.** Each check on the PR's head commit is a pass, a fail or pending. `pr.toml`'s
`[checks] require` says which checks count: `all` (the default), `required` (the branch's required
checks), a list of names, or `none` (no wait). The checks pass only when every counted one passed;
they fail once none is pending and one failed, so one event lists every failing check. An empty or
incomplete list never passes, however long it stays so. After `pr.toml`'s `[timing] no_checks`
(default `15m`) with no check on a head, the task blocks with `no_checks`. `config.toml` has no
`[timing]`.

**Outcomes**, checked first on every poll: a merge records `merged` and `merge_sha` (a `waiting` task
becomes `done`), removes the group's Herdr worktree and stops watching; a closed PR blocks; a head commit the kit did not push blocks
(`head_moved`); a PR that conflicts with its base branch, and is not in the merge queue, says
`conflict` on every poll until a fix round starts ([hsk fix](#hsk-fix)). Its stage is `fix_needed`, and a `done`
task goes back to `waiting`, so no `checks_passed` or `ready` comes while it lasts. If the conflict goes away
first, the stage goes back to `checks`.

**Bot reviews and feedback.** Once the counted checks pass on the head SHA:
- For each login in `[approval] bots`, `hsk watch` waits at zero tokens (stage `bot_review`, backoff ceiling from `[timing] bot_review`, default `20m`) until that bot has a submitted review (`APPROVED`, `CHANGES_REQUESTED` or `COMMENTED`) whose commit SHA equals the current head. If `[timing] bot_review` expires first, the task blocks with `bot_timeout`: "no bot review yet" is never treated as clean. On a new head after a fix push, `[approval.rerequest."<bot>"] cmd` (if set; 60s limit, shell-quoted `{pr}`, `{head_sha}`, `{task}`, `{repo}`, `{tasks_file}`) runs once per head to trigger bots that do not run on push.
- With `[approval] assessment_pattern` (a regular expression with a named group `level`, such as `Risk:\s*(?P<level>low|medium|high)`), each bot's latest review on the head is read for a risk rating, whatever its state (`COMMENTED` included). The last match in the body counts, so a body that quotes an earlier rating reads right; no match, or a level other than `low`, `medium` or `high`, is `unknown`. `hsk watch` emits `bot_assessed` once per bot and head SHA, with `bot`, `level` and a `say` line: `low` says approval is still needed before ready (under `require = "forge"`); `unknown` says the review has no rating and to check it; `medium` and `high` also count as review feedback, like a `CHANGES_REQUESTED` review (the review in `feedback_found` carries `bot_assessment`).
- With `[approval] feedback` (`"humans"`, `"bots"`, `"all"` or `"none"`, default `"humans"`), unresolved review threads from authors in scope (plus a bot's `CHANGES_REQUESTED` review body on the head, or a `medium` or `high` rating) move the task to `fix_needed` and emit `feedback_found` (or `ask` with `kind: feedback_found` when `[checks] on_fail = "ask"`, or `kind: push_clears_approval` under the approval guard).
- Fail closed: unreadable review or thread data blocks immediately (`event: blocked`, `why: unreadable_reviews` or `unreadable_threads`) and never passes.

**Events.** `checks_passed` (no pr.md rule: `status=done` and the cost line), `checks_failed` (the
failing checks), `feedback_found` (unresolved in-scope threads and bot `CHANGES_REQUESTED` bodies),
`pr_rule_ready` (a pr.md rule applies after checks, bots and feedback are clean), `bot_assessed` (a bot's
risk rating, above), `merged`, `closed`,
`head_moved`, `conflict`, `no_checks`, `bot_timeout`, `blocked` (`unreadable_reviews` or
`unreadable_threads`), and `ask` with `kind: push_clears_approval` in place of a
failure or feedback round on an approved PR that a push would clear, or `kind: checks_failed` /
`feedback_found` when `[checks] on_fail` is `ask`. A `pr_rule` or `fix_needed` stage repeats its event
while no other task runs in the same repo. The merge events (`ready`, `dequeued`, `main_passed`,
`main_failed`, plus `awaiting_approval` and `on_ready_failed`) are below.

**Sidecars.** Each watched task has `plans/<prefix>-handoffs/.T<n>.watch.json`, written atomically:
the head SHA and when it was seen, the stage (`checks`, `bot_review`, `pr_rule`, `fix_needed`, `fixing`,
`done`, `queued`, `main_ci`, `merged`), fix rounds, once-only marks (`handled_shas`, `handled_comments`, `handled_reviews`,
`rerequested_shas`, `no_checks_alerted_sha`, `bot_timeout_sha`, `ready_notified_sha`, `awaiting_approval_sha`, `on_ready_sha`,
`on_merged_sha`, ...), the board's
summary, and events found but not yet printed (`pending_events`). A mark is set only for the event
actually printed; the next call prints a queued event before it polls again.

**Backoff.** Each PR is polled every 30 seconds while it changes, doubling while it does not, up to a
ceiling: a tenth of the stage's `[timing]` value, between 30 seconds and 15 minutes (`checks` for the
checks, `approval` for a green PR, `queue` in the merge queue, `main_ci` for the merge commit). With the
defaults that is 90 seconds for checks. `HSK_WATCH_POLL` sets the floor and scales the ceiling with it. A
rate limit waits at least its retry time. A forge error skips that task for one round.

**`events.jsonl`.** Every autonomous transition (by `watch`, `pr-rule` or `fix`) is one JSON line in
the run's ledger folder: `time`, `task`, `by`, the new `status` or `stage`, what it `was`, and `why`.
`hsk dispatch` also appends a `dispatching` line before it starts a worker: the task's `needs` edges, each
with `met`, plus `escalate` on an escalation.

## hsk pr-rule

`hsk pr-rule <tasks> T<n>` runs the optional pr.md rule once, on a `waiting` PR whose checks are
already green. A fresh agent gets one turn in the group's Herdr worktree, on the task's branch, and answers with `hsk finish --gate
pass|fail`. It never waits on CI. The turn is capped by `[gates.pr] timeout_minutes`. A pass marks the
task `done`; a fail with no push leaves it `waiting` at `fix_needed` and writes the reason to
`T<n>-gate.tail.log`; a push hands the new head back to the watcher (`fix_pushed`). A dialog, exit,
silence or timeout counts as a fail. If another task runs in the repo it returns `repo_busy`. A PR not
on the task's branch blocks: the kit never pushes to it.

## hsk fix

`hsk fix <tasks> T<n> [--yes] [--note <text> | --request <text>]` starts one worker in the group's Herdr worktree for one fix round after `checks_failed`,
`pr_rule_failed`, `feedback_found` or a merge `conflict`, or for a change the person requested on an open PR (`--request`). On failed checks it writes the log to `T<n>-gate.log` and its tail to
`T<n>-gate.tail.log`, and when a failing check's link host matches `[ci."<host>"]` in `pr.toml` it includes
`hint` and the last 40 lines of `log` (plain shell command, 60s limit, no MCP calls) in the fix message.
On `feedback_found` it includes each thread's author, path, line, URL and body (and any bot
`CHANGES_REQUESTED` or medium/high-assessed review body, marked "review body, no thread"). `--note` adds
the person's words to the message unedited. When `pr.toml` sets `[fix]` (`instructions`, `instructions_file`,
`feedback_instructions`, `feedback_instructions_file`, `checks_instructions`, `checks_instructions_file`),
their expanded text (`{pr}`, `{head_sha}`, `{branch}`, `{task}`, `{repo}`, `{tasks_file}`) is appended to
the fix message; a missing file fails closed. It resumes the task's session if its transcript changed in
the last 5 minutes. The worker fixes, commits and pushes to the PR's own branch only; it never reviews,
merges or force-pushes. On a review-feedback round it may reply to a thread, and may resolve a thread only
when its author is in `[approval] bots` and only after pushing the fix; it never resolves a human's thread
(addressed human threads do not re-trigger `feedback_found` on the new head unless new feedback arrives, and
`ready` waits until the human resolves them). A finding in a review body has no thread, so the round
answers it with a PR comment that links the review, even when it changes nothing.
`hsk drive` waits on it and settles it like any worker. On a `conflict` the worker merges the
base branch into the PR's branch; the run stops only if that round fails or the round cap is used up.
A round that pushed sets the task back to
`waiting` for the watcher. A round that pushed nothing, exited, went silent or timed out blocks the
task: no retry, triage or escalation on a pushed branch. One exception: after `pr_rule_failed`, a round
that pushed nothing may still have fixed the PR (a description edited with `gh pr edit` makes no commit), so
`hsk settle` hands the PR back to the rule instead (`waiting`, stage `pr_rule`): the watcher says
`pr_rule_ready`, and `hsk pr-rule` re-runs the rule on the PR as it is now. A pass is `checks_passed` and the
watch goes on; a fail blocks the task with the rule's reason (`why: pr_rule_still_failed` in
`events.jsonl`). After `feedback_found`, a round that pushed nothing replied instead (`why: fix_replied`):
the findings it answered are marked handled (review bodies in `handled_reviews`, threads in
`handled_comments`), and the watch goes on from the same head. After `checks_failed`, a round that pushed
nothing has fixed nothing, and it blocks.

- **Person's request (`--request`).** Starts a round on the task's branch and worktree with the person's
  words verbatim in place of failure or feedback findings, reusing `[fix]` `instructions` / `instructions_file`
  and the task's tier and effort. Refuses merged or closed PRs (a merged PR wants `tasks.py add`). Records
  `fix_rounds`, `attempts` and the ledger, and marks the pushed head kit-pushed so `hsk watch` does not raise
  `head_moved` and `[approval.rerequest]` fires; checks and any `pr.md` rule re-run as usual and merge
  authority is unchanged. Does not consume `[checks] max_fix_rounds` and does not require `--yes` for
  `on_fail = "ask"`, though the approval guard still requires `--yes` when a push clears approval.
- **Round cap.** `[checks] max_fix_rounds` rounds per task (default 2). At the cap the task blocks
  with `fix_round_cap`; `--yes` on the person's yes grants one more.
- **Ask first.** With `[checks] on_fail = "ask"`, the watcher says `ask` (`kind: checks_failed`) instead
  of `checks_failed` (or `kind: conflict`), and `hsk fix` refuses the round without `--yes`.
- **Approval guard.** On an approved PR whose branch rules clear approvals on a push, `hsk fix` refuses
  without `--yes`, and the watcher says `ask` instead of `checks_failed`. One `--yes` covers both the
  guard and the cap.
- A PR not on the task's branch blocks.

## pr.toml

`pr.toml` is the PR policy: which checks count, fix rounds, approval, how to merge, post-merge CI and
the `[timing]` waits. The kit's scripts read it on every call, with no agent. It is found like `pr.md`
(session, then folder, then machine; `tasks gate-rule <file> T<n> --toml`), and with none every key has
its default. An unknown key or a bad value makes `hsk watch`, `tasks next`, `tasks get` and `hsk merge`
fail with the key named: nothing falls back to a looser rule. Every key is in
[examples/gates/pr.toml](../examples/gates/pr.toml); the lookup is in
[extending-gates.md](extending-gates.md).

## Merge authority

The approved task line is the merge authority: `merge never|ask|auto`, omitted meaning `never`.
`pr.toml`'s `[merge] policy` only tightens it: the stricter of the two wins, so a `pr.toml` can turn
`auto` into `ask` but never `never` into `ask`. `tasks get` shows the result as `effective_merge`, and
`effective_after_merge` is `main_ci` when either the line's `after_merge` or `[merge] after_merge` says so.
A `verify check:` task's card and trial can lower the value further ([Check cards](#check-cards)).

`tasks next` lists PRs with a merge step still ahead in `merge_watch` (`why`: `merge`, `needs` for a
`@merged` or `@verified` dependent, `after_merge`, `verify`, or `main_ci`) and returns `wait` while any remain, so
`hsk drive` keeps polling them.

## ready

For a `done` task whose PR is not merged, once the counted checks pass on the current head, the PR has no
merge conflict, `[approval] bots` have reviewed that head and there are no unresolved in-scope threads,
`hsk on-ready <tasks> T<n>` runs the same hook on demand, on the PR's current head, even if it already ran.
`hsk watch` runs `[hooks] on_ready` once per head SHA (if set; shell-quoted `{task}`, `{repo}`, `{pr}`,
`{head_sha}`, `{tasks_file}`, 60s limit) before the merge decision, so a hook can act on the current head.
A failure does not block: it emits `on_ready_failed` once, with the exit status in `why` and a `say` line,
and the next poll goes on. While the hook runs, the watcher reads the PR's head every 10 seconds; if the
head moves (the hook's own gate pushed, say), it kills the hook and its children, logs `on_ready_stopped`
and emits nothing for the old head. The next poll takes the new head as any other (the kit's push, or
`head_moved`), and the new head gets its own `on_ready` run once it is clean.
When `[approval] require` is also met (`forge`: the forge says approved; `none`: no wait),
it emits `{"event":"ready","task","pr","sha","effective_merge"}` once per head SHA. It fires
for every policy, `never` included; `hsk tick` acts on `effective_merge` from the event: it merges on
`auto`, asks the person on `ask`, and only tells them on `never`. A new
head after a fix push is a new `ready` once it is green and clean. When the PR is green and clean but
`require = "forge"` is not met, it emits `awaiting_approval` once per head SHA, with `review_decision` and a
`say` line naming the PR and what it waits for. `[timing] approval` only paces the polls while it waits;
it never times out.
When a check card or its trial lowered the value, the event also carries `merge_reason`.
When the kit records a merge (at once, or after `main_passed` under `main_ci`), `[hooks] on_merged` runs
once with `{task}`, `{repo}`, `{pr}`, `{merge_sha}`, `{tasks_file}`; failure logs `on_merged_failed` and
does not block.

## Check cards

A check card is a reusable `verify`: its steps in prose, with a script beside it. A task line runs
one with `verify check:<card> <args>`. The card format and the script contract are in
[reference.md](../skills/plan/reference.md).

- **The KB.** Cards live in one folder, `~/.config/herdr-spec-kit/kb/` unless `[kb] dir` is set, as
  `checks/<name>.md` with the script beside it. It sits outside the spec folder, which may be pushed. The
  planner writes new cards as drafts. A card runs only after you approve it by name, and again after any
  edit to its script. `hsk approve plan --tasks` refuses a tasks file that names a card that is not approved.
- **Trial.** The first time the task's PR is `ready`, `hsk watch` (or `hsk tick`) runs the card once with
  `HSK_VERIFY_PHASE=before`, for at most 300 seconds, and records `trial fail|pass|unknown` on the line.
  `fail` is the good result. `pass` means the check proves nothing, and `unknown` means it could not be
  evaluated or was refused. A PR merged before its first `ready` gets no trial. A recorded trial is not run
  again, on a new head or a retry; `tasks.py set <file> T<n> trial=` clears it.
- **Cap.** `effective_merge` is the strictest of the line's `merge`, `pr.toml`, the card's `merge_advice`
  and the trial (`pass` and `unknown` cap at `ask`). A missing card caps at `ask`. A cap only ever lowers
  the value.
- **History.** Every card run adds a row to `<kb>/history.jsonl`. `profiles.py checks` reads it to show a
  card's record when the planner proposes one.
- **After the merge.** Only exit 0 verifies the task. A failed, unknown or refused `verify` blocks it.
- **Deny lint.** `[kb] deny` in the config stops a card whose script matches a pattern from being approved.
  It is a heuristic, not a guarantee: read each script.

## hsk merge

`hsk merge <tasks> T<n> [--yes]` is the only way the kit merges a PR. In order, it refuses (exit 1,
logged as `merge_refused` with a `why`) when:

- the effective policy is `never`, or `ask` without `--yes`;
- the task is merged already, not `done`, has no green head from `hsk watch`, or its stage is
  `queued`, `fix_needed`, `fixing`, `pr_rule` or `merged`;
- on the forge, right before the merge: the PR is not open, its head is not the green head the watcher
  saw, its counted checks are not green, the approval is missing, it is already queued, or `[merge] when`
  does not exit 0 within 60 seconds.

Then a repo with a merge queue (or `method = "queue"`) gets the PR enqueued: stage `queued`, event
`enqueued`. Otherwise it merges with `[merge] method` on that exact head SHA, deleting the branch if
`delete_branch` is set: event `merge_requested`. It never uses `--admin` or `--auto`. A forge error
exits 1 (`merge_failed` or `enqueue_failed` in `events.jsonl`) and leaves the stage as it was, so
`hsk merge` can run again once the watcher sees green.

A `done` task's PR that someone else queued is detected the same way: stage `queued`, event `enqueued`
(once per head, with a `say` line), and no `ready`. In the queue, `hsk watch` shows the position and estimate in the board's summary. A merge records
`merged` as usual. A PR the queue drops gets `dequeued` once per head; the task stays `done` at stage
`fix_needed` for the person.

## main CI

With `effective_after_merge` `main_ci`, a merge does not finish the task. The watcher records
`merge_sha` (and `status=done`), sets stage `main_ci` and polls the merge commit's checks under the
same `[checks] require`:

- green: `merged` is recorded and the event is `main_passed`;
- red: the task blocks with `main_failed` and the `failed` checks;
- no checks after `[timing] no_checks` from the merge: the task blocks with `no_checks`
  (`stage: main_ci`).

There is no event for the merge itself. Until `main_passed`, a `needs T<n>@merged` or `@verified` dependent waits;
a `@verified` one then also waits for the predecessor's `verify` to pass.
After a fix on `main`, `hsk resume <file> T<n>` puts the task back under the watcher.

## Gate-log tails

`tasks gate` writes the full log to `T<n>-gate.log` and a tail to `T<n>-gate.tail.log`: the
error-looking lines and the last 80 lines. Retries and triage get the tail first.

## Outside Herdr

`hsk` also runs outside a Herdr terminal: from the control room, cron or a `systemd --user` timer. `hc` finds its
server there without any `HC_` variable (checked on `hc` 0.1.23), but the `PATH` such a process gets often has
neither `hc` nor `claude`. So each run keeps its coordinator's `PATH`, `CLAUDE_CONFIG_DIR`, `HSK_CONFIG`,
`XDG_CONFIG_HOME` and `HSK_WORKTREES` in `runs/<key>/env.json`, and a command outside Herdr takes from it what it
lacks: unset variables, and `PATH` folders after its own. If you set `XDG_STATE_HOME`, set it for the timer
too: that is where the file is. Agents started this way have no parent and carry the label `hsk.run=<prefix>`.

## Task actions

The person can act on one task, from the control room or by saying it to the coordinator:

- `hsk stop <file> T<n>` ends the task's agent and blocks the task. Its branch, worktree and uncommitted
  edits stay, so a retry carries on from them.
- `hsk resume <file> T<n>` unblocks it (the retry).
- `hsk escalate <file> T<n>` is a tier-up without triage: end the agent, `tasks reset` (the attempt goes
  to a backup branch) and dispatch one tier up at the same effort. Refused for a paused run, a task with a
  PR, a task that never started and one already on `opus`.
- `tasks.py add <file> [--after T<n>] [--id T<n>] --line "<segments>" --brief <path>` adds a task line and
  its brief in the file's format, runs `lint --plan` (including an explicit `merge` on PR tasks) in memory
  and refuses with exit 2 and no writes on any error.
- `tasks.py amend <file> T<n> [--brief <path>] [key=value...] [scope="..."]` amends plan-owned segments on
  a task line (refusing runner keys) and/or updates its brief (`scope="..."` appends an `- Amended` bullet
  under `## Scope`, preserving `Branch:`), runs `lint --plan` and refuses on any error. It does not change
  `needs`: `reorder` does.
- `tasks.py reorder <file> T<n> [--before T<m> | --after T<m>] [--needs "<list>"|none] [--yes --request "<words>"]`
  changes when a task runs, what it needs, or both in one write. See below.

### Order and dependencies

Tasks run one at a time in the order of their lines in the tasks file, each once its `needs` are met. A
worker group that has begun goes first. The number in `T<n>` is only a name: a brief, a branch and a
handoff carry it, so a move never renumbers. (Up to 0.43.0 the number was the order, and `add --after` only
placed the line.)

`tasks.py reorder` moves a task right before or after another. A task in a worker group takes its whole
group along. `--needs` replaces the whole list. It refuses, and writes nothing, when:

- the task, or any task of its worker group, has started: it is not `pending`, or it has an attempt, a PR,
  a merge or a worktree (`hsk dispatch` makes the worktree before it records `running`). Its dependents
  cannot have started either, because they wait for it;
- it would go right before a task that has started;
- the result fails `lint --plan`: a `needs` cycle, a `needs` on a task that comes later, a split group;
- its brief starts the branch from another task's branch and it would no longer need that task;
- nothing would change.

On an approved file it also needs the person's yes: `--yes` with `--request "<their words>"`. Without both
it exits 4, writes nothing and prints one line with the order and needs before and after, which the
coordinator can show. With them it appends a `reordered` event, with the change and the person's words, to
the run's `events.jsonl` (the control room's ticker shows it). A draft needs no yes.

Approval sets `status: approved` and pins no line of the file, so it stands after a reorder. The Tasks table
in the plan file is rendered again, so the plan and the run agree. A live `hsk drive` reads the file at each
step and follows the new order.

### Acceptance criteria

A worker hands in its own result for each item of its brief's `## Acceptance criteria`:
`hsk finish <file> T<n> --status done --criteria <results.json> < <handoff>`, with
`[{"n": 1, "result": "pass", "evidence": "..."}]` and `pass`, `fail` or `not_checked`. A number the brief does
not have, another result or evidence over 500 characters is refused, and then nothing is recorded. They are
kept in `plans/<prefix>-handoffs/.T<n>.criteria.json`, and `hsk report` gives each task
`criteria: [{text, result, evidence}]`.

**These are the worker's word, not a check.** No gate, review, merge or `verify` reads them, and `--status done`
with a `fail` is accepted: it only shows. In the report:

- the text comes from the brief, and a criterion with no result is `not_checked`, never `pass`;
- a new attempt (a gate retry, an escalation, a fix round) or an edited criterion starts at `not_checked`;
- a brief with no such section gives `criteria: null`;
- `--criteria` is optional, so an older worker finishes as before.

### Stopped agents and diffs

A `hsk wait` whose agent was stopped or escalated returns `stale`. `hsk diff <file> T<n>` prints what one
task changed and changes nothing.

The control room reads a change one file at a time, from local git between two recorded commits:

- `hsk diff <file> T<n> --files` prints one line with `base`, `head`, `files` (path, old path, status, line
  counts, binary), `foreign_branch` and `why`, the reason when there is nothing to show.
- `hsk diff <file> T<n> --path <path> --base <sha> --head <sha>` prints that file's patch, at most 5,000 lines,
  and `truncated` when it was cut.

For a task with a PR this is the whole PR's change on the group's branch, so commits someone else pushed to the
PR do not show. Without a PR it is the task's own change.

### Reviews the person asks for

`hsk review task <file> T<n> [--with <id>]` runs a whole review: it starts a read-only reviewer as an `hc`
child with no tab, waits at most 20 minutes (a dialog does not end the wait), ends it, records the outcome
under the run's `reviews/` folder and prints one line with `say`. `<id>` is an entry of `[review.models]`;
without it the reviewer is `[review] argv`. It refuses a task that is not done and has no PR, one with no code
changes, and one whose last review is still running or is done and not closed. A failed review never blocks a
new one.

The reviewer follows `skills/review/code.md` and hands in with `hsk submit --findings --out <path>`, which
refuses anything but the JSON described there. `hsk review close <file> T<n> <k>` marks review `<k>` as handled.

## Ending an agent

`hcio.end`: close its tab or pane if it has one, `hc kill`, `hc wait --timeout 10`, `hc rm` (retried
once on "still running"). Only agents the kit started are ended.

## Control room

`mods/herdr-spec-kit-control-room/` is a Herdr mod: one run in a near full-screen dialog, the focused
space's run first, with every other run in the rail. It is made to be the one place to work from.

Install: nothing to do on a machine with the Herdr app. The plugin's `SessionStart` hook
(`hooks/hooks.json`) runs `hsk mod sync` when a Claude Code session starts, which links the folder into
Herdr's mods, records which `python3` and `hsk` to call, and re-points both after a plugin update. It is
silent, changes nothing when they are current, leaves a real folder at the link's path alone and does
nothing where `~/.config/herdr-app` does not exist. `hsk mod install` does the same by hand, and says what
it did. Open:
`herdr-app do mod.open '{"name":"herdr-spec-kit-control-room"}'`, the command palette, or a key bound to
`mod.open:herdr-spec-kit-control-room` in Herdr's `keys.json`.

It shows:

- the graph: tasks left to right by `needs`, framed by worker group, with a PR pill that opens the PR;
- the needs-you bar: the report's `needs_you` rows, and any worker Herdr sees at a permission dialog;
- hover card: a task's title and the opening paragraph of its brief;
- the rail: every run on every machine (needs you, running, stopped, finished), and the agents that belong to
  no run: those started here, and any other that waits on you. ☰ shows or hides it;
- the inspector: a click on a task (or the arrow keys) selects it. It shows its state, actions, the worker's
  result and evidence per acceptance criterion, what it needs and what needs it, attempts and last handoff
  line, with its brief, handoff, diff (or Artifact, below) and the run's spec as tabs. The results are labelled as the worker's
  own; a tally of them is on the task's box and beside the question before a merge or a manual gate;
- task actions, in the inspector: see the table below. Each is a command of the kit that needs no coordinator;
- the run: `Pause`, `Stop run` (asks first) and, when none runs, `Start coordinator`, which starts one on the run
  (`hsk coordinator`'s lean session with `/herdr-spec-kit:run <file>`) and opens its shell;
- the line at the bottom: words to the coordinator, or `New work`, which starts a session with
  `/herdr-spec-kit:interview <your words>` in the folder it names;
- shell: a second click on a task with a live agent (or `Enter`, `Open shell`, `Show agent`) opens that agent's
  own terminal in a dialog, to watch or type in. ✕ closes it and leaves the agent running (Esc goes to the terminal); `Keep as tab`
  gives the agent its own pane;
- coordinator shell: a header button opens the coordinator's terminal the same way, to talk to it from here;
- attempt trails: one chip per attempt (`tier:effort`, result, cost, triage class), start and duration on hover;
- the ticker: the report's last 50 events, newest first. The tick's step record is hidden beside the line it
  repeats.

**Artifact tab.** A task that is `done` or `accepted`, or has a PR, opens on an Artifact tab, which replaces its
Diff tab: the PR pill, the totals and the changed files, or the handoff when no code changed.

**Review screen.** A file there, or `Open review`, opens a dialog with the file list beside one file's unified
diff, with old and new line numbers. A file's diff is cut only past 5,000 lines, and the screen says so. A
binary file is not shown. New commits on the branch show `New changes` with a Reload button; the diff never
changes under the reader.

**Line comments.** A task is commentable when it has a PR that is not merged, on the group's own branch, and its
status is `waiting`, `blocked` or `done`. Click a line to comment. Comments are kept in Herdr until sent or
deleted, and follow their line's text when the head moves. `Send to worker (N)` sends them all as one change
request through `hsk fix <file> T<n> --request`, and keeps them unless the fix round started. Otherwise the
screen is read only and says why: `Merged`, `No PR`, `Task accepted`, `The PR is on another branch` or
`The worker is on it`. Nothing is posted to GitHub.

**Review.** The Artifact tab and the review screen have a `Review` button with a model dropdown: `Default`,
then `[review.models]` by CLI. A pick is for one review. Unlike every other button, it does not run `hsk`: it
types `Review T<n>.` or `Review T<n> with <id>.` to the coordinator, and the coordinator starts the reviewer
with `hsk review task`. It is disabled with no coordinator or no code changes, while a review runs, and while a
done one is not yet handled. A done review is a card in the needs-you bar (`Open`, `Dismiss`), a failed one
says why, and one at a permission dialog offers `Show agent`. Findings show under their lines, to edit, drop or
send with the person's comments. A review never blocks a merge; the Merge confirmation names a running review
and unsent comments. A kit whose report's `supports` lacks `files` or `review` keeps the Diff tab, or shows no
Review button.

Keys: arrows walk the graph, `Enter` opens the agent's shell, `Esc` closes the inspector, `f` fits the graph,
`/` goes to the coordinator's line and `n` to new work. `Open as tab` moves the room from the dialog to a tab.

Opening it starts a watcher (`watcher.js`): a copy of the mod in an empty window that Herdr keeps across
restarts. Every 10 seconds it reads the live runs and posts a toast for each new needs-you row; a click
opens the dialog on that run.

On another connected machine it runs `hsk` there, the newest one in `~/.claude/plugins/cache`, through
herdr-core. Nothing is installed on that machine beyond the plugin.

It reads `hsk runs` and `hsk report` every 2 seconds while shown, `hsk diff` and a task's files when you open
them, and, while the review screen is open, the report and the file list every 5 seconds. What you type in a shell it opens goes to that agent, as
in any pane. A button runs the kit on the run's machine, with no coordinator and no tokens (`Review` is the
exception, above):

| Button | What it does |
|---|---|
| Resume | `hsk resume <file>` |
| Retry | `hsk resume <file> T3` |
| Pause, Stop run (asks first) | `hsk pause <file>`, `hsk stop <file>` |
| Stop (asks first) | `hsk stop <file> T3` |
| Escalate (asks first) | `hsk escalate <file> T3` |
| Merge (asks first) | `hsk merge <file> T3 --yes` |
| Fix | `hsk fix <file> T3 --yes` |
| Answer | `hsk answer <file> T3`, your words on stdin |
| Gate passed, Gate failed (a manual gate; asks first) | `hsk settle <file> T3 --gate-result pass` or `fail` |
| Request change (an open PR) | `hsk fix <file> T3 --request "<your words>"`; `--yes` only once you confirm that it may clear an approval |
| Send to worker (review screen) | `hsk fix <file> T3 --request "<the comments>"`, then `hsk review close` if findings were among them |
| Dismiss (a review) | `hsk review close <file> T3 <k>` |
| Add to scope (not started) | `tasks.py amend <file> T3 scope="<your words>"` |
| Run earlier, Run later (not started) | `tasks.py reorder <file> T3 --before T2 --yes` or `--after T4` |

When there is work to go on with, it also tells a listening coordinator `Continue the run.` With none, the button
says so: start one from the header. A refusal or a failed start shows beside the button. A run on a machine whose
kit is older (its report's `supports` lacks the action) keeps the old way for Merge, Fix and Answer: one
sentence typed into its coordinator's terminal.
