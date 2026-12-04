# Cost guidance

Shared by `plan`, `run`, `build`, `review` and `config`. It lives in `skills/run/` beside `hc-wait.md`
so a plugin install carries it. Link to it by relative path (`../run/cost-guidance.md`).

**Pricing below was cached on 2026-11-03 and may be stale. Re-verify live rates before relying on an
exact number.** The rules that follow do not depend on the exact figures.

## Rates (USD per 1M tokens, input / output)

| Model | Input / output | Notes |
|---|---|---|
| Haiku 5.5 | $0.10 / $0.50 | |
| Sonnet 5.5, Sonnet 5 | $2 / $10 | Sonnet 5.5 cache reads $0.10 |
| Sonnet 4.6 | $3 / $15 | |
| Opus 5.5 | $4 / $20 | cache reads $0.20 |
| Opus 5, 4.8, 4.7, 4.6 | $5 / $25 | |
| Fable 5.2 | $8 / $40 | |

## Rules

- **Never pick an older model for cost.** Older models cost the same or more per token than their
  successors. Always use the current model of a tier.
- **Effort is the main cost lever.** It sets thinking depth, tool-call volume (fewer, consolidated
  calls at low effort) and preamble. Thinking tokens bill as output, the expensive side. Levels:
  `low`, `medium`, `high`, `xhigh`, `max`. Model defaults: Opus 5.5 and Haiku 5.5 `medium`, Sonnet
  5.5 `high`. This kit does not use those: the `plan` skill sets effort per task, and config holds
  models only.
- **Judge cost per completed task, not per request.** If low effort needs extra turns or retries to
  finish, it is not cheaper.
- **Gains flatten out.** Coding and long-horizon agentic work respond to `high` or `xhigh`. Simple
  edits, lookups, chat and classification usually do fine at `low` or `medium`.
- **Do not switch models mid-task.** Caches are model-scoped: a switch discards the cache. Before
  escalating the tier on a failed task, raise effort one level on the same model first.

## Tier and effort guidance for this kit

Effort is chosen per task by the planner, never by config. A task with no effort runs with no
`--effort` flag.

| Tier | Model | Use for | Usual effort |
|---|---|---|---|
| `haiku` | Haiku 5.5 | mechanical or high-volume tasks | none (never passed) |
| `sonnet` | Sonnet 5.5 | everyday work (the default) | `medium`, or `low` for simple edits |
| `opus` | Opus 5.5 | hard or high-stakes tasks only | `low` |
| (none) | Fable | only after a lower tier has clearly hit its limit; never planned | n/a |

- `medium` on Opus only when the planner is very sure it is warranted, with a one-line reason in the
  brief.
- `high`, `xhigh` and `max` only for tasks that earned them (hard debugging, multi-file refactors,
  long agentic runs), each with a one-line reason in the brief.
- Reviewers and other role agents (planner, spec drafter) take a model only, never an effort.
- Failure ladder: retry once on the same tier and effort with a sharper brief, then one effort level
  up on the same model, then the next tier.
