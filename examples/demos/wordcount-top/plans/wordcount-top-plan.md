---
type: plan
title: Show the most common words with wordcount --top
status: approved
created: 2026-12-22
spec: "[[wordcount-top-spec]]"
tasks: "[[wordcount-top-tasks]]"
---

# Plan: Show the most common words with `wordcount --top`

## Overview
Three tasks in one repo, in a single worker group. The pure counting logic comes first (T1), then the CLI
flag that uses it (T2), then a short README section (T3). The work is small enough that the plan has no
PR gates: each task is checked by its own unit test command.

## Architecture decisions
- **Pure core, thin CLI:** `wordcount_core.py` holds `count_words` and `top_words` with no I/O, so the
  tests need no files. `wordcount.py` only parses arguments and prints.
- **One read of the file:** the CLI reads the file once and passes the text to the core, as the spec's
  boundaries require.

## Tasks
| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |
|---|---|---|---|---|---|---|---|
| [[wordcount-top-briefs/T1\|T1]] | Add pure counting and ranking helpers | none | W1 | `.` | S | haiku:medium | cmd |
| [[wordcount-top-briefs/T2\|T2]] | Add the `--top N` flag to the CLI | T1 | W1 | `.` | S | sonnet:medium | cmd |
| [[wordcount-top-briefs/T3\|T3]] | Document `--top` in the README | T2 | W1 | `.` | S | haiku:medium | cmd |

## Coverage
| Spec acceptance criterion | Task |
|---|---|
| `wordcount FILE` prints the same total as before | T2 |
| `--top 3` lists three lines, most frequent first | T1, T2 |
| `Cat,` and `cat` count as one word | T1 |
| Equal counts appear alphabetically | T1 |
| `--top 0` and a missing file exit 2 with one stderr line | T2 |
| The README describes `--top` with one example | T3 |
