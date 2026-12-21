# Cost guidance

Shared by `plan`, `run`, `build`, `review` and `config`. It lives in `skills/run/` beside `hc-wait.md`
so a plugin install carries it. Link to it by relative path (`../run/cost-guidance.md`).

**Pricing below was checked on 2026-12-08 against platform.claude.com/docs/en/about-claude/pricing and may
be stale. Re-verify live rates before relying on an exact number.** The rules that follow do not depend on
the exact figures.

## Rates (USD per 1M tokens, input / output)

| Model | Input / output | Cache write 5-minute | Cache write 1-hour | Cache read | Notes |
|---|---|---|---|---|---|
| Haiku 5.5 | $0.10 / $0.50 | $0.125 | $0.20 | $0.01 | a request over 100k prompt tokens is priced whole at $0.50 / $2.50, reads $0.05 |
| Sonnet 5.5 | $2 / $10 | $2.50 | $4 | $0.10 | |
| Sonnet 5 | $2 / $10 | $2.50 | $4 | $0.20 | |
| Sonnet 4.6 | $3 / $15 | $3.75 | $6 | $0.30 | |
| Opus 5.5 | $4 / $20 | $5 | $8 | $0.20 | |
| Opus 5, 4.8, 4.7, 4.6 | $5 / $25 | $6.25 | $10 | $0.50 | |
| Fable 5.2 | $8 / $40 | $10 | $16 | $0.20 | |

Cache writes cost 1.25x input for 5 minutes and 2x input for 1 hour, on every model. Cache reads cost
0.05x input on Opus 5.5 and Sonnet 5.5, 0.025x on Fable and Mythos 5.1 and 5.2, and 0.1x on every other
model, Haiku 5.5 included. `tasks.py` (`PRICES`) prices transcripts with these figures.

## Rules

- **Never pick an older model for cost.** Older models cost the same or more per token than their
  successors. Always use the current model of a tier.
- **Effort is the main cost lever.** It sets thinking depth, tool-call volume (fewer, consolidated
  calls at low effort) and preamble. Thinking tokens bill as output, the expensive side. Levels:
  `low`, `medium`, `high`, `xhigh`, `max`. Model defaults: Opus 5.5 and Haiku 5.5 `medium`, Sonnet
  5.5 `high`. This kit does not use those: the `plan` skill sets an effort on every task.
- **Where to see what a run cost.** `attempts` in the tasks file shows the tier and effort of each attempt.
  `python3 skills/run/scripts/hsk.py cost <spec prefix> --text` prices the whole run by role: your
  coordinator session (in windows), the spec agent, reviewers, the planner, workers and triage, with their
  subagents and `/clear` successors, the 5-minute and 1-hour cache writes apart, and agents on other CLIs
  shown as unpriced. `--session` gives one coordinator session across runs. The ledger
  (`$XDG_STATE_HOME/herdr-spec-kit/ledger.jsonl`) keeps one line per worker attempt and, from each phase-end
  freeze, one per role session. Dollars are list prices: real on an API key, notional on a subscription
  (`[ledger] billing`, by default from the login). Per role it also shows the waits over 5 minutes between
  requests, the cache written after them and the longest wait: a 5-minute cache is lost on each such wait.
- **Lean starts.** Every Claude agent the kit launches starts with claude.ai connectors off and the skills
  list capped (`[lean]` in the config): about 10k fewer tokens on every request (probe 1). Each role also
  gets its own `--tools` list: a lean worker's request goes from 44.6k tokens to about 11k.
- **Code Mode where it pays.** On a many-file change whose edits must go through the Write and Edit tools,
  Code Mode cut a worker's cost and wall time by about half (Haiku −53% $, Sonnet −65% $, spike
  `docs/spike-code-mode.md`): the worker loops `edit()` in a few lines instead of writing each file out as
  tool input. Elsewhere it is neutral or worse (+12% on a small Haiku task, +57% on a 40-file change where
  shell edits were allowed) and adds about 2.8k tokens to every request. Hence opt-in, per task (`code on`).
- **Cache lifetime per role.** `1h` for the spec agent, the idea agent and the planner, `5m` for workers,
  reviewers and triage, on every login (`[cache]`). A 1-hour write costs 2x input, a 5-minute one 1.25x.
- **No timers.** An agent must leave no background command or timer pending when it reports: a timer that
  fires later re-writes the agent's whole context (0.10.0 run: $0.85 for one `sleep 900`).
- **One phase per session.** End `spec` and `plan` with `/clear`. Any current agent or model can
  coordinate `run` (it warns once if heavy, never stops); for the cheapest Claude coordinator, start a
  dedicated session with the line `hsk coordinator` prints: Haiku at low effort, five tools, about 6k tokens per
  request instead of 41–55k.
- **A wake only when there is something to tell you.** Agents report by file (`hsk finish`, `hsk done`, `hsk submit`), and in a
  run `hsk drive` takes the routine steps in code, so a pass, a retry or a fix round costs the coordinator no
  turn.
- **Budget check while it runs.** `tasks.py board` shows each task's cost against its budget (a note at 2x)
  and the run total; `hsk drive` wakes the coordinator once at 3x, 6x and so on, so it can tell the person.
  By default nothing is stopped: a budget is advice. With `[run] stop_task_over_budget = true`, the worker is
  ended and its task blocked at 3x.
- **Judge cost per completed task, not per request.** If low effort needs extra turns or retries to
  finish, it is not cheaper.
- **Gains flatten out.** Coding and long-horizon agentic work respond to `high` or `xhigh`. Simple
  edits, lookups, chat and classification usually do fine at `low` or `medium`.
- **Raise effort before the tier.** Before escalating the tier on a failed task, raise effort one
  level on the same agent first: it buys more quality per dollar than a bigger model.

## Budget table

Budgets on the sizing card come from this table unless the ledger has at least 5 runs of the same kind
at that `tier:effort` (then use the `tasks.py stats` median). `hsk size` applies both rules. Assumptions: S-sized tasks, fresh agent,
estimated figures, not measured, dated 2026-12-06; judge from measured data when the ledger has it.

| Effort | Haiku | Sonnet | Opus |
|---|---|---|---|
| low | $0.02 | $0.25 | $0.49 |
| medium | $0.02 | $0.38 | $0.76 |
| high | $0.04 | $0.63 | $1.26 |
| xhigh | $0.06 | $1.04 | $2.08 |

For `max`, or when an advisor is set and the table has no figure, use the next figure up and add a short
note in the brief. The budget is recorded and shown by `stats`; it is not enforced.

## Tier and effort guidance for this kit

Task effort is chosen per task by the planner, never by config. A task with no effort runs with no
`--effort` flag, and lint warns.

| Tier | Model | Use for | Usual effort |
|---|---|---|---|
| `haiku` | Haiku 5.5 | mechanical or high-volume tasks | `medium` (takes `low` to `max`; `low` may skip checks) |
| `sonnet` | Sonnet 5.5 | everyday work (the default) | `medium`, or `low` for simple edits |
| `opus` | Opus 5.5 | hard or high-stakes tasks only | `medium` |

- `high`, `xhigh` and `max` only for tasks that earned them (hard debugging, multi-file refactors,
  long agentic runs). When that needs an `override:` line: `../plan/reference.md`, "Tier".
- Role agents (planner, spec agent, reviewers) take a model and an effort, set in config
  (`[planner] effort`, `[spec] effort`; reviewers take the effort in their argv).
- Failure ladder, at most 3 worker attempts: after the first failure, the same agent gets the debugging
  protocol and one effort level up in place; after the second, a cheap read-only triage agent
  classifies the failure. Only `capability` moves up a tier; `brief` and `environment` block.
