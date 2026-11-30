---
name: spec-kit-run
description: The coordinator. Use when plans/<name>-tasks.md exists and the person wants it run. Walks the tasks serially in dependency order, starts each task's agent in a Herdr Core terminal in the task's repo on its chosen model tier (hc run), waits for it (hc wait), checks the gate, escalates a tier on failure, and records status in the tasks file. Needs Herdr Core (HC_TERMINAL_SOCKET). Assumes agents run in auto mode.
---

# spec-kit-run

You are the coordinator. You dispatch, wait, check and record. You do not build, and you do not read
agent transcripts. You are the only writer of the `status`, `attempts` and `pr` segments in the
tasks file, and that file is your only state: if you are cleared or restarted, you resume from it.

You drive agents with the `hc` CLI (Herdr Core). Facts below come from `docs/spike-results.md`.

## Preconditions

- `test -n "${HC_TERMINAL_SOCKET:-}"`. If empty, say you are not in Herdr Core and stop.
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

1. Set `status running` and `attempts <tier>` in the tasks file.
2. Start the agent with the tier's model and effort, and the first prompt in the same command:

   ```sh
   hc run --bg --no-notify --no-parent --name t1-a1 --cwd <repo> --json \
     claude --model <haiku|sonnet|opus> [--effort <level>] \
     "Read <absolute brief path> and do exactly what it says."
   ```

   - Name it `t<n>-a<attempt>` (a-z, 0-9, `-`, `_`, unique among live terminals).
   - `--no-notify` and `--no-parent` keep it from typing notes into your terminal and let it
     outlive you if you are cleared. You wait on it by name instead.
   - Effort comes from the config's per-tier value. Haiku gets no `--effort`.
   - The output has the terminal address. Passing the first prompt this way was verified; it
     avoids racing the agent's startup (it needs about 10 seconds before it is `idle`).
3. A task that starts with an empty reply or shows `blocked` at `turn 0` is a trust problem or a
   startup problem. Go to "Waiting".
4. For a retry after escalation, the prompt also says what the previous attempt's gate reported
   and points to its handoff, if one was written.

Briefs outside the repo are readable and handoffs writable without a dialog in auto mode
(verified).

## Waiting

`hc wait <name> --json --timeout 180` returns JSON. A single call checks in after the timeout and
leaves the agent running, so loop on it. Run the loop as a **background command** (a foreground
shell call cannot wait past about 10 minutes) and let its exit wake you. Don't poll.

Read `reason`, `status` and `turn`:

- `reason: "status"` and `status: "done"`: the turn finished. Go to the gate. Check that `turn`
  advanced past the one you sent at.
- `reason: "message"` and `ended: false`: an early return caused by the send itself. **Not a
  finish.** Wait again.
- `reason: "status"` and `status: "blocked"`: a dialog. Read it with `hc read <name>`, look at the
  last ~30 lines only. Never answer it, and **never send `esc`**: on the trust dialog it quits
  Claude. Then:
  - "trust this folder": set `status blocked`, `hc kill` and `hc rm` the terminal, and tell the
    person which folder to trust (run `claude` in it once and accept).
  - anything else: set `status blocked`, leave the terminal open for the person, and report it.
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

- **Pass:** set `status done`, tick the checkbox, `hc kill` then `hc rm` the terminal you created,
  and carry the handoff forward to dependent tasks.
- **Fail or loop timeout:** escalate one tier (haiku, then sonnet, then opus). Start a new terminal
  for the new attempt, with the failure summary in its prompt. Append the new tier to `attempts`.
  Remove the failed terminal.
- **Opus failed:** set `status blocked`, keep the terminal open for inspection, tell the person and
  stop.

Only kill or remove terminals you created, named `t<n>-a<k>`. Everything else in `hc ls` is the
person's.

## Context hygiene

Read gate results and handoff notes, never full transcripts. `/clear` at task boundaries,
especially after a long wait; on restart, re-read the tasks file and continue.

## Red flags

- Merging, accepting or marking anything done on the person's behalf.
- Answering a dialog, or pressing `esc` to dismiss one.
- Treating `reason: "message"` as a finished turn.
- Trusting "done" without running the gate.
- Writing status anywhere except the tasks file, or letting a worker write it.
- Killing or sending to a terminal you did not create.
