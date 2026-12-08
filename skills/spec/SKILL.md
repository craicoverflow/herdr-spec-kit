---
name: spec
description: Writes the spec file, specs/<JIRA-ID>-<brief-description>-spec.md, with Obsidian frontmatter and wikilinks to the plan and tasks files. Dispatches one spec agent that first interviews the user, its questions and their answers relayed by you word for word. Use when no spec exists, when interview hands off, when the user asks for a spec or PRD, or when a spec agent's ask: or done: message arrives after a /clear.
---

# spec

Write the spec before any code. The spec is the shared source of truth for what we build, why, and
how we know it is done.

Skip for one-line fixes and unambiguous changes.

## Who does what

You are the coordinator for this skill, and the one place the person talks: stay thin. You
dispatch, relay and approve. A **spec agent**, in its own tab in your Herdr space (or with no tab,
when `[layout] agent_tabs` is `false`), follows `<skill dir>/agent.md`. It interviews the person
through you until the intent is clear, writes the spec, starts its own reviewer, fixes blockers, and
messages you when it is done. You never interview, never write the spec body and never read the
review output. This holds whatever model you are: never read code or research the answer yourself.
(`<skill dir>` is the folder that holds this SKILL.md.)

**Relay rules:**

- Show each question or result file of the agent's **unedited**: its full text as it is, with no
  summary and no paraphrase. You may add one line saying what you need from the person.
- Send the person's reply **unedited** (step 6).
- Never answer the agent's question yourself, even an easy one. Never send the person to its tab:
  they answer only you.
- Approval stays with you: set `status: approved` only on the person's explicit yes.

Agents talk with `hc send <address> "<text>"`. Every address is a terminal ID such as `t7`, and your
own is `$HC_TERMINAL_ID`. Read `<skill dir>/../run/hc-wait.md` once before you dispatch: it holds
the wait, dialog and close rules.

**Outside Herdr** (no `$HC_TERMINAL_ID`) there is no agent to relay through: you are the spec agent.
Pick the short name (step 2) and follow `agent.md` yourself, asking the person directly. Then show
the result and get the explicit yes as in steps 7 and 8, revising the spec yourself, with no `hc`
parts. On Haiku, first ask the person to switch model (`/model opus`): the interview and the draft
need judgment.

## Steps

1. **Take the request**: the person's request in their own words, as `interview` passed it on or as
   they asked for the spec, with anything they added. Ask no questions of your own: the spec agent
   asks.
2. **Pick a short name**: a few lowercase kebab-case words for the request, at most 20 characters
   of `a-z`, `0-9` and `-`, such as `clean-home-guides`. It names the agent and every file in
   `specs/.drafts/`. The spec agent picks the spec's own name after the interview.
3. **Choose the model.** Use `[spec] model` from `~/.config/herdr-spec-kit/config.toml` (default
   `opus`), or exactly the model the person named ("use sonnet for this spec"), with no pushback.
   Choose the effort the same way: `[spec] effort` from the config (default `medium`), or the
   effort the person named. Pass both as `--model` and `--effort`.
4. **Write the brief** to `specs/.drafts/<short-name>-brief.md` with your Write tool:
   `Short name: <short-name>`; the person's request in their own words, unedited; the repos and
   files they named for it (absolute paths); `Model: <model>` and `Effort: <effort>`;
   `Agent tabs: <true or false>` from `[layout] agent_tabs` (default `true`), so the agent knows
   whether to use tabs and panes for its reviewer; and `Coordinator: <your $HC_TERMINAL_ID>`.
   Nothing of your own.
5. **Dispatch the spec agent.** Read `[layout] agent_tabs` from the config (default `true`).
   Build its command with `hsk argv` (`<hsk>` is `python3 <skill dir>/../run/scripts/hsk.py`). It
   reads the config, gives the agent a session id, the kit's variables and the lean start, and
   registers it for `hsk cost`. Add `--model <model> --effort <effort>` only when the person named
   them:

   ```sh
   argv=$(<hsk> argv --role spec --run <short-name> --drafts specs/.drafts --print argv \
     --prompt "Read <absolute path>/skills/spec/agent.md and follow it. Brief: <absolute brief path>. Coordinator: $HC_TERMINAL_ID.")
   ```

   - **`true`:** in a new tab of your own space (needs Herdr Core and `herdr-app`, as
     in `run`), with one call. Never create a space. Your space ID is the `herdr.space` label of
     `hc get $HC_TERMINAL_ID --json`:

     ```sh
     herdr-app do tab.new --space <your space id> --name spec-<short-name> --folder <spec folder> \
       --focus false --argv "$argv"
     ```

     The reply is `{"space": "...", "tab": "...", "terminal": "t7"}`. Write `tab: <tab>` in the dispatch file.
   - **`false`:** with no tab, as a sub-agent of you, with one call. Herdr is not needed beyond `hc`:

     ```sh
     eval "hc run --bg --json --keep --cwd <spec folder> --name spec-<short-name> --parent $HC_TERMINAL_ID --outlive-parent -- $(<hsk> argv ... --print sh)"
     ```

     with the same `hsk argv` arguments as above.

     The reply is JSON with the new terminal's `address`. Confirm it started with `hc read <address>`, as in `run` step 2. Write `tab: none` in the dispatch file.

   The argv carries `CLAUDE_CODE_PROMPT_CACHE_TTL=1h`, which keeps the prompt cache alive while the
   agent waits on the person and on its reviewers. Right after the dispatch, write
   `specs/.drafts/<short-name>-dispatch.md` with your Write tool, three lines: `term: <terminal>`,
   `tab: <tab or none>`, `started: <time>`, the time from `date -u +%Y-%m-%dT%H:%M:%SZ`. It is how
   you recover after a `/clear`.
6. **Wait and relay.** Wait as in hc-wait.md, with a `--timeout` of 1800 seconds. The agent sends
   `ask: <path>`, `done: <path>` or `blocked: <why>`. Each counts only if its `from` is the
   dispatch file's `term`, and each is the report that ends the wait (hc-wait.md step 4). The
   expected output file is `specs/.drafts/<short-name>-result.md`; a nudge asks for one of the
   three reports.
   - `ask: <path>`: read only that file and show it, as the relay rules say. Start no wait: the
     person sets the pace. When they reply, send their words (below), then start one new wait.
   - `done: <path>`: read **only** the result file, never the transcript or the review files. Go
     to step 7.
   - `blocked: <why>`: show the person `<why>` unedited. Send their reply, then start one new wait.
   - Timeout: tell the person, keep the agent, and start a new wait.
   - A dialog, or an exit with no result file: tell the person.
   - If the person asks to stop, end the agent as in step 8, with no approval, instead of relaying.

   **Sending the person's words.** Write them, exactly as they gave them, to
   `specs/.drafts/<short-name>-reply.md` with your Write tool, then send them in one call:

   ```sh
   hc send <term> -- "$(< specs/.drafts/<short-name>-reply.md)" && rm -f specs/.drafts/<short-name>-reply.md
   ```

   The file keeps quotes, `$`, backticks and line breaks as they are, and `--` lets a reply that
   starts with `-` through. The agent gets the words, not the path.

   **After a `/clear`:** an `ask:` or `done:` with no context names `specs/.drafts/<short-name>-ask.md`
   or `specs/.drafts/<short-name>-result.md`. Read `specs/.drafts/<short-name>-dispatch.md`, check
   the sender's `from` is its `term`, then handle the message as above.
7. **Show the result** file, as the relay rules say, and add one line: approve the spec at its
   path, or say what to change. To revise, send the person's words to the same agent and go back
   to step 6. Keep the agent until approval.
8. **Approve.** On the person's explicit yes, set `status: approved` in the spec's frontmatter (the
   only edit you make to it; the path is in the result file), close the agent's tab in the order of
   hc-wait.md step 5 (`herdr-app do tab.close --id <tab> --confirmed true` first), and delete
   `specs/.drafts/`, dispatch file included. With `tab: none` there is no tab: end the agent with
   `hc kill`, `hc wait --timeout 10`, `hc rm`, as in hc-wait.md step 5. Then freeze the phase's
   cost: `<hsk> link <short-name> <prefix> && <hsk> cost <prefix> --freeze --phase spec`, where
   `<prefix>` is the spec's file name without `-spec.md`.
9. **Next step.** Tell the person: "Type `/clear`, then run `/herdr-spec-kit:plan`." The spec relay
   is dead weight in the next phase, and every file the next skill needs is on disk.

## Keep it alive

When a decision or the scope changes, update the spec first, then the work. Keep the filename
prefix identical across spec, plan and tasks. Ask the person before renaming a spec that already
has dispatched tasks.

## Red flags

- Summing up, paraphrasing or trimming the agent's question or result, or the person's reply.
- Answering the agent's question yourself, or asking the person questions of your own about the
  request.
- Sending the person to the agent's tab to answer it.
- Asking the person to approve before the agent has reviewed the spec and fixed its blockers.
- The coordinator writing the spec body, or reading the agent's transcript or the review files.
- Pushing back on the person's model choice, or starting the spec agent on a model or effort other
  than `[spec] model` and `[spec] effort`, unless the person names one.
- Creating a Herdr space (`space.new`).
- Answering a dialog.
- Committing the spec, plan or tasks files to a code repo. They stay in the spec folder.
