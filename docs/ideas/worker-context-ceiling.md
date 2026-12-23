# Worker context ceiling

## Problem Statement
How might we keep each worker's context under a configurable ceiling (default 40%) across a whole plan, without paying for a fresh worker when grouping is cheap?

## Recommended Direction
Use a planning-time split and a runtime check, with the runtime check as the one that enforces the limit.

- **Planner:** Sizes each task and groups only as many tasks as the estimate says will fit under the ceiling. Replaces the current "about six S or M tasks" count, which is a proxy for tokens. If the planner estimates that a single task will go over the ceiling on its own, it flags that task in the plan so the person can split it before the run starts.
- **Runtime:** When a task finishes, the coordinator reads the worker's real context % (the statusline already records `context_pct` per session). At or above the ceiling, the next task in the group starts a fresh worker.
- **Config:** Reuse the existing `carry_max_pct` key under `[workers]` in `config.toml`, changing its default from 55 to 40. One common limit for every model for now. Per-model overrides come later, for models with very large windows (for example a 2M-token Opus) where 40% is no longer needed.
- **Planner flag:** Warn only; the run is not blocked.
- **Restart cost:** Judged cheap by default. A lean worker's fixed request is about 11k tokens (from `cost-guidance.md`), and the cache is written once. Fall back to grouping only when a restart is clearly expensive.

## Key Assumptions to Validate
- [ ] The coordinator can read each worker's context % at task end. Check that `statusline.py` writes it somewhere the coordinator can read per worker.
- [ ] One task cannot push a worker past the ceiling on its own. The check runs only at task boundaries, so a single large task is the failure case. Test with a task known to be big; the planner must flag or split it.
- [ ] A fresh worker per task is cheap. Compare `hsk cost` for a grouped and an ungrouped run of the same plan.
- [ ] A flat 40% suits every tier. Haiku has a 100k pricing tier and a 65k carry-over limit today, so a flat percentage of a different window size may not match.

## MVP Scope
- **In:** A configurable carry-over ceiling (default 40%) applied to all tiers in the group logic in `run`. A runtime check after each task that starts a fresh worker when the ceiling is reached. A planner rule that caps group size by estimated tokens, not task count, and flags any single task estimated over the ceiling.
- **Out:** Killing a worker mid-task, per-task token forecasting from transcripts, and changing model tiers.

## Not Doing (and Why)
- **Mid-task handoff** — Restarting a worker halfway through a task loses in-progress work and risks a broken branch. The task boundary is the safe point.
- **Exact token forecasting** — Predicting tokens per task from the spec is unreliable. Use the planner's estimate for the split and the real measurement for enforcement.
- **Per-task model changes** — Switching to a bigger model to fit more context is a cost decision, separate from this change.

## Open Questions
- None outstanding. Decisions: reuse `carry_max_pct` (default 40), common limit for now, planner flag warns only.
