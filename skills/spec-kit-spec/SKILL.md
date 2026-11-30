---
name: spec-kit-spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Use when the intent is clear and no spec exists, when spec-kit-interview hands off, or when the user asks for a spec or PRD.
---

# spec-kit-spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and how we know it is done.

Skip for one-line fixes and unambiguous changes.

## Who does what

You are the coordinator for this skill: stay thin. You talk to the user, decide, dispatch and relay.
A **drafter agent**, in its own ephemeral Herdr space, writes the spec, sets the frontmatter,
reviews it and fixes blockers. You never write the spec body and never read the review output.

## Steps

1. **Confirm the intent.** If the user's intent is still vague, run `spec-kit-interview` first.
2. **Get the Jira ID.** Take it from context: the branch name, a commit prefix, or the user's message. If none, ask: "Is there a Jira ID for this?" If the user says there is none, drop the prefix. Never guess one.
3. **Pick the name.** `<JIRA-ID>-<brief-description>`, lowercase kebab-case for the description, e.g. `HS2-18-clean-home-guides`. Without a Jira ID, just `<brief-description>`. The same name is used for the plan and tasks files.
4. **List your assumptions** (stack, platform, existing code you rely on). Ask the user to correct them before you dispatch.
5. **Write the drafting brief** to `specs/.drafts/<name>-brief.md` with your Write tool: the confirmed restate, the name and Jira ID, the corrected assumptions, decisions already made (with reasons), and any repo paths or files to read. Nothing else.
6. **Choose the drafter's model and effort.** If the user named them ("use opus xhigh for this
   spec"), use exactly that, with no pushback. It overrides the table and the limits below. Otherwise
   choose from the description of the spec, not from a default:

   | Spec | Model | Effort |
   |---|---|---|
   | Small, well understood: one behaviour, docs, config | `sonnet` | `medium` |
   | Normal feature, a few modules | `sonnet` | `high` |
   | Cross-cutting, unclear or risky: migrations, concurrency, new architecture, several repos | `opus` | `medium` |

   When the call is close, go up one row. Left to your own judgment, never `haiku` (the spec is the source of truth) and never `xhigh` or `max`: those only on the user's say-so.
7. **Dispatch the drafter** in an ephemeral space (needs Herdr Core and `herdr-app`, as in `spec-kit-run`):

   ```sh
   herdr-app do space.new --name spec-<short-name> --folder <spec folder> --focus false \
     --argv '["claude","--model","<model>","--effort","<effort>"]' \
     --task "Follow the spec-kit-spec drafter instructions. Read <absolute brief path>."
   ```

   Record the reply's `terminal` and `space`. If you are not in Herdr, draft it yourself with the
   drafter steps below, in a fresh subagent where your CLI has one.
8. **Wait.** `hc wait <terminal> --json --timeout 180` as a background command, looped as in
   `spec-kit-run` (`reason: "message"` is not a finish; never answer a dialog or press `esc`). On
   `done`, read **only** `specs/.drafts/<name>-result.md`. Do not read the transcript.
9. **Relay to the user.** Show the result: the spec path, what the review found and fixed, and any
   suggestions left. Ask them to approve the file. To revise, `hc send <terminal>` the user's
   feedback to the same drafter and go back to step 8. Keep the space open until approval.
10. **Approve.** Set `status: approved` in the spec's frontmatter (the only edit you make to it),
    close the space (`herdr-app do space.close --id <space> --confirmed true`, then `hc rm <terminal>`
    if listed), and delete `specs/.drafts/`.
11. **Next step.** Tell the user the next skill is `spec-kit-plan`.

## Drafter steps

The drafter reads only its brief and the files the brief names. It does not talk to the user.

1. **Write the spec** to `specs/<name>-spec.md` (create `specs/` if needed), from `template.md` in this skill's folder (next to this SKILL.md). Fill every section; delete none.
   - Turn vague asks into testable acceptance criteria ("faster" becomes a number).
   - Give commands as full commands with flags.
   - Include `## Boundaries` (Always, Ask first, Never) and `## Out of scope`.
   - Record each non-obvious choice as a numbered decision with its reason.
2. **Set the frontmatter**:

   ```yaml
   ---
   type: spec
   jira: HS2-18        # empty if none
   title: Clean home guides
   status: draft
   created: 2026-11-29 # today
   plan: "[[HS2-18-clean-home-guides-plan]]"
   tasks: "[[HS2-18-clean-home-guides-tasks]]"
   ---
   ```

   The `plan` and `tasks` links name files that do not exist yet. `spec-kit-plan` creates them in `plans/` with the same prefix. Keep the quotes: bare `[[...]]` is invalid YAML.
3. **Review the spec.** Run `spec-kit-review` on it in a fresh subagent on the strongest model at `high` effort. It returns blockers and suggestions and never edits the spec. Fix every blocker, then review again until none is left.
4. **Write `specs/.drafts/<name>-result.md`**, at most 15 lines: the spec path, the blockers fixed, the suggestions left, and open questions for the user. Then stop. On later feedback from the coordinator, revise the spec, review again, and rewrite the result.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename prefix identical across spec, plan and tasks. Ask the user before renaming a spec that already has dispatched tasks.

## Red flags

- Writing the spec outside `specs/` or without the `-spec.md` suffix.
- A guessed Jira ID.
- Acceptance criteria that cannot be checked.
- Missing `Out of scope`.
- A plan or tasks link whose name differs from the spec's prefix.
- Asking the user to approve before the drafter has reviewed the spec and fixed its blockers.
- The coordinator writing the spec body, or reading the drafter's transcript or the review output.
- A default model and effort picked without looking at what the spec is about.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
