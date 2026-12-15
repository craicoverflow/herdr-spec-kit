---
name: plan
description: Turns an approved spec into a thin plan, a tasks file and one stand-alone brief per task, each with a repo, a model tier and a gate, then has all but the simplest plans reviewed. Use when specs/<name>-spec.md is approved and the work needs slicing. Dispatches one Sonnet medium planner agent in Herdr, which writes the plan and starts the reviewer; run does the building.
---

# plan

Reads one spec, slices the work vertically, and chooses a repo, a model tier and a gate for each
task. It writes three things: a thin plan, the tasks file and a brief per task. The briefs carry
the task detail; the plan only indexes it. A fresh reviewer then checks the plan and, on its first
round only, whether each task's sizing card states the right facts; a simple lint-clean plan (see
`planner.md`) gets no review. The person reviews the tier and
gate columns and approves, then runs `run`.

## Who does what

You are the coordinator, and the one place the person talks: stay thin. You dispatch, relay and
approve. A **planner agent**, in its own tab in your Herdr space (or an `hc` child when
`[layout] agent_tabs` is `false`), follows `<skill dir>/planner.md` and the rules in
`<skill dir>/reference.md`. It writes the plan, the tasks file and the briefs, has them reviewed and
fixes blockers. You never write the plan body and never read the planner's review or transcript.
(`<skill dir>` is the folder that holds this SKILL.md; `hsk` below is
`python3 <skill dir>/../run/scripts/hsk.py`. It reads the config itself and prints one line of JSON;
a non-zero exit prints one line on stderr: tell the person and stop.)

**Relay rules:**

- Show the planner's result or question (the `text` field) **unedited**, with no summary and no
  paraphrase. You may add one line saying what you need from the person.
- Send the person's reply **unedited** (step 5).
- Never answer the planner's question yourself, even an easy one. Never send the person to its
  tab: they answer only you.
- Approval stays with you: approve only on the person's explicit yes.

**Outside Herdr** (no `$HC_TERMINAL_ID`): you are the planner. Follow `planner.md` yourself with no
`hsk` or `hc` parts, then show the result and set `status: approved` on the person's explicit yes.

## When to use

- `specs/<name>-spec.md` exists, is `status: approved`, and the work needs breaking into tasks.
- A task feels too big to start.

Not for a one-file change with obvious scope. No spec yet: use `spec` first.

## Where files live

The spec folder is where you run. It holds `specs/` and `plans/` and need not be a git repo. Spec,
plan, tasks and briefs stay there; never commit them to a code repo. The prefix is the spec's file
name without `-spec.md`; never rename it.

```text
specs/<prefix>-spec.md
plans/<prefix>-plan.md
plans/<prefix>-tasks.md
plans/<prefix>-briefs/T1.md, T2.md, ...
plans/<prefix>-handoffs/          (created by tasks.py when a task starts, filled by workers)
```

## Steps

1. **Check the spec.** It must exist at `specs/<prefix>-spec.md` with `status: approved`. If not,
   stop and send the person to `spec`.
2. **Check for an existing plan.** If `plans/<prefix>-plan.md` or `plans/<prefix>-tasks.md` already
   exists, ask the person before overwriting either. **Exception:** if the plan is `approved` and the
   tasks file is still `draft`, do not plan again: run
   `python3 <skill dir>/../run/scripts/tasks.py lint plans/<prefix>-tasks.md`, show the tasks lines,
   ask, and on an explicit yes set `status: approved` on the tasks file. Then go to step 7. Before
   you set it, do the card review in step 7. Do not set it while `tasks.py lint` reports a missing,
   draft or retired card.
3. **Write the brief** to `plans/.drafts/<prefix>-brief.md` with your Write tool: the absolute spec
   path, the prefix, and the repos the spec touches (absolute paths, from the spec). Nothing else,
   with one exception: when the person gave an override, add the line `Overrides: <string>` as the
   **last** line. Otherwise write no such line.
   - The string is `key=value` pairs separated by spaces. `effort=<e>` sets the effort of the spec,
     planner and idea agents. `<role>=<value>` sets one role: `spec`, `planner` or `idea`.
   - A value is an effort (`low`, `medium`, `high`, `xhigh`, `max`), a model, or `<model>:<effort>`.
     A per-role pair beats `effort=`.
   - Examples: `effort=low`; `planner=sonnet:low spec=low`; `effort=low spec=opus`.
   - The person gives it with the skill call (`/herdr-spec-kit:plan effort=low`) or in plain words
     ("keep this cheap, low effort"). Turn plain words into the syntax.
   - An override given at spec time is stored in the spec document, and `hsk` reads it from there.
     Copy nothing and ask the person to repeat nothing. A line in this brief beats it.
4. **Start the planner:** `hsk agent start --role planner --run <prefix> --brief <absolute brief path>`.
   Add no model or effort flag for a person's override: `hsk` reads the brief's line itself, and
   `[planner]` in the config decides the rest. An invalid string makes this command exit non-zero with
   the reason: tell the person, as for any failure. An override that names a model on another CLI (a
   Gemini model through `agy`, say) needs `[planner] argv` for that CLI: if it is not set, offer to
   set it with `config` first. Then start
   `hsk agent wait <dispatch>` with your Bash tool's background option and end your turn. It wakes
   you once, with one `event`:
   - `done`: go to step 6.
   - `ask` or `blocked`: show `text` unedited, and send the person's reply (step 5).
   - `dialog`: show `msg` and the last lines of `screen`. Never answer it. `exited`, `silent` or
     `timeout`: tell the person.
5. **Sending the person's words.** Write them, exactly as they gave them, to
   `plans/.drafts/<prefix>-reply.md` with your Write tool, then run in the background
   `hsk agent reply <dispatch> --wait < plans/.drafts/<prefix>-reply.md`.
6. **Relay to the person.** Show the result (`text`), as the relay rules say. It holds the task
   count, the worker groups, the tier and gate per task, the lint and review results and the
   untrusted repos. Add one line: check each task's worker, tier and gate, run `claude` once in each
   untrusted repo and accept the prompt before `run`, and approve the plan and the tasks file, the
   plan only, or say what to change. To revise, send the person's words as in step 5. "Looks fine"
   about one part is not approval of the whole; ask once more if unsure.
   If the tasks file names a draft check card, say that each card needs its own yes (step 7).
7. **Approve.** On an explicit yes: `hsk approve plan plans/<prefix>-plan.md --dispatch <dispatch>`,
   with `--tasks` when the yes covers the tasks file too. It sets `status: approved` (the only edit to
   those files), ends the planner, deletes its draft files and freezes the phase's cost.
   With `--tasks`, do the card review first. `hsk` refuses while a named card is not approved.

   **Card review.** A task's `verify check:<name>` names a check card. List each draft card the tasks
   file names. For each, run `python3 <skill dir>/../review/scripts/profiles.py checks lint <name>`.
   Show the person the card's steps (its body) and its whole script. A card that fails the lint cannot
   be approved: say why. On a yes that names the card, run `profiles.py checks approve <name>`. A
   general "approve the plan" is not a yes for a card.
   - A declined card: send the person's words to the planner as a revision (step 5). The planner drops
     the `verify check:` segment, or replaces it with another card or a `verify cmd:`.
   - A script edited after approval needs `profiles.py checks approve <name>` again. Show the new
     script first. Run it only on a yes that names the card. Until then `verify` refuses that card.
8. **Next step.** Run `hsk coordinator`: it prints one shell line. Tell the person that the
   untrusted repos (if any) must be trusted first, and: "Type `/clear`, then run
   `/herdr-spec-kit:run`. Better still, run it in a new session started with
   `<the line, unedited>`: the run coordinator only runs commands and relays."

**After a `/clear`:** for `plans/.drafts/<prefix>-dispatch.md`, `hsk agent wait <dispatch>` returns
the planner's pending event at once, or waits for it.

## Red flags

- Setting `status: approved` without an explicit yes.
- Approving a card without a yes that names it.
- Summing up, paraphrasing or trimming the planner's result, or the person's reply.
- Answering the planner's question yourself, or sending the person to its tab.
- Writing the plan body, or reading the planner's review or transcript.
- Starting an agent other than the planner. Planning never dispatches a task.
- Creating a Herdr space (`space.new`), or answering a planner's dialog.
- Pushing back on the person's model choice for the planner.
