---
name: plan
description: Turns an approved spec into a thin plan, a tasks file and one stand-alone brief per task, each with a repo, a model tier and a gate, then has all but the simplest plans reviewed. Use when specs/<name>-spec.md is approved and the work needs slicing. Dispatches one planner agent in Herdr (default Sonnet at high), which writes the plan and starts the reviewer; run does the building.
---

# plan

Reads one spec, slices the work vertically, and chooses a repo, a model tier and a gate for each
task. It writes three things: a thin plan, the tasks file and a brief per task. The briefs carry
the task detail; the plan only indexes it. A fresh reviewer then checks the plan and, on its first
round only, whether each task's sizing card states the right facts; a simple lint-clean plan (see
`planner.md`) gets no review. The person reviews the tier and
gate columns and approves, then runs `run`.

## Who does what

You are the coordinator, and the one place the person talks: stay thin. You dispatch, relay and
approve. Any agent and model you are currently using (Claude, Antigravity, Codex, etc.) can act as
coordinator without matching `[coordinator]` in config or asking for an override; if your current
session is heavy for relaying (such as Opus, Sonnet, or high effort), warn once in a single line
and proceed immediately without stopping. A **planner agent**, in its own tab in your Herdr space (or an `hc` child when
`[layout] agent_tabs` is `false`), follows `<skill dir>/planner.md` and the rules in
`<skill dir>/reference.md`. It writes the plan, the tasks file and the briefs, has them reviewed and
fixes blockers. You never write the plan body and never read the planner's review or transcript.
(`<skill dir>` is the folder that holds this SKILL.md; `hsk` below is
`python3 <skill dir>/../run/scripts/hsk.py`. It reads the config itself and prints one line of JSON;
a non-zero exit prints one line on stderr: tell the person and stop.)

**Relay rules:**

- Show the planner's result or question (the `text` field) **unedited**, with no summary and no
  paraphrase. You may add one line saying what you need from the person.
- Send the person's reply **unedited** (step 5).
- Never answer the planner's question yourself, even an easy one. Never send the person to its
  tab: they answer only you.
- Approval stays with you: approve only on the person's explicit yes.

**Outside Herdr** (no `$HC_TERMINAL_ID`): you are the planner. Follow `planner.md` yourself with no
`hsk` or `hc` parts, then show the result and set `status: approved` on the person's explicit yes.
Run directly in whatever agent and model you are using, with no override or model switch needed.

## When to use

- `specs/<name>-spec.md` exists, is `status: approved`, and the work needs breaking into tasks.
- A task feels too big to start.

Not for a one-file change with obvious scope. No spec yet: use `spec` first.

## Where files live

The spec folder is where you run. It holds `specs/` and `plans/` and need not be a git repo. Spec,
plan, tasks and briefs stay there; never commit them to a code repo. The prefix is the spec's file
name without `-spec.md`; never rename it.

```text
specs/<prefix>-spec.md
plans/<prefix>-plan.md
plans/<prefix>-tasks.md
plans/<prefix>-briefs/T1.md, T2.md, ...
plans/<prefix>-handoffs/          (created by tasks.py when a task starts, filled by workers)
```

## Steps

1. **Check the spec.** It must exist at `specs/<prefix>-spec.md` with `status: approved`. If not,
   stop and send the person to `spec`.
2. **Check for an existing plan.** If `plans/<prefix>-plan.md` or `plans/<prefix>-tasks.md` already
   exists, ask the person before overwriting either. **Exception:** if the plan is `approved` and the
   tasks file is still `draft`, do not plan again: run
   `python3 <skill dir>/../run/scripts/tasks.py lint plans/<prefix>-tasks.md`, show the tasks lines,
   ask, and on an explicit yes set `status: approved` on the tasks file. Then go to step 7. Before
   you set it, do the card review in step 7. Do not set it while `tasks.py lint` reports a missing,
   draft or retired card.
3. **Write the brief** to `plans/.drafts/<prefix>-brief.md` with your Write tool: the absolute spec
   path, the prefix, and the repos the spec touches (absolute paths, from the spec). Nothing else,
   with one exception: when the person gave an override, add the line `Overrides: <string>` as the
   **last** line. Otherwise write no such line.
   - The string is `key=value` pairs separated by spaces. `effort=<e>` sets the effort of the spec,
     planner and idea agents. `<role>=<value>` sets one role: `spec`, `planner` or `idea`.
   - A value is an effort (`low`, `medium`, `high`, `xhigh`, `max`), a model, or `<model>:<effort>`.
     A per-role pair beats `effort=`.
   - Examples: `effort=low`; `planner=sonnet:low spec=low`; `effort=low spec=opus`.
   - The person gives it with the skill call (`/herdr-spec-kit:plan effort=low`) or in plain words
     ("keep this cheap, low effort"). Turn plain words into the syntax.
   - An override given at spec time is stored in the spec document, and `hsk` reads it from there.
     Copy nothing and ask the person to repeat nothing. A line in this brief beats it.
4. **Start the planner** in four moves: resolve, judge, ask, start. Nothing starts before the person's answer.
   - **Resolve.** Run `hsk agent start --role planner --run <prefix> --brief <absolute brief path> --dry-run`. It
     prints `{"event":"dry_run","role","program","model","effort"}` and starts nothing: the model and effort the
     real start would use, after the config, the spec's `overrides:` and the brief's `Overrides:` line. Show only these values, never ones from
     memory or from the config file. An invalid string makes it exit non-zero with the reason: tell the
     person, as for any failure. An override that names a model on another CLI (a
     Gemini model through `agy`, say) needs `[planner] argv` for that CLI: if it is not set, offer to set it with
     `config` first.
   - **Judge the size** (small or not) from the approved spec. Small means all of: one repo; one concern; no open design
     choice, new dependency, data migration or security question that you can see. In doubt, it is not small.
     The judgment is yours; `hsk` does not make it.
   - **Ask, every time.** Before every start of this agent, ask once with `AskUserQuestion`, naming the planner
     and the resolved model and effort. Ask even when the default looks right and even when the person gave an
     override. The pick applies to that one start.
     - **The cheaper pair** is `sonnet:medium`, never a pair you make up. Offer it only when the resolved pair
       costs more (model first, then effort). Match on the `model` the dry run prints: it is an Opus, Fable,
       Sonnet or Haiku model when its name contains that word, so `opus` and `claude-opus-5-5` are one row.

       | Resolved pair | Cheaper pair offered |
       |---|---|
       | An Opus or Fable model, any effort | yes |
       | A Sonnet model at `high`, `xhigh` or `max` | yes |
       | A Sonnet model at `low` or `medium`, or a Haiku model | no |
       | Any other model, or a `program` other than `claude` | no |

     - **Options, in order:**

       | Case | First option | Second option |
       |---|---|---|
       | Cheaper pair offered, job looks small | `sonnet:medium (Recommended)`, with a one-line reason | the resolved pair |
       | Cheaper pair offered, job does not look small | the resolved pair | `sonnet:medium`, with no recommendation |
       | No cheaper pair | the resolved pair | `Don't start yet` |

       The resolved pair's option says where it stands: "your config default", or "your override" when the
       person gave one (the spec's `overrides:` and the brief's `Overrides:` line). The person can decline in every case: by dismissing the
       question, or by saying so in "Other" (`AskUserQuestion` adds it).
     - **Reading "Other":** the override syntax: an effort (`low`), a model (`haiku`) or `<model>:<effort>`
       (`haiku:low`). A part left out keeps its resolved value. Turn plain words ("use opus, low effort") into
       that syntax. If the reply names neither a model nor an effort and does not pick an option or decline, ask
       again. An answer that comes to the resolved pair is a kept pair.
     - **Without the `AskUserQuestion` tool,** ask the same question and options as a plain numbered list, and end
       your turn to wait for the reply.
   - **Start on the answer:** `hsk agent start --role planner --run <prefix> --brief <absolute brief path>`, plus:
     - A **changed pair**: both `--model` and `--effort`. The part the person left out carries its resolved value
       (`low` on `opus:medium` starts with `--model opus --effort low`).
     - A **kept pair**: neither flag. The start resolves to the same values, and a planner on another CLI
       (`[planner] argv`) keeps its command as configured.
     - Write the pick nowhere: not the config, the brief or the spec. The brief's `Overrides:` line stays the
       person's words (a spec agent copies it into the spec's frontmatter, where a pick would carry over).
     - After a pick, your next step is the start command: no second question and no comment on the choice.
     - On `Don't start yet`, a dismissed question or a refusal in "Other", start nothing. Say the brief is kept
       and ask nothing more until the person speaks.
     - A start that fails and is retried reuses the answer while you still have it in context.
   - `AskUserQuestion` is for this question only. The agent's question or result is still relayed unedited.

   The start prints `dispatch` (the dispatch file, how you recover after a `/clear`). Then start
   `hsk agent wait <dispatch>` with your Bash tool's background option and end your turn. It wakes you once, with
   one `event`:
   - `done`: go to step 6.
   - `ask` or `blocked`: show `text` unedited, and send the person's reply (step 5).
   - `dialog`: show `msg` and the last lines of `screen`. Never answer it. `exited`, `silent` or
     `timeout`: tell the person.
5. **Sending the person's words.** Write them, exactly as they gave them, to
   `plans/.drafts/<prefix>-reply.md` with your Write tool, then run in the background
   `hsk agent reply <dispatch> --wait < plans/.drafts/<prefix>-reply.md`.
6. **Relay to the person.** Show the result (`text`), as the relay rules say. It holds the task
   count, the worker groups, the tier and gate kind per task (who decides it: an exit code, CI checks, an
   agent judging `pr.md`, or the person), the lint and review results and the
   untrusted repos. Add one line: check each task's worker, tier and gate kind, run `claude` once in each
   untrusted repo and accept the prompt before `run`, and approve the plan and the tasks file, the
   plan only, or say what to change. To revise, send the person's words as in step 5. "Looks fine"
   about one part is not approval of the whole; ask once more if unsure.
   If the tasks file names a draft check card, say that each card needs its own yes (step 7).
7. **Approve.** On an explicit yes: `hsk approve plan plans/<prefix>-plan.md --dispatch <dispatch>`,
   with `--tasks` when the yes covers the tasks file too. It sets `status: approved` (the only edit to
   those files), ends the planner, deletes its draft files and freezes the phase's cost.
   With `--tasks`, do the card review first. `hsk` refuses while a named card is not approved.

   **Card review.** A task's `verify check:<name>` names a check card. List each draft card the tasks
   file names. For each, run `python3 <skill dir>/../review/scripts/profiles.py checks lint <name>`.
   Show the person the card's steps (its body) and its whole script. A card that fails the lint cannot
   be approved: say why. On a yes that names the card, run `profiles.py checks approve <name>`. A
   general "approve the plan" is not a yes for a card.
   - A declined card: send the person's words to the planner as a revision (step 5). The planner drops
     the `verify check:` segment, or replaces it with another card or a `verify cmd:`.
   - A script edited after approval needs `profiles.py checks approve <name>` again. Show the new
     script first. Run it only on a yes that names the card. Until then `verify` refuses that card.
8. **Next step.** Tell the person that the untrusted repos (if any) must be trusted first, and that
   they can run `run` right here (after `/clear` if available), or optionally in a lean Claude
   session started with the line `hsk coordinator` prints (run `hsk coordinator` and include its line
   unedited): the run coordinator only runs commands and relays.

**After a `/clear`:** for `plans/.drafts/<prefix>-dispatch.md`, `hsk agent wait <dispatch>` returns
the planner's pending event at once, or waits for it. With no dispatch file (a failed start writes none), the agent never started: this is a new start, so ask the step 4 question again. With one, resume and do not ask.

## Red flags

- Setting `status: approved` without an explicit yes.
- Approving a card without a yes that names it.
- Summing up, paraphrasing or trimming the planner's result, or the person's reply.
- Answering the planner's question yourself, or sending the person to its tab.
- Writing the plan body, or reading the planner's review or transcript.
- Starting an agent other than the planner. Planning never dispatches a task.
- Creating a Herdr space (`space.new`), or answering a planner's dialog.
- Pushing back on the person's model choice for the planner.
- Starting the planner before the person answers the step 4 question, or using `AskUserQuestion` for anything else.
