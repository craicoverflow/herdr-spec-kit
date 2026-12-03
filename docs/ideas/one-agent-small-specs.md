# One agent for small single-repo specs

## Problem Statement
How might we let herdr-spec-kit run a small, single-repo spec with one agent, so we stop paying for one agent per slice without losing the gates the spec needs?

## Context
- `plan` slices every spec vertically. Each slice becomes one brief, one line in the tasks file, and one agent when `run` dispatches it.
- The split rules are: size XS to XL, break up anything L or bigger, anything with more than three acceptance criteria, and any title with "and" (`skills/plan/SKILL.md`, step 3; `skills/plan/planner.md`).
- A single-repo spec with a few criteria therefore still gets several agents, each with a fresh context.

## Recommended Direction
The planner decides. When a spec touches one repo and has three or fewer acceptance criteria, `plan` writes one task (one brief, one tasks line, one agent) that covers the whole spec. `run` needs no change, since it already dispatches whatever `tasks.md` lists. Larger or multi-repo specs keep the current vertical slicing. The single task keeps its gate, so a PR gate on it is fine.

## Key Assumptions to Validate
- [ ] One agent can finish a three-criteria, single-repo spec without a handoff overflow. Test: run one real small spec and check the handoff size and attempt count.
- [ ] The planner can tell single-repo from multi-repo specs reliably. Test: dry-run `plan` on existing specs.
- [ ] Losing per-slice reports is acceptable for small specs. Test: ask after a trial run whether the per-slice reports were used.

## MVP Scope
In: a rule in the slicing step of `plan/SKILL.md` and `planner.md` that single-repo, three-or-fewer-criteria specs with no cross-task dependency produce one task. One line in the tier and gate guidance.
Out: any change to `run`, `build`, or the gate logic.
Done when: a small sample spec yields one task and `tasks.py lint` passes.

## Not Doing (and Why)
- Run-time merging of tasks: moves the decision to dispatch, so the plan file no longer shows what actually runs.
- A per-spec question about slicing: adds friction to every spec for a default that should just be right.
- Changing commit-as-you-go in `build`: it keeps one long agent recoverable.
- Dropping gates for small specs: the single task still runs its gate.

## Decisions From the Session
- Planner collapses small specs; `run` is unchanged.
- Small means one repo and at most three acceptance criteria.
- A PR gate does not force a split. One task opens one PR, and a small PR is fine. Split only for a distinct opus-tier step or a verification pass that must follow the build (proposed, not yet confirmed).
- Token cost matters more than a per-slice review trail.
- A one-task spec needs no separate end-to-end verification task. Its gate covers the usual checks (tests, typecheck, CI passing), and the task proves every criterion.

## Open Questions
- Does the user's `pr` gate rule handle a larger single-task diff well? Untested, so check on the first dry run.
