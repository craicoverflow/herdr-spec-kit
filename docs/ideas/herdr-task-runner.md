# Herdr-dispatched task runner

## Problem Statement
How might we turn an approved `tasks.md` into a serial, cross-repo run where each task goes to the cheapest capable model, is verified by a gate, and reports back to one coordinator?

## Recommended Direction
Extend the task template with structured fields. The planner fills `tier` and `gate`; the human reviews them during plan approval.

```
id, repo, needs[], tier (haiku|sonnet|opus),
gate (cmd:<command> | pr), status (pending|running|waiting|done|blocked),
pr, handoff
```

A thin Claude coordinator in a Herdr Core terminal loops through ready tasks:

1. Start an agent pane in the task's repo.
2. Prompt it with the task plus prior handoff notes.
3. Wait for completion (background wait, not one long blocking call).
4. Run the gate.
5. Pass: record `done` and the handoff note. Fail: retry one tier up (Haiku -> Sonnet -> Opus), then stop and ask.

`tasks.md` is both the dashboard and the resume point. The coordinator is its only writer: workers report through a handoff file, so there is one writer and no races.

### Gates
- `cmd:<command>`: tasks with a natural executable check (tests, typecheck).
- `pr`: the task opens a PR, then a rule supplied only on the user's machine drives it to ready. The kit ships the contract, not the rule (see `docs/extending-gates.md`). If the gate has not passed within a timeout, escalate the tier.

### Cross-repo edges
`needs: A.T3@pr-ready` (default) or `needs: A.T3@merged` (opt-in per edge).
- `pr-ready` needs a stated strategy: stack on A's branch or check A's branch out.
- `merged` waits on a human: mark the task `waiting`, notify, and move on. Do not idle.

### Tiers
Fixed mapping, no per-task effort field: Haiku, Sonnet (medium), Opus (medium).

### Coordinator lifecycle
Long-lived by default, `/clear` at task boundaries (especially after long waits), resume by reading `tasks.md`. Cheaper while busy; a long idle wait can outlast the prompt-cache window and make the next turn pay full price.

## Key Assumptions to Validate
- [ ] Herdr completion detection (`agent wait`, `agent explain`) is reliable. Spike: prompt a pane running Haiku, background-wait, detect done.
- [ ] Waits longer than the 10-minute foreground limit work as background commands that wake the coordinator.
- [ ] Haiku plus a gate handles "trivial" tasks. Run 5-10 real ones and count escapes.
- [ ] Handoff notes give cold agents enough context.
- [ ] The planner can write a usable `gate` for most tasks.
- [ ] A cheaper-tier agent can drive a `pr` gate rule to a pass. Measure time and retries per tier.
- [ ] Attaching to and taking over panes is something actually used. If not, plain Claude subagents with a `model` param are simpler.

## MVP Scope
In: task file schema, a coordinator skill, serial dispatch via Herdr into per-repo panes, gate execution, one-tier escalation chain, status write-back, handoff notes.

Prove it on one real multi-task plan across two repos.

## Not Doing (and Why)
- Parallel agents and worktrees: work is dependency-ordered, parallelism happens across repos.
- Self-calibrating tier ledger: premature until the basic loop produces data.
- Reviewer-tier on every task: expensive; only for tasks with no gate.
- Auto-merge or auto-PR: keep a human at the merge point.
- Custom UI: Herdr plus `tasks.md` is the UI.
- Coordinator reading full agent transcripts: gate results and handoff notes only.
- Employer-specific tooling in tracked files: gate commands live in local config.

## Open Questions
- Round cap on `pr` before escalating a tier?
- `pr-ready` cross-repo edges: stacked branches or checked-out dependency?
- Who writes handoff notes: the agent or the coordinator?
- ~~Relationship to `herdr-specd`~~ Resolved: this repo is its successor. No Herdr.app mod or layout, and no dependency on `herdr-task` (it is not part of Herdr Core). Agents are driven with the `hc` CLI (`hc run`, `hc send`, `hc wait`); the separate `herdr` multiplexer CLI is not used. The interview, spec and review skills are carried over with a rename; plan and build are rewritten around the tasks file; `spec-kit-run` is the new coordinator.
- Can an agent in a repo read a brief file that lives in the spec folder without a permission dialog, or must the brief be inlined in the prompt?
- How to set per-tier effort on the agent (`agent start -- <native args>`), and whether `--model` takes the aliases directly.
