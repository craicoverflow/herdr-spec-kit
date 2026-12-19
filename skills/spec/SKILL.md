---
name: spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Dispatches one spec agent that first interviews the user, its questions and their answers relayed by you word for word. Use when no spec exists, when interview hands off, when the user asks for a spec or PRD, or when specs/.drafts/ holds a dispatch file after a /clear.
---

# spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and
how we know it is done. Skip for one-line fixes and unambiguous changes.

## Who does what

You are the coordinator for this skill, and the one place the person talks: stay thin. You
dispatch, relay and approve. Any agent and model you are currently using (Claude, Antigravity,
Codex, etc.) can act as coordinator without matching `[coordinator]` in config or asking for an
override; if your current session is heavy for relaying (such as Opus, Sonnet, or high effort),
warn once in a single line and proceed immediately without stopping. A **spec agent**, in its own tab in your Herdr space (or an `hc` child
when `[layout] agent_tabs` is `false`), follows `<skill dir>/agent.md`. It interviews the person
through you, writes the spec, has it reviewed and fixes blockers. You never interview, never write
the spec body and never read the review output, whatever model you are. (`<skill dir>` is the folder
that holds this SKILL.md; `hsk` below is `python3 <skill dir>/../run/scripts/hsk.py`. It reads the
config itself and prints one line of JSON; a non-zero exit prints one line on stderr: tell the
person and stop.)

**Relay rules:**

- Show each question or result of the agent's **unedited**: the `text` field as it is, with no
  summary and no paraphrase. You may add one line saying what you need from the person.
- Send the person's reply **unedited** (step 5).
- Never answer the agent's question yourself, even an easy one. Never send the person to its tab:
  they answer only you.
- Approval stays with you: approve only on the person's explicit yes.

**Outside Herdr** (no `$HC_TERMINAL_ID`) there is no agent to relay through: you are the spec agent.
Pick the short name (step 2) and follow `agent.md` yourself, asking the person directly, with no
`hsk` or `hc` parts. Show the result and get the explicit yes as in steps 6 and 7, then set
`status: approved` in the spec's frontmatter yourself. Run directly in whatever agent and model you
are using, with no override or model switch needed.

## Steps

1. **Take the request** in the person's own words, as `interview` passed it on or as they asked,
   with anything they added. Ask no questions of your own, except the model and effort question in step 4:
   the spec agent asks the rest.
2. **Pick a short name**: a few lowercase kebab-case words, at most 20 characters of `a-z`, `0-9`
   and `-`, such as `clean-home-guides`. It names the agent and its files in `specs/.drafts/`.
3. **Write the brief** to `specs/.drafts/<short-name>-brief.md` with your Write tool:
   `Short name: <short-name>`; the person's request, unedited; the repos and files they named
   (absolute paths). Nothing of your own, with one exception:
   when the person gave an override, add the line `Overrides: <string>` as the **last** line, after
   their request. Otherwise write no such line.
   - The string is `key=value` pairs separated by spaces. `effort=<e>` sets the effort of the spec,
     planner and idea agents. `<role>=<value>` sets one role: `spec`, `planner` or `idea`.
   - A value is an effort (`low`, `medium`, `high`, `xhigh`, `max`), a model, or `<model>:<effort>`.
     A per-role pair beats `effort=`.
   - Examples: `effort=low`; `planner=sonnet:low spec=low`; `effort=low spec=opus`.
   - The person gives it with the skill call (`/herdr-spec-kit:spec effort=low`) or in plain words
     ("keep this cheap, low effort"). Turn plain words into the syntax.
   - The spec agent's effort is also the recommended answer to its first question, how deep to
     interview. The person picks the level there. The agent's thinking effort stays at its launch value.
4. **Start the spec agent** in four moves: resolve, judge, ask, start. Nothing starts before the person's answer.
   - **Resolve.** Run `hsk agent start --role spec --run <short-name> --brief <absolute brief path> --dry-run`. It
     prints `{"event":"dry_run","role","program","model","effort"}` and starts nothing: the model and effort the
     real start would use, after the config, the brief's `Overrides:` line. Show only these values, never ones from
     memory or from the config file. An invalid string makes it exit non-zero with the reason: tell the
     person, as for any failure.
   - **Judge the size** (small or not) from the person's request. Small means all of: one repo; one concern; no open design
     choice, new dependency, data migration or security question that you can see. In doubt, it is not small.
     The judgment is yours; `hsk` does not make it.
   - **Ask, every time.** Before every start of this agent, ask once with `AskUserQuestion`, naming the spec agent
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
       person gave one (the brief's `Overrides:` line). The person can decline in every case: by dismissing the
       question, or by saying so in "Other" (`AskUserQuestion` adds it).
     - **Reading "Other":** the override syntax: an effort (`low`), a model (`haiku`) or `<model>:<effort>`
       (`haiku:low`). A part left out keeps its resolved value. Turn plain words ("use opus, low effort") into
       that syntax. If the reply names neither a model nor an effort and does not pick an option or decline, ask
       again. An answer that comes to the resolved pair is a kept pair.
     - **Without the `AskUserQuestion` tool,** ask the same question and options as a plain numbered list, and end
       your turn to wait for the reply.
   - **Start on the answer:** `hsk agent start --role spec --run <short-name> --brief <absolute brief path>`, plus:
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
   - `ask`: show `text` as the relay rules say. Start no wait: the person sets the pace.
   - `done`: go to step 6.
   - `blocked`: show `text` unedited and send the person's reply as below.
   - `dialog`: show `msg` and the last lines of `screen`. Never answer it. `exited`, `silent` or
     `timeout`: tell the person.
5. **Sending the person's words.** Write them, exactly as they gave them, to
   `specs/.drafts/<short-name>-reply.md` with your Write tool, then run in the background
   `hsk agent reply <dispatch> --wait < specs/.drafts/<short-name>-reply.md`. It sends the words
   (quotes, `$`, backticks and line breaks as they are) and waits for the next event, as in step 4.
6. **Show the result** (`text`), as the relay rules say, and add one line: approve the spec at its
   path, or say what to change. To revise, send the person's words as in step 5. Keep the agent until
   approval. If the person asks to stop, `hsk agent end <dispatch>`.
7. **Approve.** On the person's explicit yes: `hsk approve spec <spec path> --dispatch <dispatch>`.
   It sets `status: approved` (the only edit to the spec), ends the agent, deletes its draft files
   and freezes the phase's cost.
8. **Next step.** Tell the person: "Type `/clear`, then run `/herdr-spec-kit:plan`." The spec relay
   is dead weight in the next phase, and every file the next skill needs is on disk.

**After a `/clear`:** look for `specs/.drafts/*-dispatch.md`. For each, `hsk agent wait <dispatch>`
returns the agent's pending event at once, or waits for it. With no dispatch file (a failed start writes none), the agent never started: this is a new start, so ask the step 4 question again. With one, resume and do not ask.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the person before renaming a spec that already
has dispatched tasks.

## Red flags

- Summing up, paraphrasing or trimming the agent's question or result, or the person's reply.
- Answering the agent's question yourself, or asking the person questions of your own (the step 4 question is the one exception).
- Sending the person to the agent's tab to answer it.
- Asking the person to approve before the agent has reviewed the spec and fixed its blockers.
- Writing the spec body, or reading the agent's transcript or the review files.
- Pushing back on the person's model choice.
- Starting the agent before the person answers the step 4 question, or using `AskUserQuestion` for anything else.
- Creating a Herdr space (`space.new`), or answering a dialog.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
