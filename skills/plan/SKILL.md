---
name: plan
description: Turns an approved spec into a thin plan, a tasks file and one stand-alone brief per task, each with a repo, a model tier and a gate, then has the plan reviewed. Use when specs/<name>-spec.md is approved and the work needs slicing. Dispatches one Sonnet medium planner agent in Herdr, which writes the plan and starts the reviewer; run does the building.
---

# plan

Reads one spec, slices the work vertically, and chooses a repo, a model tier and a gate for each
task. It writes three things: a thin plan, the tasks file and a brief per task. The briefs carry
the task detail; the plan only indexes it. A fresh reviewer then checks the plan and, on its first
round only, whether each task's tier is right sized. The person reviews the tier and gate columns
and approves, then runs `run`.

## Who does what

You are the coordinator: stay thin. You talk to the person, dispatch and relay. A **planner agent**,
in its own tab in your Herdr space, follows `<skill dir>/planner.md`. It writes the plan, the tasks
file and the briefs, starts the reviewer, fixes blockers, and messages you when it is done. You
never write the plan body and never read the planner's review or transcript. (`<skill dir>` is the
folder that holds this SKILL.md.)

Agents talk with `hc send <address> "<text>"`. Every address is a terminal ID such as `t7`, and your
own is `$HC_TERMINAL_ID`. Read `<skill dir>/../run/hc-wait.md` once before you dispatch: it holds the
wait, dialog and close rules.

## When to use

- `specs/<name>-spec.md` exists, is `status: approved`, and the work needs breaking into tasks.
- A task feels too big to start.

Not for a one-file change with obvious scope. No spec yet: use `spec` first.

## Where files live

- The spec folder is where you run. It holds `specs/` and `plans/`. It need not be a git repo.
- Spec, plan, tasks and briefs stay in the spec folder. Never commit them to a code repo.
- Each task names the repo its worker builds in, as a `repo` path: absolute, or relative to the
  spec folder (`../app`).
- Work is serial and dependency-ordered. Cross-repo work is a chain of tasks with different `repo`
  values, not parallel tracks.

```text
specs/<prefix>-spec.md
plans/<prefix>-plan.md
plans/<prefix>-tasks.md
plans/<prefix>-briefs/T1.md, T2.md, ...
plans/<prefix>-handoffs/          (created by tasks.py when a task starts, filled by workers)
```

The prefix is the spec's file name without `-spec.md`. Take it from the spec; never rename it.
Plan and tasks files carry Obsidian frontmatter (`type`, `title`, `status`, `created`) and link to
their neighbours with `[[wikilinks]]`.

## Tier

Choose a tier and an effort for every task and write a one-line reason for the tier in the plan.
Be cost-aware: effort is the main cost lever, so prefer lower. Rates, the cache rule and the failure
ladder are in `<skill dir>/../run/cost-guidance.md` (pricing there is cached: re-verify before
quoting numbers). Never pick an older model for cost.

| Tier | Alias | Use for |
|---|---|---|
| Trivial | `haiku` | mechanical or high-volume work: docs, renames, config, copy, edits with an obvious check |
| Standard (default) | `sonnet` | everyday work: most tasks |
| Complex | `opus` | only hard or high-stakes work whose approach is still open: unclear requirements, a design the spec does not settle, tricky refactors, concurrency |

Fable is never planned: the runner uses it only after a lower tier has clearly hit its limit.

**Effort.** The model names are Haiku 5.5, Sonnet 5.5 and Opus 5.5. Config holds
models only, so effort lives entirely on the task: write `effort <level>` on the tasks line of
every non-haiku task (the runner passes no `--effort` for a task without one, and lint warns).
Haiku never takes an effort.

- `opus` tasks default to `low`. Use `medium` only when you are very sure it is warranted, with a
  one-line justification in the brief.
- Reserve `high`, `xhigh` and `max` for tasks that earned them (hard debugging, multi-file
  refactors, long agentic runs), each with a one-line justification in the brief.
- On `sonnet`, `low` suits simple edits and lookups; `medium` is the usual choice.

- A task that implements a design the spec already settles is `sonnet`, however large it is or
  whether it is a migration. `opus` is for work where the approach is still open; name what is
  open in the tier reason.
- When the call is close, stay on the lower tier and the lower effort. A failed gate retries the
  same agent once, then raises effort one level on the same model (one cache, no model switch), then
  escalates a tier, so a too-low guess costs a retry, not the plan.
- Never `haiku` for a task that touches more than one module.
- Ask the user first before giving Opus to more than half of the tasks.
- A one-task spec takes the tier and gate of its hardest acceptance criterion.

## Workers

**Work that ships as one PR gets one agent.** Slices stay separate tasks (own brief, gate and
commit), and tasks that share a PR share a `worker W<n>`. This is the default: group consecutive
tasks in one repo unless there is a reason to split.

- A group: one repo, consecutive task numbers, one branch (`<prefix>/T<first>`), one PR.
- Only the last task may have a `pr` or `manual` gate. Give the others a `cmd` gate.
- Each task after the first needs the one before it (`needs T<n-1>`).
- Only the first task may need `@merged`. Others need only tasks in the group or before it.
- The group runs on its highest tier. Still give each task its own tier.
- Start a new group, or leave tasks ungrouped, for a separate PR, another repo, or a group too
  large for one agent's context (more than about six S or M tasks). Say why in the plan.
- The person may ungroup or regroup at approval.

## Gate

Every task has a gate: how the runner decides it is done. Never leave it empty.

- `cmd:<command>`: an executable check run in the task's repo (tests, typecheck). Exit 0 passes.
- `pr`: the task opens a PR, then a rule supplied on the user's machine (not part of this kit, see
  `docs/extending-gates.md`) drives it to ready. Use for most code tasks in repos that gate on PRs.
- `manual`: the person confirms. Use only when nothing can be checked, and say why.

A `cmd` gate must exercise the behaviour: a test run, a typecheck, a build, a script that calls the
thing. A `grep` for a string proves only that the string exists; use it only for a docs-only or
config-only task, and say so in the reason.

Prefer the narrowest command that still fails when the task is not done (one test file, not the
whole suite), unless the task is the final verification task.

A gate checks an exit code the repo controls (its tests, build or typecheck). Do not gate on a
tool's warnings or on checks the repo cannot change.

## Needs

`needs T1, T3@pr-ready, T4@merged`. A bare ID means `@pr-ready`: the task has passed its gate, so
its PR is open and green. `@merged` waits for a human merge, so use it only when a task truly needs
the other's code on the default branch.

For a `@pr-ready` edge across repos, the brief must say how the dependent task gets the code:
stack its branch on the other task's branch, or check that branch out. Never leave it implicit.

## Process

The planner agent does the planning, following `planner.md`. The coordinator does these steps.

1. **Check the spec.** It must exist at `specs/<prefix>-spec.md` with `status: approved`. If not,
   stop and send the person to `spec`. The prefix is the spec's file name without `-spec.md`.
2. **Check for an existing plan.** If `plans/<prefix>-plan.md` or `plans/<prefix>-tasks.md` already
   exists, ask the person before overwriting either. **Exception:** if the plan is `approved` and the
   tasks file is still `draft`, do not plan again. Run `tasks.py lint`, show the tasks lines, ask,
   and on an explicit yes set `status: approved` on the tasks file. Then go to step 8.
3. **Write the drafting brief** to `plans/.drafts/<prefix>-brief.md` with your Write tool: the
   absolute spec path, the prefix, the repos the spec touches (absolute paths, from the spec), the
   planner model (`[planner] model` from the config, default `sonnet`), the config's tier table if one exists, and
   `Coordinator: <your $HC_TERMINAL_ID>` (omit it outside Herdr). Nothing else.
4. **Dispatch the planner** in a new tab of your own space, with one call. Never create a space.
   Your space ID is the `herdr.space` label of `hc get $HC_TERMINAL_ID --json`:

   ```sh
   herdr-app do tab.new --space <your space id> --name plan-<short-name> --folder <spec folder> \
     --focus false --argv '["claude","--model","<planner model>"]' \
     --task "Read <absolute path>/skills/plan/planner.md and follow it. Brief: <absolute brief path>. Coordinator: $HC_TERMINAL_ID."
   ```

   The reply is `{"space": "...", "tab": "...", "terminal": "t7"}`. Right after it, write
   `plans/.drafts/<prefix>-dispatch.md` with three lines: `term: <terminal>`, `tab: <tab>`,
   `started: <time>`, the time from `date -u +%Y-%m-%dT%H:%M:%SZ`. It is how you recover after a
   `/clear`.
5. **Wait** for the planner's message as in hc-wait.md, with a `--timeout` of 1800 seconds. The
   planner sends `done: <result path>` or `blocked: <why>`; it counts only if its `from` is the
   dispatch file's `term`. The expected result file is `plans/.drafts/<prefix>-result.md`.
   - `done: <path>`: read **only** the result file. Go to step 6.
   - `blocked: <why>`: tell the person why. Send their answer with `hc send <terminal> "<answer>"`,
     then start one new wait.
   - Timeout: tell the person, keep the tab open, and start a new wait.
   - A dialog, or an exit with no result file: tell the person.

   **After a `/clear`:** a `done:` with no context names a result path. Read the dispatch file,
   check the sender's `from` is its `term`, then read the result and go on from step 6.
6. **Relay to the person.** Show the task count, the worker groups (agents and PRs), the tier and
   gate per task, the reviewer's
   result (blockers fixed and left, sizing suggestions), the lint result, and the repos that are
   not trusted. Name the untrusted repos and ask the person to run `claude` in each once and accept
   the prompt, before `run`. Ask them to review the grouping, tier and gate
   columns. Ask whether to approve the plan and the tasks file, or the plan only. To revise,
   `hc send <terminal>` their feedback to the same planner and go back to step 5. Keep the tab open
   until approval.
7. **Approve.** On an explicit yes, set `status: approved` in the frontmatter of the files the yes
   covers: the plan, and the tasks file only if they approved it too (the only edits you make). Then
   close the planner's tab in the order of
   hc-wait.md step 5 (`herdr-app do tab.close --id <tab> --confirmed true` first), and delete
   `plans/.drafts/`, dispatch file included. "Looks fine" about one part is not approval of the
   whole; ask once more if unsure.
8. **Next step.** Tell the person the next skill is `run`, and that the untrusted repos (if any)
   must be trusted first.

## Planner process (in planner.md)

These are the steps the planner follows. They are kept here so the tier, gate and template rules
stay with the rest of this skill.

1. **Read, then ground the plan in the code, read-only.** Read the spec in full and the AGENTS.md
   or CLAUDE.md of each repo it touches. Then read the code each acceptance criterion touches and
   the closest existing example of the pattern, find how the repo builds and runs its tests (and
   that a failing test exits non-zero), and, when a gate depends on a build or a test suite, run it
   once on the base branch in a folder outside the repo as the baseline. Change nothing in a code
   repo. Write no code. If an open question blocks the slicing, ask the user.
2. **Map dependencies.** Foundations first: schema before API, contract before consumers.
3. **Slice vertically.** One complete working path per task, not one layer. Each slice leaves the
   system working. Riskiest first. Size XS (1 file) to XL (8+); break up anything L or bigger, with
   more than three acceptance criteria, or with "and" in its title.
   **Small spec:** when it touches one repo and has three or fewer acceptance criteria, write one
   task (one brief, one tasks line) for the whole spec, with no separate verification task. Do this
   only if that task is still size M or smaller with no "and" in its title; otherwise slice as
   above. A `pr` gate does not force a split.
4. **Write the plan** from the plan template, with a Coverage table. Every acceptance criterion in
   the spec maps to at least one task. If the spec has an end-to-end criterion that no single slice
   proves, add a last task that verifies it, with the spec's full test and build commands as its
   gate.
5. **Write one brief per task** to `plans/<prefix>-briefs/T<n>.md` from the brief template.
6. **Write the tasks file** from the tasks template, one line per task.
7. **Lint.** Run `python3 <skill dir>/../run/scripts/tasks.py lint plans/<prefix>-tasks.md` and fix
   every error. (`<skill dir>` is the folder that holds this SKILL.md.) Then check each `cmd:`
   gate against the repo: every tool, flag, path and test name exists or is created by the task,
   and the gate would fail if the task were not done.
8. **Review the plan**, at most two rounds. Each round uses a fresh reviewer that returns findings
   and never edits. **Round two runs only if round one had blockers.** A failed round counts toward
   the cap. The prompt names the round number: round 1 includes the sizing check (is each task's
   tier and effort right for the task), later rounds skip it.
   - **Outside Herdr** (no `$HC_TERMINAL_ID`): run `review` in plan mode in a fresh subagent on the
     model, with no effort (see `<skill dir>/../run/cost-guidance.md`). Pass the plan, tasks and briefs paths, the config's tier
     table and the round number.
   - **In Herdr**, start the reviewer as a split pane beside yours, as `planner.md` step 8
     shows (reviewer command from `[review] argv` in the config with the prompt appended, not
     `[[review.rounds]]`; wait and close rules in `../run/hc-wait.md`). The prompt is:

     ```text
     Follow <absolute path>/skills/review/SKILL.md in plan mode on plans/<prefix>-plan.md. Round: <n>. Read-only. Write the review to plans/.drafts/<prefix>-plan-review-<n>.md, then hc send <your address> "review: <that path>". Message nobody else. Planner: $HC_TERMINAL_ID.
     ```

   Fix every blocker. A sizing finding is a suggestion: change the tier when the reason holds, or
   keep it and say why in the tier reason. If blockers remain after round two, list them as open
   questions for the user. The reviewer is the only agent planning starts.
9. **Report and stop.** Run `python3 <skill dir>/../run/scripts/tasks.py repos plans/<prefix>-tasks.md`
   and list each repo with `trusted: false` in the result file. Write the result file and send
   `done:` to the coordinator. Never set `status: approved`: the coordinator does that on the
   person's explicit yes.

## The task brief

A worker may run in a different repo and never sees the spec or the plan. The brief is the only
home of the task's detail and stands alone. A brief never names the spec file or the plan file and
never says "see the spec": whatever the worker needs from them is copied into `## Details` or
`## Boundaries`. For a task in a folder that is not a git repo, the Branch line is `none`.

````markdown
# T<n>: <Task title>

<One paragraph: what this task delivers and why.>

Follow the `herdr-spec-kit:build` skill. Size: <XS|S|M>.
Effort: <level>. <One-line justification, required for `medium` on opus and for high, xhigh or max.>

## Scope
- In: <files and areas>
- Out: <what not to touch>
- Branch: `<prefix>/T<first task of the group>`, from `<base branch, or an earlier group's branch>`

## Details
<Everything the worker needs: behaviour, names, decisions and their reasons, edge cases.>

## Acceptance criteria
- [ ] <specific, testable condition>

## Verification
- [ ] `<command other than the gate>`: <what passing means>

## Boundaries
- Always: <spec boundaries that apply>
- Never: <spec boundaries that apply>

## Repo rules
- <rules from AGENTS.md / CLAUDE.md that apply and that the worker's CLI will not load itself>

## Limits
- Push only the branch above, and only if the gate is `pr`.
- No `/loop`, review loops or bot-comment fixing unless this brief or your coordinator asks.
- Stop once you have reported.

## Gate
<cmd:<command> | pr | manual>

## Agents
<None, or the agents this task starts and why. Each is a sub-agent of you: start it with
`hc run --parent "$HC_TERMINAL_ID"` (build skill, Ground rules), never in a tab.>

## Handoff
Write your handoff to `<absolute path>/plans/<prefix>-handoffs/T<n>.md`.
Earlier handoffs to read first: <absolute paths, or "none">.
````

## Templates

### The plan: `plans/<prefix>-plan.md`

The Gate column holds the kind and the reason only. The gate command is written in exactly two
places: the tasks line (the runner's source of truth) and the brief's `## Gate`.

````markdown
---
type: plan
title: <title>
status: draft
created: <YYYY-MM-DD>
spec: "[[<prefix>-spec]]"
tasks: "[[<prefix>-tasks]]"
---

# Plan: <title>

## Overview
<One paragraph.>

## Architecture decisions
- <Decision and rationale>

## Tasks
| ID | Title | Needs | Worker | Repo | Size | Tier: reason | Gate: reason |
|---|---|---|---|---|---|---|---|
| [[<prefix>-briefs/T1\|T1]] | <title> | none | W1 | `../app` | S | sonnet: <why> | cmd: <why> |

## Coverage
| Spec acceptance criterion | Task |
|---|---|
| <criterion, shortened> | T2 |

## Risks and mitigations
| Risk | Impact | Mitigation |
|---|---|---|

## Open questions
- <question needing the user>
````

### The tasks file: `plans/<prefix>-tasks.md`

````markdown
---
type: tasks
title: <title>
status: draft
created: <YYYY-MM-DD>
spec: "[[<prefix>-spec]]"
plan: "[[<prefix>-plan]]"
---

# Tasks: <title>

The runner (`run`) is the only writer of the `status`, `attempts`, `owner`, `pr`, `term` and
`started` and `head` segments. `owner` is the coordinator's terminal: it maps each task's agent to its owner.

- [ ] [[<prefix>-briefs/T1]] · T1 · worker W1 · repo ../app · tier sonnet · effort low · gate cmd:pnpm test api · status pending
- [ ] [[<prefix>-briefs/T2]] · T2 · needs T1 · worker W1 · repo ../app · tier haiku · gate pr · status pending
- [ ] [[<prefix>-briefs/T3]] · T3 · needs T2 · repo ../web · tier haiku · gate pr · status pending
````

#### Line grammar

- `- [ ] ` then segments joined by ` · `: the link `[[<prefix>-briefs/T<n>]]`, the ID `T<n>`, then
  `<keyword> <value>` segments.
- `needs T<n>[@pr-ready|@merged], ...`; `worker W<n>` (optional); `repo <path>`; `tier haiku|sonnet|opus`;
  `effort low|medium|high|xhigh|max` (every non-haiku task; never on haiku);
  `gate cmd:<command>|pr|manual` (a command may not contain ` · `); `status pending`.
- The runner adds `status`, `attempts`, `owner`, `pr`, `term`, `started` and `head` and ticks the box.
  Each agent is a sub-agent of the coordinator (`hc run --parent`), so the trail runs
  coordinator, then task agent, then any agent that task starts (see build's ground rules).

The runner reads and writes these lines only through `tasks.py`; `tasks.py lint` is the check.

## Red flags

- `manual` without a reason.
- A `grep` gate on a code task.
- A brief that names the spec or plan file.
- A path, pattern or gate command in a brief that the planner did not check in the repo.
- Setting `status: approved` without an explicit yes.
- The coordinator writing the plan body, or reading the planner's review or transcript.
- Starting an agent other than the planner (which starts the plan reviewer). Planning never dispatches a task.
- Creating a Herdr space (`space.new`), or answering a planner's dialog.
- Dispatching a planner on any model other than `[planner] model` (default sonnet), or passing it `--effort`, unless the person names one.

## Verification

- [ ] `tasks.py lint` passes
- [ ] The Coverage table has no empty row and every spec acceptance criterion is in it
- [ ] Spec, plan, tasks and briefs share one prefix and link with `[[wikilinks]]`
- [ ] Every brief's Scope paths and every `cmd:` gate were checked against the repo, and the plan
      records the baseline or why there is none
- [ ] The plan was reviewed (sizing check on round 1 only), nothing was committed to a code repo, and the planner's tab is closed after approval
