# Demos

Permanent, checked-in examples of herdr-spec-kit in use. Each folder is one small feature taken through
the workflow, so you can read what each stage produces without running anything.

| Demo | Shows |
|---|---|
| [wordcount-top](wordcount-top/) | The spec-kit workflow end to end on a toy CLI: an approved spec and plan, a tasks file waiting for `run`, and one brief per task. |
| [control-room-filter](control-room-filter/) | The same workflow for a change to the control room mod, with a UI task, a pure-logic task and a gate that is a `node --test` run. |

## What is a stub

Every demo here is a **stub**: the documents are real and follow the templates the skills write, but the
code they describe does not exist. Nothing in `examples/demos/` is built, tested or run by the test suite. The
gates name the commands a run would use, so they show what "done" means for each task, not a result.

Each demo's tasks file is `status: draft`, the state after `plan` and before the person approves it for
`run`. To see the later states, read the finished runs in `plans/` (for example
`plans/control-room-review-tasks.md`, where every task is `accepted` with its PR and merge recorded).

## Layout

```text
examples/demos/<name>/
├── specs/<name>-spec.md          written by spec (status: approved)
└── plans/
    ├── <name>-plan.md            written by plan (status: approved)
    ├── <name>-tasks.md           written by plan, one line per task (status: draft)
    └── <name>-briefs/T<n>.md     one stand-alone brief per task
```

Paths inside a demo are relative to the demo folder. Links in the tasks file and plan use the same
`[[name]]` form the real plans use.

## Check a demo's tasks file

```sh
python3 skills/run/scripts/tasks.py lint examples/demos/<name>/plans/<name>-tasks.md --plan
```

The lint reads each brief's `## Sizing` card and checks it against the tasks line. Both demos lint with
no errors. The one warning each has is that the group mixes tiers, so the whole group runs on its highest
tier (sonnet); that is the lint showing a real cost trade-off, not a problem to fix.
