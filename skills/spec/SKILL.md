---
name: spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Dispatches one spec agent that first interviews the user, its questions and their answers relayed by you word for word. Use when no spec exists, when interview hands off, when the user asks for a spec or PRD, or when specs/.drafts/ holds a dispatch file after a /clear.
---

# spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and
how we know it is done. Skip for one-line fixes and unambiguous changes.

## Who does what

You are the coordinator for this skill, and the one place the person talks: stay thin. You
dispatch, relay and approve. A **spec agent**, in its own tab in your Herdr space (or an `hc` child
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
`status: approved` in the spec's frontmatter yourself. On Haiku, first ask the person to switch model
(`/model opus`): the interview and the draft need judgment.

## Steps

1. **Take the request** in the person's own words, as `interview` passed it on or as they asked,
   with anything they added. Ask no questions of your own: the spec agent asks.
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
4. **Start the agent:** `hsk agent start --role spec --run <short-name> --brief <absolute brief path>`.
   Add no model or effort flag for a person's override, and do not push back on it: `hsk` reads the
   brief's line itself, and `[spec]` in the config decides the rest. An invalid string makes this
   command exit non-zero with the reason: tell the person, as for any failure. It prints `dispatch` (the dispatch
   file, how you recover after a `/clear`). Then start `hsk agent wait <dispatch>` with your Bash
   tool's background option and end your turn. It wakes you once, with one `event`:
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
returns the agent's pending event at once, or waits for it.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the person before renaming a spec that already
has dispatched tasks.

## Red flags

- Summing up, paraphrasing or trimming the agent's question or result, or the person's reply.
- Answering the agent's question yourself, or asking the person questions of your own.
- Sending the person to the agent's tab to answer it.
- Asking the person to approve before the agent has reviewed the spec and fixed its blockers.
- Writing the spec body, or reading the agent's transcript or the review files.
- Pushing back on the person's model choice.
- Creating a Herdr space (`space.new`), or answering a dialog.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
