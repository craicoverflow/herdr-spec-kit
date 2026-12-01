---
name: plan
description: Turns an approved spec into a plan, a tasks file and one stand-alone brief per task. Use when specs/<name>-spec.md exists and the work needs breaking into vertical slices that run in dependency order. Writes plans/<name>-plan.md, plans/<name>-tasks.md and plans/<name>-briefs/T<n>.md with a repo, a model tier and a gate per task. Does not dispatch anything: run does.
---

# plan

Reads one spec, slices the work vertically, and chooses a repo, a model tier and a gate for each
task. It writes three things: the plan, the tasks file and a brief per task. It stops there. The
person reviews the tier and gate columns, then runs `run`.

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
plans/<prefix>-handoffs/          (created and filled by run)
```

The prefix is the spec's file name without `-spec.md`. Take it from the spec; never rename it.
Plan and tasks files carry Obsidian frontmatter (`type`, `title`, `status`, `created`) and link to
their neighbours with `[[wikilinks]]`.

## Tier

Choose a tier for every task and write a one-line reason in the plan. Effort is not a per-task
choice: it is fixed per tier in the runner's config (default: Haiku none, Sonnet medium, Opus
medium).

| Tier | Alias | Use for |
|---|---|---|
| Trivial | `haiku` | docs, renames, config, copy, mechanical edits with an obvious check |
| Standard (default) | `sonnet` | most tasks |
| Complex | `opus` | cross-cutting changes, unclear requirements, tricky refactors, concurrency, migrations |

- When the call is close, go up one tier.
- Never `haiku` for a task that touches more than one module.
- The runner escalates a tier on a failed gate, so a too-low guess costs a retry, not the plan.
- Ask the user first before giving Opus to more than half of the tasks.

## Gate

Every task has a gate: how the runner decides it is done. Never leave it empty.

- `cmd:<command>`: an executable check run in the task's repo (tests, typecheck). Exit 0 passes.
- `pr`: the task opens a PR, then a rule supplied on the user's machine (not part of this kit, see
  `docs/extending-gates.md`) drives it to ready. Use for most code tasks in repos that gate on PRs.
- `manual`: the person confirms. Use only when nothing can be checked, and say why.

## Needs

`needs T1, T3@pr-ready, T4@merged`. A bare ID means `@pr-ready`: the task has passed its gate, so
its PR is open and green. `@merged` waits for a human merge, so use it only when a task truly needs
the other's code on the default branch.

For a `@pr-ready` edge across repos, the plan section must say how the dependent task gets the
code: stack its branch on the other task's branch, or check that branch out. Never leave it implicit.

## Process

1. **Read, read-only.** Read the spec in full and the AGENTS.md or CLAUDE.md of each repo it
   touches. Write no code. If an open question blocks the slicing, ask the user.
2. **Map dependencies.** Foundations first: schema before API, contract before consumers.
3. **Slice vertically.** One complete working path per task, not one layer. Each slice leaves the
   system working. Riskiest first. Size XS (1 file) to XL (8+); break up anything L or bigger, with
   more than three acceptance criteria, or with "and" in its title.
4. **Write the plan** from the plan template. Each `### Task <n>` section has the task's detail,
   repo, tier with reason, gate and `needs`.
5. **Write the tasks file** from the tasks template, one line per task.
6. **Write one brief per task** to `plans/<prefix>-briefs/T<n>.md` from the brief template.
7. **Stop.** Tell the user the tier and gate columns are ready to review, and that the next skill is
   `run`. Do not start any agent.

## The task brief

A worker may run in a different repo and has not read the plan. The brief stands alone: it says what
the task is, the files in and out of scope, the acceptance criteria, the verification commands, the
spec boundaries that apply, the repo rules that matter, the gate, the handoff path and which earlier
handoffs to read. It tells the worker to follow `herdr-spec-kit:build`.

````markdown
# <Task title>

<One paragraph: what this task delivers and why.>

Follow the `herdr-spec-kit:build` skill.

## Scope
- In: <files and areas>
- Out: <what not to touch>

## Details
<The plan section, inlined.>

## Acceptance criteria
- [ ] <specific, testable condition>

## Verification
- [ ] `<command>`: <what passing means>

## Boundaries
- Always: <spec boundaries that apply>
- Never: <spec boundaries that apply>

## Repo rules
- <rules from AGENTS.md / CLAUDE.md that apply>

## Gate
<cmd:<command> | pr | manual>

## Handoff
Write your handoff to `<absolute path>/plans/<prefix>-handoffs/T<n>.md`.
Earlier handoffs to read first: <paths, or "none">.
````

## Templates

### Plan: `plans/<prefix>-plan.md`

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

### Task 1
**Title:** <title>
**Description:** <one paragraph>
**Acceptance criteria:**
- [ ] <testable condition>
**Verification:**
- [ ] <command or manual check>
**Needs:** <Task numbers with @pr-ready or @merged, or None>
**Repo:** `<path>`
**Files likely touched:** `<path>`
**Size:** XS | S | M
**Tier:** haiku | sonnet | opus: <one-line reason>
**Gate:** cmd:<command> | pr | manual: <one-line reason>

### Checkpoint: after Tasks 1-3
- [ ] Tests pass and it builds
- [ ] Core flow works end to end

## Risks and mitigations
| Risk | Impact | Mitigation |
|---|---|---|

## Open questions
- <question needing the user>
````

### Tasks: `plans/<prefix>-tasks.md`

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

The runner (`run`) is the only writer of the `status`, `attempts`, `pr`, `tab`, `term` and
`started` segments.

- [ ] [[<prefix>-plan#Task 1]] · T1 · repo ../app · tier sonnet · gate pr · status pending
- [ ] [[<prefix>-plan#Task 2]] · T2 · needs T1 · repo ../web · tier haiku · gate cmd:pnpm test · status pending
````

#### Tasks-line grammar

The runner parses these lines, so keep to this grammar.

- A line is `- [ ] [[<prefix>-plan#Task <n>]]` followed by segments, each preceded by ` · `.
- Segments: `T<n>` (the task ID); `needs <ID>[@pr-ready|@merged], ...`; `repo <path>`;
  `tier haiku|sonnet|opus`; `gate cmd:<command>|pr|manual`;
  `status pending|running|waiting|done|blocked`; `attempts <tier>[>tier...]`; `pr <url>`;
  `tab <id>`, `term <addr>` and `started <ISO time>` (the running task's ephemeral tab, terminal and
  start time, which the runner writes when it starts the agent and uses to time the wait).
- The runner ticks the checkbox when `status done`. Unknown segments are ignored.

## Red flags

- A task with no gate, or `manual` without a reason.
- `haiku` on a task that touches more than one module.
- A cross-repo `@pr-ready` edge with no stacking or checkout strategy.
- A brief that says "see the plan" instead of carrying the detail.
- Starting an agent. Planning never dispatches.

## Verification

- [ ] Spec, plan, tasks and briefs share one prefix and link with `[[wikilinks]]`
- [ ] Every task has acceptance criteria, a verification step, a repo, a tier and a gate, and is no
      bigger than M
- [ ] Every `needs` edge in the tasks file matches the plan's `**Needs:**`
- [ ] Every brief is non-empty, stands alone, and ends with the handoff path
- [ ] Nothing was committed to a code repo and no agent was started
