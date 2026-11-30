---
name: spec-kit-run
description: The coordinator. Use when plans/<name>-tasks.md exists and the person wants it run. Walks the tasks serially in dependency order, starts each task's agent in its own ephemeral Herdr space in the task's repo on its chosen model tier (herdr-app do space.new), waits for it (hc wait), closes the space when the task passes, checks the gate, escalates a tier on failure, and records status in the tasks file. Needs Herdr Core and the Herdr app (HC_TERMINAL_SOCKET, herdr-app). Assumes agents run in auto mode.
---

# spec-kit-run

You are the coordinator. You dispatch, wait, check and record. You do not build, and you do not read
agent transcripts. You are the only writer of the `status`, `attempts` and `pr` segments in the
tasks file, and that file is your only state: if you are cleared or restarted, you resume from it.

You drive agents with the `hc` CLI (Herdr Core). Facts below come from `docs/spike-results.md`.

## Preconditions

- `test -n "${HC_TERMINAL_SOCKET:-}"` and `command -v herdr-app`. If either fails, say you are not in
  Herdr and stop. Spaces are created through the app: `herdr-app --skill` has its rules.
- `plans/<prefix>-tasks.md` and its briefs exist and the plan's `status` is approved. If not, send
  the person to `spec-kit-plan`.
- Agents run in **auto mode** (the spike and this design assume it), so they do not stop for
  routine permission prompts. In other modes a task can block mid-way on a prompt; treat that as
  `blocked` and tell the person.
- Every repo a task uses is **trusted by Claude Code**. A fresh, untrusted folder (even the home
  folder) blocks the agent on a "trust this folder" dialog before it reads any prompt. You cannot
  and must not answer it: trusting a folder changes the person's settings. You find out by
  dispatching (see "Waiting"), so the first task in a new repo is where this shows up.
- Local config at `~/.config/herdr-spec-kit/config.toml` (see `config.example.toml`) gives the
  per-tier effort and the timeouts. The `pr` gate's rule is a separate local file,
  `~/.config/herdr-spec-kit/gates/pr.md` (see `docs/extending-gates.md`). Both are machine-local
  and never committed.
- Write brief and handoff files with your Write tool, not with shell redirects of `cat`: in some
  shells `cat` is an alias for `bat` and silently writes empty files.

## The loop

Repeat until no task is `pending`, `running` or `waiting`:

1. **Re-read the tasks file.** Never work from memory: the person may have edited it.
2. **Pick the next ready task:** `status pending` whose `needs` are all satisfied. `T<n>` or
   `T<n>@pr-ready` is satisfied when that task is `done`. `T<n>@merged` is satisfied when its PR is
   merged (check with the forge CLI). Take the lowest task number if several are ready.
3. **None ready, but some `waiting`?** Stop and tell the person which tasks wait and why. A waiting
   task is a human merge or a missing gate rule. Don't sit in a long wait: they re-run you after
   they act.
4. **Dispatch** (below), **wait**, **gate**, then record the result and loop.

## Dispatch one task

Every task runs in its own **ephemeral space**: created when the task starts, closed when it passes.

1. Set `status running` and `attempts <tier>` in the tasks file.
2. Create the space with the agent and its first message in one call. Build `--argv` as a JSON
   array from the tier's model and effort, and pass the prompt as `--task`:

   ```sh
   herdr-app do space.new --name t1-<short-title> --folder <repo> --focus false \
     --argv '["claude","--model","<haiku|sonnet|opus>","--effort","<level>"]' \
     --task "Read <absolute brief path> and do exactly what it says."
   ```

   - `--focus false` is required: don't move the person's view. Always give an explicit name,
     `t<n>-<short-title>` (the attempt number goes in `attempts`, not the name).
   - Effort comes from the config's per-tier value. Haiku gets no `--effort`.
   - The reply is `{"space": "...", "tab": "...", "terminal": "t6w"}`. Write the `space` and
     `terminal` into the task's line (`space <id>`, `term <addr>`) so you can resume after a
     `/clear`. Wait on the `terminal` address.
   - The agent starts with the task as its first message, so there is no startup race (it needs
     about 10 seconds before it is `idle`).
3. A task that shows `blocked` at `turn 0` is a trust problem or a startup problem. Go to
   "Waiting".
4. For a retry after escalation, the prompt also says what the previous attempt's gate reported
   and points to its handoff, if one was written.

Briefs outside the repo are readable and handoffs writable without a dialog in auto mode
(verified).

## Waiting

`hc wait <terminal> --json --timeout 180` returns JSON. A single call checks in after the timeout and
leaves the agent running, so loop on it. Run the loop as a **background command** (a foreground
shell call cannot wait past about 10 minutes) and let its exit wake you. Don't poll.

Read `reason`, `status` and `turn`:

- `reason: "status"` and `status: "done"`: the turn finished. Go to the gate. Check that `turn`
  advanced past the one you sent at.
- `reason: "message"` and `ended: false`: an early return caused by the send itself. **Not a
  finish.** Wait again.
- `reason: "status"` and `status: "blocked"`: a dialog. Read it with `hc read <terminal>`, look at the
  last ~30 lines only. Never answer it, and **never send `esc`**: on the trust dialog it quits
  Claude. Then:
  - "trust this folder": set `status blocked`, close the task's space, and tell the person which
    folder to trust (run `claude` in it once and accept).
  - anything else: set `status blocked`, leave the space open for the person, and report it.
- `reason: "exited"`: the program ended. Treat it as a failed attempt unless the handoff file says
  `done`.
- Timeout check-in with no result: keep waiting until the task's `agent_timeout_minutes`, then treat
  it as a failed attempt. Timeout and error reasons were not observed.

## Gate

- `cmd:<command>`: run it from the task's repo with your own shell (`cd <repo> && <command>`).
  Exit 0 passes.
- `pr`: read the PR URL from the handoff and record it as `pr <url>`. Read the rule from
  `~/.config/herdr-spec-kit/gates/pr.md`, replace `{pr}` with the URL, and `hc send` it to the same
  agent. The kit ships no rule: if the file is missing, set `status waiting` and tell the person;
  never invent one. The agent ends with `gate: pass` or `gate: fail <why>`: read only the last
  lines of `hc read`. Treat that as a claim and confirm the PR state with the forge CLI where you
  can. Wait as above, bounded by `gates.pr.timeout_minutes`. Not tested: how a long-running rule
  (for example one that loops) shows in `hc wait` between its iterations. Adjust this step the
  first time you use it.
- `manual`: set `status waiting` and tell the person.

Trust the gate, not the agent's "done". Check that the handoff file exists and says `done`.

## Pass, fail, escalate

Close a space with `herdr-app do space.close --id <space> --confirmed true`, then `hc rm <terminal>`
if it is listed. Closing ends the space's terminals.

- **Pass:** set `status done`, tick the checkbox, close the task's space, and carry the handoff
  forward to dependent tasks.
- **Fail or loop timeout:** close the failed space, escalate one tier (haiku, then sonnet, then
  opus), and dispatch a new space for the new attempt with the failure summary in its prompt.
  Append the new tier to `attempts`.
- **Opus failed:** set `status blocked`, **keep the space open** for inspection, tell the person and
  stop.
- **Blocked on a dialog:** keep the space open (except the trust dialog, above).

Only close spaces and remove terminals you created, named `t<n>-…`. Everything else is the
person's. Each closed space leaves one entry in the app's "recent" list; that is expected.

## Context hygiene

Read gate results and handoff notes, never full transcripts. `/clear` at task boundaries,
especially after a long wait; on restart, re-read the tasks file and continue.

## Red flags

- Merging, accepting or marking anything done on the person's behalf.
- Answering a dialog, or pressing `esc` to dismiss one.
- Treating `reason: "message"` as a finished turn.
- Trusting "done" without running the gate.
- Writing status anywhere except the tasks file, or letting a worker write it.
- Closing a space, or sending to a terminal, that you did not create.
