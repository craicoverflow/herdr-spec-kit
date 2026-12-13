---
type: tasks
title: Deploy app x
status: draft
created: 2026-12-11
spec: "[[app-spec]]"
plan: "[[app-plan]]"
---

# Tasks: Deploy app x

- [ ] [[app-briefs/T1]] · T1 · repo ../app · tier haiku · effort medium · gate pr · verify cmd:kubectl get pods -l app=x -o name | grep -q . · after_merge main_ci · merge never · status pending
