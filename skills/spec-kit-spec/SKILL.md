---
name: spec-kit-spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Use when the intent is clear and no spec exists, when spec-kit-interview hands off, or when the user asks for a spec or PRD.
---

# spec-kit-spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and how we know it is done.

Skip for one-line fixes and unambiguous changes.

## Steps

1. **Confirm the intent.** If the user's intent is still vague, run `spec-kit-interview` first.
2. **Get the Jira ID.** Take it from context: the branch name, a commit prefix, or the user's message. If none, ask: "Is there a Jira ID for this?" If the user says there is none, drop the prefix. Never guess one.
3. **Pick the name.** `<JIRA-ID>-<brief-description>`, lowercase kebab-case for the description, e.g. `HS2-18-clean-home-guides`. Without a Jira ID, just `<brief-description>`. The same name is used for the plan and tasks files.
4. **List your assumptions** (stack, platform, existing code you rely on). Ask the user to correct them before you write.
5. **Write the spec** to `specs/<name>-spec.md` at the project root (create `specs/` if needed), from `template.md` in this skill's folder (next to this SKILL.md). Fill every section; delete none.
   - Turn vague asks into testable acceptance criteria ("faster" becomes a number).
   - Give commands as full commands with flags.
   - Include `## Boundaries` (Always, Ask first, Never) and `## Out of scope`.
   - Record each non-obvious choice as a numbered decision with its reason.
6. **Set the frontmatter**:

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
7. **Review the spec.** Run `spec-kit-review` on it in a fresh context: a subagent where your CLI has one, otherwise ask the user to run it in a new session. Use the strongest model at `high` effort. It returns blockers and suggestions and never edits the spec. Fix every blocker yourself, then run the review again until none is left. Show the user what you fixed and any suggestions you left.
8. **Ask the user to approve** the file. Revise until they approve. Then set `status: approved`.
9. **Next step.** Tell the user the next skill is `spec-kit-plan`.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename prefix identical across spec, plan and tasks. Ask the user before renaming a spec that already has dispatched tasks.

## Red flags

- Writing the spec outside `specs/` or without the `-spec.md` suffix.
- A guessed Jira ID.
- Acceptance criteria that cannot be checked.
- Missing `Out of scope`.
- A plan or tasks link whose name differs from the spec's prefix.
- Asking the user to approve before `spec-kit-review` has run and its blockers are fixed.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
