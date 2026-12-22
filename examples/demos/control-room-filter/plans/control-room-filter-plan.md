---
type: plan
title: Filter the task list by status in the control room
status: approved
created: 2026-12-22
spec: "[[control-room-filter-spec]]"
tasks: "[[control-room-filter-tasks]]"
---

# Plan: Filter the task list by status in the control room

## Overview
Three tasks in the control room mod, in one worker group. The pure filter and its tests come first (T1), then the
chip row wired into the list (T2), then the empty-state and reset-on-open behaviour, checked in the app (T3). The
last task has a `pr` gate so a person can look at the change before it merges.

## Architecture decisions
- **Pure filter in `model.js`:** `filterTasks` and the chip counts live beside the existing task helpers, so the
  rail and the list cannot disagree about a count.
- **No new shared key:** the chip is held in the mod's own state and reset when the run changes (spec decision 2).

## Tasks
| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |
|---|---|---|---|---|---|---|---|
| [[control-room-filter-briefs/T1\|T1]] | Add the pure filter and chip counts | none | W1 | `.` | S | haiku:medium | cmd |
| [[control-room-filter-briefs/T2\|T2]] | Add the chip row above the task list | T1 | W1 | `.` | M | sonnet:medium | cmd |
| [[control-room-filter-briefs/T3\|T3]] | Empty state and reset on open | T2 | W1 | `.` | S | sonnet:medium | pr |

## Coverage
| Spec acceptance criterion | Task |
|---|---|
| Chip row shows four chips with counts matching the tasks | T1, T2 |
| `Needs you` shows only `waiting` and `blocked` | T1 |
| A chip that matches nothing shows the empty message | T3 |
| Opening another run resets the chip to `All` | T3 |
