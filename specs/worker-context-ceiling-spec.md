---
type: spec
jira:
title: Worker context ceiling at task boundaries
status: draft
tags: []
created: 2026-12-23
plan: "[[worker-context-ceiling-plan]]"
tasks: "[[worker-context-ceiling-tasks]]"
---

<!-- A section that does not apply: one line, "n/a: <why>". Point to AGENTS.md rather than restating it. -->

# Spec: Worker context ceiling at task boundaries

Keep every worker's context under one common ceiling (40% of the model window by default), so that a
worker group does not run a single agent to 60–70% of its window. The planner splits work so that a
group fits under the ceiling, warns when one task cannot fit on its own, and the run starts a fresh
worker at the next task boundary when the ceiling is reached.

Source: `docs/ideas/worker-context-ceiling.md`.

## Objective

### Problem

- A planner grouped too many tasks into one worker. The worker reached 60–70% of its window.
- The current group rule is a count ("about six S or M tasks"), which is a proxy and does not track tokens.
- The carry-over threshold is 55% (`[workers] carry_max_pct`), above the 40% the person wants.

### Users

- The person who approves plans and runs `run`. They want fewer, cheaper-per-task workers only when
  restarting is not a meaningful cost.

### Success

- No worker group hands over to a next task at or above the ceiling without a fresh worker starting.
- A plan whose single task is estimated over the ceiling says so before the run starts.
- The ceiling is one setting, default 40%, in `config.toml`.

## Scope

### In

- Default `[workers] carry_max_pct` changes from 55 to 40, the same key, with the same validation
  (whole number 1–100). One common limit for all models for now.
- The run compares the worker's real context % at each task boundary against `carry_max_pct`. At or
  above it, the next task in the group starts a fresh worker (`/clear` or a fresh start), as today's
  fallback does.
- The planner states, for any single task estimated above the ceiling, that it exceeds the ceiling on
  its own and suggests a split. Warn only: the plan is not blocked and the run is not stopped.
- Group sizing in the planner is estimated by tokens (sizing card), not only by task count. The
  "about six S or M tasks" rule remains as an upper bound.
- Docs that state 55% change to 40%: `config.example.toml`, `skills/config/SKILL.md`,
  `skills/plan/reference.md`, `README.md`.

### Out

- Killing or handing over a worker mid-task.
- Per-model ceilings (later; the key is designed so a per-model table can replace it).
- Token forecasting from transcripts.
- Any change to model tiers or effort.

## Requirements

1. `kitconfig.DEFAULTS["workers"]["carry_max_pct"]` is 40. A user value in `config.toml` still wins.
2. At a task boundary inside a group, `hsk` clears when context % is at or above `carry_max_pct`, or
   at or above `carry_max_tokens` on Haiku. Below both, context carries over as today.
3. The planner's output includes a warning line for each task whose estimate exceeds the ceiling.
   It does not change the tasks file's approval flow.
4. Each doc that names the default says 40%.

## Acceptance

- Unit tests: default is 40; a value of 35 clears at 36%; a value of 55 keeps 54% warm.
- `python3 -m unittest discover -s tests` passes with no new failures.
- A lint or plan check prints the over-ceiling warning for a task estimated above the ceiling.

## Open items

- How the planner's per-task estimate is produced (sizing card factors) and whether the estimate
  counts tokens. Decide in the plan.
