---
name: plan
description: Turns an approved spec into a thin plan, a tasks file and one stand-alone brief per task, each with a repo, a model tier and a gate, then has all but the simplest plans reviewed. Use when specs/<name>-spec.md is approved and the work needs slicing. Dispatches one planner agent in Herdr (default Sonnet at high), which writes the plan and starts the reviewer; run does the building.
---

# plan

Reads one spec, slices the work vertically, and chooses a repo, a model tier and a gate for each
task. It writes three things: a thin plan, the tasks file and a brief per task. The briefs carry
the task detail; the plan only indexes it. A fresh reviewer then checks the plan and, on its first
round only, whether each task's sizing card states the right facts; a simple lint-clean plan (see
`planner.md`) gets no review. The person reviews the tier and
gate columns and approves, then runs `run`.

## Who does what

You are the coordinator for this skill. **Read `../run/protocol.md` in full first** (paths are relative to this
file): the relay rules, how to start the agent, wait for it and send it the person's words. Its values here:
`<role>` is `planner`, `<run>` is the spec's prefix, `<drafts>` is `plans/.drafts`, and "the agent" is the
**planner**. `<skill dir>` is the folder that holds this SKILL.md.

The planner, in its own tab in your Herdr space (or an `hc` child when `[layout] agent_tabs` is `false`), follows
`planner.md` and the rules in `reference.md`. It writes the plan, the tasks file and the briefs, has them
reviewed and fixes blockers. You never write the plan body and never read the planner's review or transcript.

**Outside Herdr** (no `$HC_TERMINAL_ID`): you are the planner. Follow `planner.md` yourself with no
`hsk` or `hc` parts, then show the result and set `status: approved` on the person's explicit yes.
Run directly in whatever agent and model you are using, with no override or model switch needed.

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
plans/<prefix>-handoffs/          (created at a task's start, filled by workers)
```

## Steps

1. **Check the spec.** It must exist at `specs/<prefix>-spec.md` with `status: approved`. If not,
   stop and send the person to `spec`. **Exception:** a small `draft` spec that the person chose to approve
   together with its plan. When you did not see them choose it, ask.
2. **Check for an existing plan.** If `plans/<prefix>-plan.md` or `plans/<prefix>-tasks.md` already
   exists, ask the person before overwriting either. **Exception:** if the plan is `approved` and the
   tasks file is still `draft`, do not plan again: run
   `python3 <skill dir>/../run/scripts/tasks.py lint plans/<prefix>-tasks.md`, show the tasks lines,
   ask, and on an explicit yes set `status: approved` on the tasks file. Then go to step 7. Before
   you set it, do the card review in step 7. Do not set it while `tasks.py lint` reports a missing,
   draft or retired card.
3. **Write the brief** to `plans/.drafts/<prefix>-brief.md` with your Write tool: the absolute spec
   path, the prefix, and the repos the spec touches (absolute paths, from the spec). Nothing else,
   except the `Overrides:` line when the person gave an override. One given at spec time is stored in the spec
   document, and `hsk` reads it from there: copy nothing and ask the person to repeat nothing. A line in this
   brief beats it.
4. **Start the planner** as the protocol says. Judge the size from the approved spec. An override that names a
   model on another CLI (a Gemini model through `agy`, say) needs `[planner] argv` for that CLI: if it is not
   set, offer to set it with `config` first. Then wait for its events: `done` goes to step 6.
5. **Sending the person's words**: as the protocol says, for every answer and every revision.
6. **Relay to the person.** Show the result (`text`), as the relay rules say. It holds the task
   count, the worker groups, the tier and gate kind per task (who decides it: an exit code, CI checks, an
   agent judging `pr.md`, or the person), the lint and review results and the
   untrusted repos, and ends with each task's effective merge policy and the projected spend (`hsk` adds
   them; for a tasks file with no such result, run `tasks.py approval plans/<prefix>-tasks.md`).
   Add one line: check each task's worker, tier and gate kind, run `claude` once in each
   untrusted repo and accept the prompt before `run`, and approve the plan and the tasks file, the
   plan only, or say what to change. To revise, send the person's words as in step 5. "Looks fine"
   about one part is not approval of the whole; ask once more if unsure.
   If the tasks file names a draft check card, say that each card needs its own yes (step 7).
7. **Approve.** On an explicit yes: `hsk approve plan plans/<prefix>-plan.md --dispatch <dispatch>`,
   with `--tasks` when the yes covers the tasks file too, and `--with-spec` when it also covers a small draft
   spec: say so when you ask, and name the spec's path. `hsk` refuses that for a plan with more than one task;
   then get a yes for the spec first (`hsk approve spec <spec path>`). It sets `status: approved` (the only edit to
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
   After approval, the order of the tasks and their `needs` change only through `run`, on the person's yes
   (`tasks.py reorder`), and only for tasks that have not started. The approval stands: it does not have to
   be given again.
8. **Next step.** Tell the person that the untrusted repos (if any) must be trusted first, and that
   they can run `run` right here (after `/clear` if available), or optionally in a lean Claude
   session started with the line `hsk coordinator` prints (run `hsk coordinator` and include its line
   unedited): the run coordinator only runs commands and relays.

## Red flags

The protocol's, and:

- Approving a card without a yes that names it.
- Starting an agent other than the planner. Planning never dispatches a task.
