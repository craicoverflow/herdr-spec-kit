# Running idea-refine through an agent

Part of herdr-spec-kit, not of the upstream skill. For a coordinator on Haiku (or an unknown model)
asked to run `idea-refine` on its own. An agent runs the skill and the person still talks only to
you: you relay its questions and their answers word for word, by the relay rules in
`../spec/SKILL.md`.

1. Check you are in Herdr (`$HC_TERMINAL_ID` is set). If not, ask the person to switch to a stronger
   model (`/model sonnet`) and stop.
2. Pick a short name as in `../spec/SKILL.md` step 2. Write `specs/.drafts/<short-name>-brief.md`
   with your Write tool: the person's idea in their own words, unedited. Add nothing of your own.
3. Start the agent: `python3 <skill dir>/../run/scripts/hsk.py agent start --role idea --run
   <short-name> --brief <absolute brief path>` (`[idea]` in the config, default Sonnet at high). Its
   first message tells it to ask through `hsk ask`, skip `examples.md`, and end with `hsk done`.
4. Wait and relay as in `../spec/SKILL.md` steps 4 and 5.
5. On `done`, show `text` unedited. Then `hsk agent end <dispatch>`: it ends the agent and deletes
   its files in `specs/.drafts/`. There is nothing to approve.
