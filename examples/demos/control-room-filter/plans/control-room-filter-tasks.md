---
type: tasks
title: Filter the task list by status in the control room
status: draft
created: 2026-12-22
spec: "[[control-room-filter-spec]]"
plan: "[[control-room-filter-plan]]"
---

# Tasks: Filter the task list by status in the control room

The runner (`run`) is the only writer of the `status`, `attempts`, `owner`, `pr`, `term` and
`started` and `head` segments. This file is a demo: it is `draft` because no one has approved it for `run`.

- [ ] [[control-room-filter-briefs/T1]] · T1 · worker W1 · repo . · tier haiku · effort medium · kind ui-logic · status pending · gate cmd:node --test mods/herdr-spec-kit-control-room/test/model.test.js
- [ ] [[control-room-filter-briefs/T2]] · T2 · needs T1 · worker W1 · repo . · tier sonnet · effort medium · kind ui · status pending · gate cmd:node --test mods/herdr-spec-kit-control-room/test/ && herdr-app check mods/herdr-spec-kit-control-room
- [ ] [[control-room-filter-briefs/T3]] · T3 · needs T2 · worker W1 · repo . · tier sonnet · effort medium · kind ui · status pending · gate pr · merge never
