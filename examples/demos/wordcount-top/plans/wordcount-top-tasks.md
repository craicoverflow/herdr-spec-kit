---
type: tasks
title: Show the most common words with wordcount --top
status: draft
created: 2026-12-22
spec: "[[wordcount-top-spec]]"
plan: "[[wordcount-top-plan]]"
---

# Tasks: Show the most common words with `wordcount --top`

The runner (`run`) is the only writer of the `status`, `attempts`, `owner`, `pr`, `term` and
`started` and `head` segments. This file is a demo: it is `draft` because no one has approved it for `run`.

- [ ] [[wordcount-top-briefs/T1]] · T1 · worker W1 · repo . · tier haiku · effort medium · kind ui-logic · status pending · gate cmd:python3 -m unittest tests.test_core
- [ ] [[wordcount-top-briefs/T2]] · T2 · needs T1 · worker W1 · repo . · tier sonnet · effort medium · kind cli · status pending · gate cmd:python3 -m unittest tests.test_cli
- [ ] [[wordcount-top-briefs/T3]] · T3 · needs T2 · worker W1 · repo . · tier haiku · effort medium · kind docs · status pending · gate cmd:grep -q -- '--top' README.md · merge never
