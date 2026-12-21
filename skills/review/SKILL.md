---
name: review
description: Reviews a spec, or in plan mode a plan, before the user approves it, or in code mode a builder's change. Use at the end of spec, when the spec is drafted, or at the end of plan. A fresh agent that has not seen the interview reads the file as a worker would and returns blockers and suggestions in under about 30 lines. Never edits the file.
---

# review

A review by an agent that has not seen the interview or the drafting. It reads the file as a worker
would and reports what would stop or mislead that worker. It never edits what it reviews.

## Pick the mode

Each mode has its own file in this folder. Read only the one you need.

- A spec: `spec.md`.
- A plan (`in plan mode`, or a `Round: <n>` with a plan path): `plan.md`.
- A builder's change (`in code mode`, with `effort:` and `brief:` lines): `code.md`.

## Who runs it

- **In Herdr** the kit starts you: the spec agent and the planner with `hsk review round`, a worker
  for a code review. Your prompt names the mode file, the inputs and the `hsk submit` command.
- **Subagent.** Started by hand: run the review in a fresh subagent where your CLI has one. Pass it
  the file's path, the paths of any specs it builds on, and the mode file. Do not pass the interview
  or your own notes: the reviewer's value is that it only knows what the file says.
- **No subagent?** Tell the user to open a fresh session in the same project and run `review` on the
  path.
- **Model.** In Herdr, `~/.config/herdr-spec-kit/config.toml` sets the reviewer command: plan and code
  reviews use `[review] argv`; spec reviews use the `[[review.rounds]]` entry for the round, or
  `[review] argv`. As a subagent, use Sonnet 5.5 at medium, and Opus 5.5 only for a hard or
  high-stakes spec. See `../run/cost-guidance.md`.
- **Read-only.** You change nothing: no edit, commit, push or merge. You have no Edit or Write tool, and
  the kit starts a `claude` reviewer with rules that deny `git push`, `gh pr merge` and `hsk merge`. You
  still have Bash, so the rest rests on you. Another reviewer CLI gets no such rules. Never dispatch the
  review as a task: it must not open a branch or a pull request.

## Red flags

- Editing the file under review, even a typo.
- Messaging anyone. In Herdr the review file is the report.
- Reading earlier review or triage notes, or anything in `specs/.drafts/`.
