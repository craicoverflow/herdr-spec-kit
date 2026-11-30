---
name: spec-kit-run
description: The coordinator. Use when plans/<name>-tasks.md exists and the person wants it run. Walks the tasks serially in dependency order, starts each task's agent in a Herdr pane in the task's repo on its chosen model tier, waits for it, checks the gate, escalates a tier on failure, and records status in the tasks file. Needs Herdr (HERDR_ENV=1). DRAFT: Herdr behavior marked UNVERIFIED must be confirmed by the spike before relying on it.
---

# spec-kit-run

You are the coordinator. You dispatch, wait, check and record. You do not build, and you do not read
agent transcripts. You are the only writer of the `status`, `attempts` and `pr` segments in the
tasks file, and that file is your only state: if you are cleared or restarted, you resume from it.

Run `herdr --skill` once for Herdr's own control rules, which override anything here. Herdr
commands return JSON: read IDs from responses, never guess them.

## Preconditions

- `test "${HERDR_ENV:-}" = 1`. If not, say you are not in Herdr and stop.
- `plans/<prefix>-tasks.md` and its briefs exist and the plan's `status` is approved. If not, send
  the person to `spec-kit-plan`.
- Local config at `~/.config/herdr-spec-kit/config.toml` (see `config.example.toml`) gives the
  per-tier effort and the timeouts. The `pr` gate's rule is a separate local file,
  `~/.config/herdr-spec-kit/gates/pr.md` (see `docs/extending-gates.md`). Both are machine-local
  and never committed.

## The loop

Repeat until no task is `pending`, `running` or `waiting`:

1. **Re-read the tasks file.** Never work from memory: the person may have edited it.
2. **Pick the next ready task:** `status pending` whose `needs` are all satisfied. `T<n>` or
   `T<n>@pr-ready` is satisfied when that task is `done`. `T<n>@merged` is satisfied when its PR is
   merged (check with the forge CLI). Take the lowest task number if several are ready.
3. **None ready, but some `waiting`?** Mark and notify the person (`herdr notification`), then stop.
   A waiting task is a human merge. Don't sit in a long wait: the person re-runs you after they act.
4. **Dispatch** (below), **wait**, **gate**, then record the result and loop.

## Dispatch one task

1. Set `status running` and `attempts <tier>` in the tasks file.
2. Make a pane in the task's repo, without taking focus:
   `herdr pane split --current --direction right --cwd <repo> --no-focus`. Read `.result.pane.pane_id`.
3. Start the agent in that pane with the tier's model, naming it `t<n>-a<attempt>`:
   `herdr agent start t1-a1 --kind claude --pane <pane-id> -- --model <alias>`.
   UNVERIFIED: that `--model haiku|sonnet|opus` is the right native flag, and how effort is set per
   tier. Confirm in the spike.
4. Prompt it to follow the brief and wait for it to settle:
   `herdr agent prompt t1-a1 "Read <absolute brief path> and do exactly what it says." --wait --timeout <ms>`.
   UNVERIFIED: whether an agent in the repo may read a brief outside it without a permission
   dialog. If it blocks, put the brief text in the prompt instead.
5. For a retry after escalation, the prompt also says what the previous attempt's gate reported
   and points to its handoff, if one was written.

## Waiting

A foreground shell call cannot wait past about 10 minutes, and reviews take longer. Run
`herdr agent wait` and the gate as **background commands** and let their exit wake you. Don't poll.

On wake, inspect the state with `herdr agent get <name>`:

- `idle` or `done`: go to the gate.
- `blocked`: Herdr saw an approval or question dialog. Read it with
  `herdr agent read <name> --source recent-unwrapped --lines 60`. Do not answer it. Set
  `status blocked`, notify the person, and stop.
- `unknown`, `timeout`, `agent_prompt_stalled`: a timeout does not prove the prompt wasn't
  delivered. Read the pane first. Never submit the prompt a second time blind.

## Gate

- `cmd:<command>`: run it in the task's repo (`herdr pane run` in a fresh sibling pane, then
  `pane wait-output`, or plain shell if you have it). Exit 0 passes.
- `pr`: read the PR URL from the handoff and record it as `pr <url>`. Read the rule from
  `~/.config/herdr-spec-kit/gates/pr.md`, replace `{pr}` with the URL, and prompt the same agent
  with it. The kit ships no rule: if the file is missing, set `status waiting`, notify the person
  and move on; never invent one. The agent ends with `gate: pass` or `gate: fail <why>`. Treat
  that as a claim and confirm the PR state with the forge CLI where you can. Bound the wait by
  `gates.pr.timeout_minutes`, not by counting rounds. UNVERIFIED: whether a long-running rule can
  be driven by `agent prompt --wait` and how to know it finished.
- `manual`: set `status waiting` and notify the person.

Trust the gate, not the agent's "done". Check that the handoff file exists and says `done`.

## Pass, fail, escalate

- **Pass:** set `status done`, tick the checkbox, close the pane you created, and carry the
  handoff forward to dependent tasks. Close only panes you created.
- **Fail or loop timeout:** escalate one tier (haiku, then sonnet, then opus) and dispatch again
  as a new agent, with the failure summary in its prompt. Append the new tier to `attempts`.
- **Opus failed:** set `status blocked`, keep the pane open for inspection, notify the person and stop.

## Context hygiene

Read gate results and handoff notes, never full transcripts. `/clear` at task boundaries,
especially after a long wait; on restart, re-read the tasks file and continue.

## Red flags

- Merging, accepting or marking anything done on the person's behalf.
- Answering a `blocked` dialog.
- Re-sending a prompt after a timeout without reading the pane.
- Trusting "done" without running the gate.
- Writing status anywhere except the tasks file, or letting a worker write it.
- Closing a pane you did not create.
