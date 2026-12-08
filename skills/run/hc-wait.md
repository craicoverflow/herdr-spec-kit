# Waiting on another terminal

`hsk` waits for the kit's own agents (workers, triage, reviewers, the spec agent and the planner). This
page is for the waits it does not cover, such as a worker waiting on a sub-agent its brief asked for,
and for the permission-prompt rule the coordinator follows.

1. After you start or message a terminal, start **one** background
   `hc wait <terminal> --json --timeout <seconds>` and end your turn. No loop, no sleep, no second
   wait in the same call.
2. When it returns, check for the file the other agent writes its result to. If it is there and the
   status is not `working`, that is the report. `working`, or an early return with no file: start one
   new wait with the time left. A startup `idle` returns at once: wait 2 seconds before the next.
3. `status: "blocked"`: a dialog. Never answer it, never `hc send --force`, never send `esc`.
4. `done` with no file: nudge once with `hc send <terminal> "No report received. <what to write>."`;
   a second silent `done` is a failure. `exited`: do not nudge.
5. Closing: `hc kill <terminal>`, `hc wait <terminal> --timeout 10`, `hc rm <terminal>` (if it says
   "still running", wait 5 seconds and retry once). Only close terminals you created.

## Permission prompts

By default a permission prompt is a dialog: you do not answer it. The person can opt in by
writing a rule in the project's `AGENTS.md` or `CLAUDE.md` (or their global `CLAUDE.md`) that
lets the coordinator approve permission prompts. Without such a rule, treat every dialog as
blocked. With one, follow it and these limits, which no rule can lift:

- Only a prompt with `status.kind: "permission"`. Never the "trust this folder" dialog, a
  question for the person, or any other dialog.
- Only when the command is inside the rule's stated scope. If you are not sure, it is not.
- Pick the plain "Yes" option once. Never a "don't ask again" option, never `esc`, never
  `hc send --force`. Read `hc read <terminal>` first and confirm which option is selected.
- Say in your next message to the person which prompt you approved and why.
