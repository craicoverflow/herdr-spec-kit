# Planning rules

For the planner (`planner.md`) and for anyone editing a plan by hand. Paths are relative to this file.

## Words

- **gate**: how the runner decides a task is done, before its PR merges.
- **verify**: the optional command that proves it live, after the merge.
- **check card**: a reusable verify, kept in your `[kb]` folder.
- **depth**: how far the spec interview goes. **effort**: how hard an agent thinks. **tier**: the model class.

## Tier

Tier, effort and advisor for every task come from its **sizing card**, a line in the brief's
`## Sizing` section. Score six factors, each 0, 1 or 2, then apply the mapping below. Be cost-aware:
effort is the main cost lever. Rates and the failure ladder are in `../run/cost-guidance.md`
(pricing there is dated: re-verify before quoting numbers). Never pick an older model for cost.

| Factor | 0 | 1 | 2 |
|---|---|---|---|
| D design | settled | partly settled | open |
| S scope | one file or module | two or three modules | cross-cutting |
| V detection | strong `cmd:` gate that exercises the behaviour | lint or schema only, or `pr` | `manual`, or visible only after merge |
| R risk | dev only, easy to revert | shared base, staging, reversible migration | prod, data loss, security, deletions |
| N novelty | copies a pattern | familiar libraries | new API or version |
| C context | under about 1k lines to read | 1k to 3k | over 3k |

`python3 "$HSK" size D0 S0 V1 R0 N0 C0 [--kind <kind>]` applies the mapping below and
prints the card line (`D0 S0 V1 R0 N0 C0 → haiku:medium · advisor none`) and the tasks-line segments.
Copy them; score the factors yourself. The model names are Haiku 5.5, Sonnet 5.5 and Opus 5.5.

| Tier | Alias | Mapping |
|---|---|---|
| Trivial | `haiku` | D=S=N=C=0 and V<=1 |
| Complex | `opus` | D=2 and (R>=1 or S>=1) |
| Standard (default) | `sonnet` | everything else |

- **Effort:** start at `medium`; add one level for each of V=2, R=2 and N=2 (levels: low, medium,
  high, xhigh, max). Narrow open design (D=2, R=0, S=0) is at least `high`. The mapping stops at
  `high`. `sonnet` may be `low` when D=S=V=R=C=0 and N<=1.
- **Advisor:** `opus` on `sonnet` when D=1, or R=2 and V>=1, or D=2 with R=0 and S=0; `sonnet` on
  `haiku` when R=2; otherwise `none`.
- **Override:** a card whose tier, effort or advisor the mapping does not give needs an
  `override: <reason>` line in the brief. So `xhigh` and `max` always need one, and a `high` the mapping
  gives needs nothing. A profile's sizing hint goes there too, as
  `override: profile <file name>: <hint>`. `tasks.py lint` errors on a departure without one, and on a task line whose tier, effort or advisor differs from the card.
- Write `effort <level>`, `advisor <model>` (only when not `none`) and optionally `kind <name>` on the
  tasks line, matching the card. Haiku takes `low` to `max`; `low` may skip checks.
- When the call is close, take the lower value. A failed gate gets the same agent one effort level
  up, then a triage agent, then at most one tier up, so a too-low guess costs a retry, not the plan.
- Ask the user first before giving Opus to more than half of the tasks.
- A one-task spec takes the tier and gate of its hardest acceptance criterion.
- **Context estimate:** under the card, write `context: <n>k`: your estimate of the tokens the task itself
  adds to its worker's context, in thousands, without the lean start (about 11k). Take the lines to read
  times about 12 tokens, plus 10k to 30k for tool output, edits and test runs. As a check, past fresh workers
  in the herdr-spec-kit repo wrote 30k to 125k tokens of new context. It never changes the tier, effort or
  advisor. `tasks.py lint --plan` compares it with the `[workers] carry_max_pct` ceiling.

## Workers

**Work that ships as one PR gets one agent.** Slices stay separate tasks (own brief, gate and
commit), and tasks that share a PR share a `worker W<n>`. This is the default: group consecutive
tasks in one repo unless there is a reason to split.

- A group: one repo, consecutive task lines, one branch (`<prefix>/T<first>`), one PR.
- Only the last task may have a `pr` or `manual` gate. Give the others a `cmd` gate.
- Each task after the first needs the one before it (`needs T<n-1>`).
- Only the first task may need `@merged` or `@verified`. Others need only tasks in the group or before it.
- The group runs on its highest tier (`lint` warns when tiers are mixed). Context carries over across tasks in the group while context usage stays under 40% (`[workers] carry_max_pct`) (and under 65k tokens on Haiku), falling back to `/clear` (or a fresh start) above that or when the next task has `clear`; `carry` forces carry-over even above the threshold. A hand-over also starts clean when the worker's prompt cache is cold (idle longer than `[cache] worker`: 5 minutes by default, an hour with `1h`), because the kept context would be written again in full; `carry` keeps what the worker learned. Set `carry` when a task needs the context of the one before it and that task's gate runs for more than about 4 minutes. Each task runs at its own effort (never via `/effort`, which overwrites the person's saved default: `hsk` resumes the session with `claude --resume <id> --effort <level>` when carrying across an effort change, or starts a fresh `--effort` process when clearing). Still give each task its own tier and effort.
- Start a new group, or leave tasks ungrouped, for a separate PR, another repo, or a group too
  large for one agent's context. Size a group by the sum of its tasks' `context:` estimates against the
  ceiling, with about six S or M tasks as an upper bound. Say why in the plan.
- **Over the ceiling alone.** If a single task is estimated to use more than the `[workers] carry_max_pct` ceiling (default 40% of the window) on its own, say so in the plan and suggest a split (`tasks.py lint --plan` prints the warning). Warn only; do not block the plan or the run.
- The person may ungroup or regroup at approval.

## Gate

Every task has a gate: how the runner decides it is done. Never leave it empty.

- `cmd:<command>`: an executable check run in the task's repo (tests, typecheck). Exit 0 passes.
- `pr`: the task opens a PR and its CI checks must pass. An optional `pr.md` rule on the user's machine
  (not part of this kit, see `docs/extending-gates.md`) is then judged once. Use for most code
  tasks in repos that gate on PRs.
- `manual`: the person confirms. Use only when nothing can be checked, and say why.

A `cmd` gate must exercise the behaviour: a test run, a typecheck, a build, a script that calls the
thing. A `grep` for a string proves only that the string exists; use it only for a docs-only or
config-only task, and say so in the reason.

Prefer the narrowest command that still fails when the task is not done (one test file, not the
whole suite), unless the task is the final verification task.

A `cmd` gate checks an exit code the repo controls (its tests, build or typecheck). Do not gate on a
tool's warnings or on checks the repo cannot change. The other kinds are judged differently:

| Gate | Who decides |
|---|---|
| `cmd:<command>` | the exit code |
| `pr`, no `pr.md` rule | the PR's CI checks |
| `pr`, with a `pr.md` rule | the PR's CI checks, then an agent turn that judges the PR against the rule |
| `manual` | the person |

`python3 ../run/scripts/tasks.py gate-rule <tasks file> T<n>` says whether a `pr` task has a rule (`path` is
not `null`). The planner's result names the kind for each task, so the person approves it knowingly.

## Needs

`needs T1, T3@pr-ready, T4@merged, T5@verified`. A bare ID means `@pr-ready`: the task has passed its gate, so
its PR is open and green. `@merged` waits for a human merge, so use it only when a task truly needs
the other's code on the default branch. The run's PR watcher records the merge (`merged` on the task).

Use `@verified` when a task depends on another's live effect: it waits until that task has merged and its
`verify` has passed. The predecessor needs `verify`; `lint` rejects the edge otherwise. `@merged` never
implies `@verified`. A task that is not the last of its worker group has no PR of its own, so no merge is
recorded on it: put `@merged` or `@verified` edges on the group's last task.

For a `@pr-ready` edge across repos, the brief must say how the dependent task gets the code:
stack its branch on the other task's branch, or check that branch out. Never leave it implicit.

## The task brief

A worker may run in a different repo and works from the brief. Its start message names the spec, plan
and tasks files as a fallback, which it reads only when the brief leaves the intent open: needing them
means the brief has a gap. So the brief is the home of the task's detail and stands alone. A brief never names the spec file or the plan file and
never says "see the spec": whatever the worker needs from them is copied into `## Details` or
`## Boundaries`. For a task in a folder that is not a git repo, the Branch line is `none`.

````markdown
# T<n>: <Task title>

<One paragraph: what this task delivers and why.>

Follow the `herdr-spec-kit:build` skill. Size: <XS|S|M>.
Effort: <level>.

## Scope
- In: <files and areas>
- Out: <what not to touch>
- Branch: `<prefix>/T<first task of the group>`, from `<base branch, or an earlier group's branch>`

## Details
<Everything the worker needs: behaviour, names, decisions and their reasons, edge cases.>

## Acceptance criteria
- [ ] <specific, testable condition>

## Verification
- [ ] `<command other than the gate>`: <what passing means>

## Boundaries
- Always: <spec boundaries that apply>
- Never: <spec boundaries that apply>

## Repo rules
- <rules from AGENTS.md / CLAUDE.md that apply and that the worker's CLI will not load itself>

## Limits
- Push only the branch above, and only if the gate is `pr`.
- No `/loop`, review loops or bot-comment fixing unless this brief or your coordinator asks.
- Stop once you have reported.

## Sizing
D0 S0 V1 R0 N0 C0 → haiku:medium · advisor none
context: <n>k
override: <optional: why the card departs from the mapping>

## Gate
<cmd:<command> | pr | manual>: <why this gate proves the task is done>

## Agents
<None, or the agents this task starts and why. Each is a sub-agent of you: start it with
`hc run --parent "$HC_TERMINAL_ID"` (build skill, Ground rules), never in a tab.>

## Handoff
Write your handoff to `<absolute path>/plans/<prefix>-handoffs/T<n>.md`.
Earlier handoffs to read first: <absolute paths, or "none">.
````

## Templates

### The plan: `plans/<prefix>-plan.md`

Each fact is written once. The Tasks table is the output of
`python3 ../run/scripts/tasks.py table plans/<prefix>-tasks.md`, pasted after the tasks file and briefs
are final (paste it again after any change). The reason for a tier is the brief's sizing card; the
reason for a gate goes in the brief's `## Gate` section. The gate command is on the tasks line and in
the brief's `## Gate`.

````markdown
---
type: plan
title: <title>
status: draft
created: <YYYY-MM-DD>
spec: "[[<prefix>-spec]]"
tasks: "[[<prefix>-tasks]]"
---

# Plan: <title>

## Overview
<One paragraph.>

## Architecture decisions
- <Decision and rationale>

## Tasks
<the output of tasks.py table>

## Coverage
| Spec acceptance criterion | Task |
|---|---|
| <criterion, shortened> | T2 |

## Risks and mitigations
| Risk | Impact | Mitigation |
|---|---|---|

## Open questions
- <question needing the user>
````

### The tasks file: `plans/<prefix>-tasks.md`

````markdown
---
type: tasks
title: <title>
status: draft
created: <YYYY-MM-DD>
spec: "[[<prefix>-spec]]"
plan: "[[<prefix>-plan]]"
---

# Tasks: <title>

The runner (`run`) is the only writer of the `status`, `attempts`, `owner`, `pr`, `term` and
`started` and `head` segments. `owner` is the coordinator's terminal: it maps each task's agent to its owner.

- [ ] [[<prefix>-briefs/T1]] · T1 · worker W1 · repo ../app · tier sonnet · effort low · kind api · gate cmd:pnpm test api · status pending
- [ ] [[<prefix>-briefs/T2]] · T2 · needs T1 · worker W1 · repo ../app · tier sonnet · effort medium · advisor opus · gate pr · merge ask · status pending
- [ ] [[<prefix>-briefs/T3]] · T3 · needs T2 · repo ../web · tier haiku · effort medium · gate pr · merge never · status pending
````

#### Line grammar

- Tasks run in the order of their lines, each once its `needs` are met. `T<n>` is only a name.
  Once the file is approved, only `tasks.py reorder` changes the order or a `needs`, on the person's yes.
- `- [ ] ` then segments joined by ` · `: the link `[[<prefix>-briefs/T<n>]]`, the ID `T<n>`, then
  `<keyword> <value>` segments.
- `needs T<n>[@pr-ready|@merged|@verified], ...`; `worker W<n>` (optional); `repo <path>`; `tier haiku|sonnet|opus`;
  `effort low|medium|high|xhigh|max` (every task);
  `advisor <model>` (a model alias such as `opus`; omit for none); `kind <name>` (a free label, optional);
  `gate cmd:<command>|pr|manual` (a command may not contain ` · `);
  `verify cmd:<command>|check:<card> <args>` (optional, at most one `verify` segment per task, no ` · ` in it);
  `carry` or `clear` (optional flags, no value: force context carry-over or a fresh context at a group hand-over);
  `code on|off` (optional, Code Mode below); `merge never|ask|auto` (required on PR tasks by `lint --plan`, Merge below);
  `after_merge none|main_ci` (optional, Merge below); `status pending`.
- **Merge.** The approved line is the merge authority: `merge` says whether the run may merge the task's
  PR (`auto`), may merge it on the person's yes (`ask`), or leaves it to the person (`never`). Omitted
  means `never` when the run reads the line. The value is the person's answer to the planner's question:
  the spec or a matching profile's `## Plan` rule only shapes the proposal. Every PR task (no `worker`, or
  last of its group) carries an explicit value, and `tasks.py lint --plan` errors without one.
  The person's `pr.toml` can only tighten it. Write `after_merge main_ci` when the task is not finished
  until the merge commit's CI on the default branch passes; omitted means `none`.
- **Code Mode.** Write `code on` on a task that changes many files (about 10 or more) in the same way, a
  rename or a signature change across callers, say. Workers write files with their Write and Edit tools
  (the build skill), and on such a change Claude Code's Code Mode halved cost and wall time in the spike
  (`docs/spike-code-mode.md`). Write `code off`
  on a task that must not run in it, such as one whose single command (a build or a test suite) runs
  for more than about ten minutes. Leave it out otherwise: small tasks pay about 2.8k tokens per request
  for nothing. The segment only takes effect when the person's `[workers] code_mode` is `"task"`
  (`code on`) or `true` (`code off`).
- **Verify.** Use `verify` for a check that only makes sense after the PR is merged. `verify` alone is not a gate;
  only a `@verified` edge on it gates dependents. It runs after the merge, and a failure blocks the task
  without undoing anything. The run waits on it before it reports the plan complete. The command exits 75 when
  the check cannot be evaluated (credentials missing, environment unreachable), which records unknown.
  A `verify cmd:` asserts an expected value and exits non-zero when it is absent: exit 0 must mean "the
  expected value was observed", never "the command ran". Bad: `kubectl get pods -l app=x` (exits 0 with no
  pods). Good: `kubectl get pods -l app=x -o name | grep -q .`, or a `jq -e` assertion. That pipe exits 1
  (`fail`) when the cluster is unreachable; to record unknown instead, use
  `out=$(kubectl get pods -l app=x -o name) || exit 75; [ -n "$out" ]`.
- **Check cards.** A check card is a reusable `verify`: its steps in prose, with a script beside it.
  `verify check:<card> <args>` runs one. A `@verified` edge works as it does for `verify cmd:`, which is
  unchanged.
  - Cards live in one KB folder, `~/.config/herdr-spec-kit/kb/` unless `[kb] dir` is set. A card is
    `<kb>/checks/<name>.md` with its script beside it. `<kb>/history.jsonl` logs every card run.
  - Card keys: `type: check`, `status: draft|approved|retired`, `tags`, `repos`, `paths`, `when`, `run`,
    `params`, `merge_advice: never|ask|auto`, `sha256` (set on approval). Use flat keys only. Do not add inline
    `#` comments: the kit's frontmatter reader keeps a comment as part of the value.
  - `profiles.py checks --repo <repo> --paths <a,b>` lists the approved cards that fit a change.
  - `verify check:<card> <args>`: args split like a shell (`shlex`), no ` · `, as many as the card's `params`.
    `tasks.py lint` errors on a missing card or a wrong count. A draft or retired card warns while the tasks
    file is a draft and errors once it is approved.
  - **Script contract.** The card's `params` arrive as positional arguments. Print one line per step:
    `STEP <n> <name>: pass|fail|unknown <observed>`. Exit 0 (pass), 1 (fail) or 75 (cannot evaluate).
    `HSK_VERIFY_PHASE` is `before` or `after`. On `before`, make one pass with no polling or waiting.
    Print names, labels and counts, never values read from a secret. Give the script a shebang and make it
    executable.
  - `tasks.py verify` refuses a card (exit 5, `"result": "refused"`) that is missing or not approved, whose
    script's sha256 changed since approval, or that fails the card lint, including `[kb] deny`. It also
    refuses a wrong arg count or a script that is not executable. It logs each run to the history and prints
    only the `STEP` lines.
  - `profiles.py checks approve <card>` approves a card, and again after any script edit. Only the person's
    yes that names the card leads to it.
  - The `[kb] deny` lint is a heuristic, not a guarantee.
  - `trial pass|fail|unknown` is a runner key. Never write it in a plan. The watcher (`hsk watch`) writes it
    the first time a `verify check:` task's PR is `ready`, from
    `tasks.py verify <file> T<n> --phase before --timeout 300`. `fail` is the good result: the check does not
    pass before the change. `pass` ("check passes before the change, proves nothing") and `unknown` ("cannot
    evaluate", or a refusal) lower the run's `effective_merge` to `ask`. A `verify cmd:` task has no trial.
  - `effective_merge` is the strictest of the line's `merge`, `pr.toml`, the card's `merge_advice` and the
    trial cap. A missing card caps at `ask`.
- The runner adds `status`, `attempts`, `owner`, `pr`, `term`, `started`, `head`, `verified`, `trial`, `merged`
  (when the PR merged) and `merge_sha` (its merge commit), and ticks the box.
  Each agent is a sub-agent of the coordinator (`hc run --parent`), so the trail runs
  coordinator, then task agent, then any agent that task starts (see build's ground rules).

The runner reads and writes these lines only through `tasks.py`; `tasks.py lint` is the check.
