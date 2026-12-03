---
name: spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Use when the intent is clear and no spec exists, when interview hands off, or when the user asks for a spec or PRD.
---

# spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and
how we know it is done.

Skip for one-line fixes and unambiguous changes.

## Who does what

You are the coordinator for this skill: stay thin. You talk to the user, decide, dispatch and relay.
A **drafter agent**, in its own tab in your Herdr space, follows `<skill dir>/drafter.md`: it writes
the spec, starts its own reviewer, fixes blockers, and messages you when it is done. You never
write the spec body and never read the review output. This holds whatever model you are: never read
code or research the answer yourself. (`<skill dir>` is the folder that holds this
SKILL.md.)

Agents talk with `hc send <address> "<text>"`. Every address is a terminal ID such as `t7`, and your
own is `$HC_TERMINAL_ID`. Read `<skill dir>/../run/hc-wait.md` once before you dispatch: it holds
the wait, dialog and close rules.

## Steps

1. **Confirm the intent.** If the user's intent is still vague, run `interview` first.
2. **Get the Jira ID.** Take it from context: the branch name, a commit prefix, or the user's
   message. If none, ask: "Is there a Jira ID for this?" If the user says there is none, drop the
   prefix. Never guess one.
3. **Pick the name.** `<JIRA-ID>-<brief-description>`, lowercase kebab-case for the description,
   e.g. `HS2-18-clean-home-guides`. Without a Jira ID, just `<brief-description>`. The same name is
   used for the plan and tasks files.
4. **Leave assumptions to the drafter.** Do not read code to form them. Pass on the ones the user
   or the interview stated; the drafter lists the rest in its result for the user to correct.
5. **Write the drafting brief** to `specs/.drafts/<name>-brief.md` with your Write tool: the
   confirmed restate, the name and Jira ID, the stated assumptions, decisions already made (with
   reasons), any repo paths or files to read, and `Coordinator: <your $HC_TERMINAL_ID>` (omit it
   outside Herdr). Step 6 adds the model and effort. Nothing else.
6. **Choose the drafter's model and effort.** If the user already named both ("use opus xhigh for
   this spec"), use exactly that, with no pushback, and skip the question. Otherwise pick the row
   from the description of the spec, not from a default:

   | Spec | Model | Effort |
   |---|---|---|
   | Small, well understood: one behaviour, docs, config | `sonnet` | `medium` |
   | Normal feature, a few modules | `sonnet` | `high` |
   | Cross-cutting, unclear or risky: migrations, concurrency, new architecture, several repos | `opus` | `medium` |

   When the call is close, stay on the lower row. Your pick is never `haiku` (the spec is the source of
   truth) and never `xhigh` or `max`. Then ask the user one multiple-choice question before
   dispatch (`AskUserQuestion` in Claude Code; a numbered list elsewhere):
   - option 1: your pick, labelled with its model and effort and "(Recommended)", with the row's
     reason;
   - the other two rows, each with a one-line note on cost and fit;
   - free text ("Other") for any model and effort, including `haiku`, `xhigh` or `max`.

   Use the answer exactly: the limits above bind only your recommendation. Add
   `Model: <model> <effort>` to the brief.
7. **Dispatch the drafter** in a new tab of your own space (needs Herdr Core and `herdr-app`, as
   in `run`), with one call. Never create a space. Your space ID is the `herdr.space` label of
   `hc get $HC_TERMINAL_ID --json`:

   ```sh
   herdr-app do tab.new --space <your space id> --name spec-<short-name> --folder <spec folder> \
     --focus false --argv '["claude","--model","<model>","--effort","<effort>"]' \
     --task "Read <absolute path>/skills/spec/drafter.md and follow it. Brief: <absolute brief path>. Coordinator: $HC_TERMINAL_ID."
   ```

   The reply is `{"space": "...", "tab": "...", "terminal": "t7"}`. Right after it, write
   `specs/.drafts/<name>-dispatch.md` with your Write tool, three lines: `term: <terminal>`,
   `tab: <tab>`, `started: <time>`, the time from `date -u +%Y-%m-%dT%H:%M:%SZ`. It is how you
   recover after a `/clear`. If you are not in Herdr (no `$HC_TERMINAL_ID`), follow `drafter.md`
   in a fresh subagent where your CLI has one, and skip step 8 and the `hc` parts of 9 and 10.
8. **Wait for the drafter's message** as in hc-wait.md, with a `--timeout` of 1800 seconds. The
   drafter sends `done: <result path>` or `blocked: <why>`; it counts only if its `from` is the
   dispatch file's `term`. The expected output file is `specs/.drafts/<name>-result.md`.
   - `done: <path>`: read **only** the result file. Never the transcript or the review files. Go
     to step 9.
   - `blocked: <why>`: tell the user why. Send their answer with `hc send <terminal> "<answer>"`,
     then start one new wait.
   - Timeout: tell the user, keep the tab open, and start a new wait.
   - A dialog, or an exit with no result file: tell the user.

   **After a `/clear`:** a `done:` with no context names a result path. Read the dispatch file,
   check the sender's `from` is its `term`, then read the result and go on from step 9.
9. **Relay to the user.** Show the result: the spec path, what the review found and fixed, and any
   suggestions left. Ask them to approve the file. To revise, `hc send <terminal>` the user's
   feedback to the same drafter and go back to step 8. Keep the tab open until approval.
10. **Approve.** Set `status: approved` in the spec's frontmatter (the only edit you make to it),
    close the drafter's tab in the order of hc-wait.md step 5 (`herdr-app do tab.close --id <tab>
    --confirmed true` first), and delete `specs/.drafts/`, dispatch file included.
11. **Next step.** Tell the user the next skill is `plan`.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the user before renaming a spec that already has
dispatched tasks.

## Red flags

- A guessed Jira ID.
- Asking the user to approve before the drafter has reviewed the spec and fixed its blockers.
- The coordinator writing the spec body, or reading the drafter's transcript or the review files.
- Pushing back on the user's model choice.
- Creating a Herdr space (`space.new`).
- Answering a dialog.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
