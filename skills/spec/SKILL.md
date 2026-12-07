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
A **drafter agent**, in its own tab in your Herdr space (or with no tab, when `[layout] agent_tabs` is `false`), follows `<skill dir>/drafter.md`: it writes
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
5. **Pick profile tags.** Run `python3 <skill dir>/../review/scripts/profiles.py list` from the spec
   folder. Profiles are user-written files that add domain rules, matched to a spec by its tags.
   Propose the tags that fit this spec and ask the person to confirm them. With no profiles found,
   say so and propose none.
6. **Write the drafting brief** to `specs/.drafts/<name>-brief.md` with your Write tool: the
   confirmed restate, the name and Jira ID, the confirmed tags, the stated assumptions, decisions already made (with
   reasons), the repos the work touches (absolute paths, as the user gave them) and any files to
   read, and `Coordinator: <your $HC_TERMINAL_ID>` (omit it
   outside Herdr). Step 7 adds the model. Nothing else.
7. **Choose the drafter's model.** Use `[spec] model` from `~/.config/herdr-spec-kit/config.toml`
   (default `opus`), or exactly the model the user named ("use sonnet for this spec"), with no
   pushback. Choose its effort the same way: `[spec] effort` from the config (default `medium`), or
   the effort the user named. Pass both as `--model` and `--effort`. Add `Model: <model>` and
   `Effort: <effort>` to the brief. Add `Agent tabs: <true or false>` from `[layout] agent_tabs`
   (default `true`), so the drafter knows whether to use tabs and panes for its reviewer.
8. **Dispatch the drafter.** Read `[layout] agent_tabs` from the config (default `true`).
   - **`true`:** in a new tab of your own space (needs Herdr Core and `herdr-app`, as
     in `run`), with one call. Never create a space. Your space ID is the `herdr.space` label of
     `hc get $HC_TERMINAL_ID --json`:

     ```sh
     herdr-app do tab.new --space <your space id> --name spec-<short-name> --folder <spec folder> \
       --focus false --argv '["env","CLAUDE_CODE_PROMPT_CACHE_TTL=1h","claude","--model","<model>","--effort","<effort>"]' \
       --task "Read <absolute path>/skills/spec/drafter.md and follow it. Brief: <absolute brief path>. Coordinator: $HC_TERMINAL_ID."
     ```

     The reply is `{"space": "...", "tab": "...", "terminal": "t7"}`. Write `tab: <tab>` in the dispatch file.
   - **`false`:** with no tab, as a sub-agent of you, with one call. Herdr is not needed beyond `hc`:

     ```sh
     hc run --bg --json --keep --cwd <spec folder> --name spec-<short-name> --parent "$HC_TERMINAL_ID" --outlive-parent \
       -- env CLAUDE_CODE_PROMPT_CACHE_TTL=1h claude --model <model> --effort <effort> \
       "Read <absolute path>/skills/spec/drafter.md and follow it. Brief: <absolute brief path>. Coordinator: $HC_TERMINAL_ID."
     ```

     The reply is JSON with the new terminal's `address`. Confirm it started with `hc read <address>`, as in `run` step 2. Write `tab: none` in the dispatch file.

   `CLAUDE_CODE_PROMPT_CACHE_TTL=1h` keeps the prompt cache alive across the drafter's long waits.
   Right after the dispatch, write `specs/.drafts/<name>-dispatch.md` with your Write tool, three lines: `term: <terminal>`,
   `tab: <tab or none>`, `started: <time>`, the time from `date -u +%Y-%m-%dT%H:%M:%SZ`. It is how you
   recover after a `/clear`. If you are not in Herdr (no `$HC_TERMINAL_ID`), follow `drafter.md`
   in a fresh subagent where your CLI has one, and skip step 9 and the `hc` parts of 10 and 11.
9. **Wait for the drafter's message** as in hc-wait.md, with a `--timeout` of 1800 seconds. The
   drafter sends `done: <result path>` or `blocked: <why>`; it counts only if its `from` is the
   dispatch file's `term`. The expected output file is `specs/.drafts/<name>-result.md`.
   - `done: <path>`: read **only** the result file. Never the transcript or the review files. Go
     to step 10.
   - `blocked: <why>`: tell the user why. Send their answer with `hc send <terminal> "<answer>"`,
     then start one new wait.
   - Timeout: tell the user, keep the tab open, and start a new wait.
   - A dialog, or an exit with no result file: tell the user.

   **After a `/clear`:** a `done:` with no context names a result path. Read the dispatch file,
   check the sender's `from` is its `term`, then read the result and go on from step 10.
10. **Relay to the user.** Show the result: the spec path, which reviewer ran each round, what the
   review found and fixed, any disputed blockers with the drafter's reason, and any suggestions
   left. Ask them to approve the file. To revise, `hc send <terminal>` the user's
   feedback to the same drafter and go back to step 9. Keep the tab open until approval.
11. **Approve.** Set `status: approved` in the spec's frontmatter (the only edit you make to it),
    close the drafter's tab in the order of hc-wait.md step 5 (`herdr-app do tab.close --id <tab>
    --confirmed true` first), and delete `specs/.drafts/`, dispatch file included. With `tab: none`
    there is no tab: end the drafter with `hc kill`, `hc wait --timeout 10`, `hc rm`, as in hc-wait.md step 5.
12. **Next step.** Tell the user the next skill is `plan`.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the user before renaming a spec that already has
dispatched tasks.

## Red flags

- A guessed Jira ID.
- Asking the user to approve before the drafter has reviewed the spec and fixed its blockers.
- The coordinator writing the spec body, or reading the drafter's transcript or the review files.
- Pushing back on the user's model choice, or starting the drafter on a model or effort other than `[spec] model` and `[spec] effort`, unless the user names one.
- Creating a Herdr space (`space.new`).
- Answering a dialog.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
