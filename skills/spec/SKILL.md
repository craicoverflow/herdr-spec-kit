---
name: spec
description: Front door of the spec-kit workflow. Interviews the person until the real intent is clear, then writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Dispatches one spec agent that first asks how deep to go, then asks one question at a time or in rounds, its questions and the answers relayed by you word for word. Use when an ask is vague ("build me X"), when the user says "interview me" or "grill me", when the user asks for a spec or PRD, before any spec, plan or code exists, or when specs/.drafts/ holds a dispatch file after a /clear.
---

# spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and
how we know it is done. Skip for one-line fixes and unambiguous changes.

Run only with a live person. In a non-interactive run, say the ask is underspecified and stop.

## Who does what

You are the coordinator for this skill. **Read `../run/protocol.md` in full first** (paths are relative to this
file): the relay rules, how to start the agent, wait for it and send it the person's words. Its values here:
`<role>` is `spec`, `<run>` is the short name (step 2), `<drafts>` is `specs/.drafts`, and "the agent" is the
**spec agent**.

The spec agent, in its own tab in your Herdr space (or an `hc` child when `[layout] agent_tabs` is `false`),
follows `agent.md`. It interviews the person through you, to find what they want and not what they think they
should want. Then it writes the spec, has it reviewed and fixes blockers. You never interview, never write the
spec body and never read the review output, whatever model you are.

**Outside Herdr** (no `$HC_TERMINAL_ID`) there is no agent to relay through: you are the spec agent.
Pick the short name (step 2) and follow `agent.md` yourself, asking the person directly, with no
`hsk` or `hc` parts. Show the result and get the explicit yes as in steps 6 and 7, then set
`status: approved` in the spec's frontmatter yourself. Run directly in whatever agent and model you
are using, with no override or model switch needed.

## Steps

1. **Take the request** in the person's own words, with anything they added. Ask no questions of your own,
   except the start question: the spec agent asks the rest.
2. **Pick a short name**: a few lowercase kebab-case words, at most 20 characters of `a-z`, `0-9`
   and `-`, such as `clean-home-guides`. It names the agent and its files in `specs/.drafts/`.
3. **Write the brief** to `specs/.drafts/<short-name>-brief.md` with your Write tool:
   `Short name: <short-name>`; the person's request, unedited; the repos and files they named
   (absolute paths). Nothing of your own, except the `Overrides:` line when the person gave one.
   The spec agent's first question is the interview's depth. It recommends `[spec] depth`, else the effort set
   for the agent. The person picks the depth there, and that does not change the agent's effort.
4. **Start the spec agent** as the protocol says. Judge the size from the person's request. Then wait for its
   events: `ask` comes first, and `done` goes to step 6.
5. **Sending the person's words**: as the protocol says, for every answer and every revision.
6. **Show the result** (`text`), as the relay rules say, and add one line: approve the spec at its
   path, or say what to change. When the result ends with `Small spec: yes`, also offer: or plan it first and
   approve the spec and the plan together. To revise, send the person's words as in step 5. Keep the agent until
   approval. If the person asks to stop, `hsk agent end <dispatch>`.
7. **Approve.** On the person's explicit yes: `hsk approve spec <spec path> --dispatch <dispatch>`.
   It sets `status: approved` (the only edit to the spec), ends the agent, deletes its draft files
   and freezes the phase's cost.
   When the person chose to approve it with its plan, add `--with-plan`: the same, but the spec stays `draft`
   until that yes. `hsk` refuses a spec with more than three acceptance criteria: ask for its own approval.
8. **Next step.** Tell the person: "Type `/clear`, then run `/herdr-spec-kit:plan`." The spec relay
   is dead weight in the next phase, and every file the next skill needs is on disk.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the person before renaming a spec that already
has dispatched tasks.

## Red flags

The protocol's, and:

- Asking the person to approve before the agent has reviewed the spec and fixed its blockers.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
