# Running idea-refine through an agent

Part of herdr-spec-kit, not of the upstream skill. For a coordinator on Haiku (or an unknown model)
asked to run `idea-refine` on its own. An agent runs the skill and the person still talks only to
you: you relay its questions and their answers word for word, by the relay rules in
`../spec/SKILL.md`.

1. Check you are in Herdr (`$HC_TERMINAL_ID` is set). If not, ask the person to switch to a stronger
   model (`/model sonnet`) and stop.
2. Pick a short name as in `../spec/SKILL.md` step 2. Write `specs/.drafts/<short-name>-brief.md`
   with your Write tool: the person's idea in their own words, unedited, and
   `Coordinator: $HC_TERMINAL_ID`. Add nothing of your own.
3. Start the agent as `../spec/SKILL.md` step 5 does, in the form your `[layout] agent_tabs` setting
   picks, with the model `sonnet`, the effort `high`, the name `idea-<short-name>` and this first
   message in place of the spec one:

   ```text
   Follow the herdr-spec-kit:idea-refine skill on the idea in <absolute brief path>. Coordinator: $HC_TERMINAL_ID. You never talk to the person directly. For each question, write it to specs/.drafts/<short-name>-ask.md with your Write tool, run hc send $HC_TERMINAL_ID 'ask: <that path>' and end your turn: the reply comes back as the coordinator's next message. When the person confirms the direction, write the one-pager where they chose to save it, or else to specs/.drafts/<short-name>-result.md, run hc send $HC_TERMINAL_ID 'done: <that path>' and stop.
   ```

   Then write the dispatch file as in that step.
4. Wait and relay as in `../spec/SKILL.md` step 6, except on `done:` (step 5 below).
5. On `done: <path>`, show that file unedited. Close the agent's tab, or end the agent if it has
   none, as in `../spec/SKILL.md` step 8 (there is nothing to approve). Delete the files in
   `specs/.drafts/` that start with `<short-name>-`.
