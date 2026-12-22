---
type: spec
jira:
title: Filter the task list by status in the control room
status: approved
tags: [demo]
created: 2026-12-22
plan: "[[control-room-filter-plan]]"
tasks: "[[control-room-filter-tasks]]"
overrides: ""
---

# Spec: Filter the task list by status in the control room

A run can have thirty tasks, and the task list shows all of them. This adds a row of status chips above the list
so the person can show only the tasks that need them. It is a demo of the control room side of the workflow.

## Objective

### Problem

- On a long run the list is mostly `done` and `accepted` tasks, and the ones that need the person (`waiting`,
  `blocked`) are hard to find.
- The rail already counts those states, but clicking a count does nothing.

### Users

The person running herdr-spec-kit in the Herdr desktop app, watching a run they are not reading line by line.

### What it does

1. A row of chips sits above the task list: `All`, `Needs you`, `Running`, `Done`. Each shows its count.
2. `Needs you` shows tasks whose status is `waiting` or `blocked`. `Running` shows `running`. `Done` shows `done`
   and `accepted`. `All` shows every task.
3. The selected chip is highlighted. Selecting a chip keeps the selected task if it is still shown; otherwise the
   inspector shows `Nothing selected.`
4. The filter is kept for the open run only. Opening another run starts on `All`.
5. A filter that matches nothing shows `No tasks match this filter.` in the list.

## Decisions

1. **Filter in the model, not in the layout.** The filter is a pure function of the tasks, so it is tested with
   `node --test` and the layout only draws the result.
2. **Not persisted.** A filter survives a switch of tab but not a restart. Saving it would need a shared key,
   and the value is small.

## Commands

```text
Build:  n/a (the mod is plain JavaScript, no build step)
Test:   node --test mods/herdr-spec-kit-control-room/test/
Lint:   herdr-app check mods/herdr-spec-kit-control-room
Dev:    open the control room in the Herdr app and pick a run
```

## Project structure

```text
mods/herdr-spec-kit-control-room/
├── model.js          → filterTasks(tasks, chip), chip counts
├── rail.js           → the chip row above the task list
├── layout.js         → draws the filtered list and the empty message
└── test/             → node --test cases for model.js
```

## Code style

```js
export function filterTasks(tasks, chip) {
  const keep = CHIPS[chip] ?? CHIPS.all;
  return tasks.filter((t) => keep.has(t.status));
}
```

Plain ES modules, no framework beyond the mod's own `gpui-kit` helpers. Pure functions in `model.js`; no state in
the helpers.

## Testing strategy

- Framework: `node --test` (built in).
- `test/model.test.js` covers each chip, the count for each chip, and the empty result.
- The layout is checked with `herdr-app check` and by looking at the mod's fixtures in the app.

## Acceptance criteria

- [ ] The chip row shows the four chips with counts that match the tasks.
- [ ] `Needs you` shows only `waiting` and `blocked` tasks.
- [ ] A chip that matches nothing shows `No tasks match this filter.`
- [ ] Opening another run resets the chip to `All`.

## Verifying it live

Open a run with a mix of states (the fixture `review.json` has `waiting`, `done` and `accepted` tasks). Select
`Needs you`: only the waiting tasks should remain, and the count on the chip should match the rail.

## Boundaries

- **Always:** keep the filter pure; keep the rail counts and the chip counts computed from the same function.
- **Ask first:** persisting the chip across restarts; adding a fifth chip.
- **Never:** change how the inspector shows a task; change the task statuses.

## Open questions

- None for the demo.

## Out of scope

- Searching tasks by name.
- Sorting the list.
- Changing the rail's own state counts.
