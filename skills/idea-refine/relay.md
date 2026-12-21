# Running idea-refine through an agent

Part of herdr-spec-kit, not of the upstream skill. Opt-in: use only when the person explicitly asks
to run `idea-refine` in a separate `[idea]` agent instead of the current session. An agent runs the
skill and the person still talks only to you: you relay its questions and their answers word for
word. **Read `../run/protocol.md` in full first.** Its values here: `<role>` is `idea`, `<run>` is the short name,
`<drafts>` is `specs/.drafts`. Skip its start question: this start needs none.

1. Check you are in Herdr (`$HC_TERMINAL_ID` is set). If not, tell the person relaying needs Herdr
   and run `SKILL.md` directly in this session instead.
2. Pick a short name as in `../spec/SKILL.md` step 2. Write `specs/.drafts/<short-name>-brief.md`
   with your Write tool: the person's idea in their own words, unedited. Add nothing of your own, except the
   `Overrides:` line when the person gave one. The idea agent runs before any spec exists, so the override
   applies to this run only. The person gives it again at `spec` to carry it on.
3. Start the agent: `python3 <skill dir>/../run/scripts/hsk.py agent start --role idea --run
   <short-name> --brief <absolute brief path>` (`[idea]` in the config, default Sonnet at high). Its
   first message tells it to ask through `hsk ask`, skip `examples.md`, and end with `hsk done`.
   Add no model or effort flag for a person's override: `hsk` reads the brief's line itself. An
   invalid string makes this command exit non-zero with the reason: tell the person, as for any
   failure.
4. Wait and relay as the protocol says.
5. On `done`, show `text` unedited. Then `hsk agent end <dispatch>`: it ends the agent and deletes
   its files in `specs/.drafts/`. There is nothing to approve.
