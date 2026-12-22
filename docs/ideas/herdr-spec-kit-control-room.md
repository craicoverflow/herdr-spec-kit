# herdr-spec-kit Control Room

## Problem Statement
How might we show a herdr-spec-kit run as a live graph in Herdr, so you can see what is running, what is waiting and what needs you, and act on it there?

## Recommended Direction
A control room for one run: a Herdr mod named `herdr-spec-kit-control-room`, drawn like the dependency graph on the project site (`site/index.html`). Tasks are boxes showing tier, effort, status and cost. Worker groups are dashed frames with their PR. Edges show `needs`, including `@verified`, and light up as work unlocks. It opens as a full tab, follows the space you are in, and has a switcher to other live runs that marks the ones needing you.

It is a thin window over the kit. A new read-only `hsk` command reports the whole run, and the mod only draws it. The mod never parses the tasks file and never changes the run itself: a click sends your words to the coordinator, which acts as if you had typed them. That keeps one actor and one record of what you approved.

## Key Assumptions to Validate
- [ ] The coordinator (Haiku, low effort) acts correctly on a message sent by a click. Test with a real merge ask, a blocked task and a resume, including while it is waiting on a background command.
- [ ] The kit can report a run from what it already records: status, needs, groups, attempts, cost, PR state. Prototype the command on a finished run.
- [ ] The mod can find the run and its coordinator from the focused space, including a run that spans repos or has not dispatched yet. Test from the vault.
- [ ] A Herdr mod can draw this smoothly for 20 or more tasks within its render time limit. Spike with fake data.
- [ ] Pulsing edges feel alive enough if flowing dashes cost too much. Compare both in the spike.

## MVP Scope
In:
- The `hsk` run report.
- The live graph, with pan and zoom.
- Click a task to jump to its agent or PR.
- Needs-you bar: merge and fix asks and blocked questions, with buttons. A merge asks you to confirm. A permission dialog only offers a jump to the agent.
- Attempt trail on each task.
- Event ticker, with the extra events the kit has to record.
- One extra install step for anyone who uses the kit.

Build order: run report and graph, then needs-you and jumping, then attempts and ticker.

## Not Doing (and Why)
- The mod running `hsk` commands itself: two drivers of one run can get out of step.
- Spec, review and planning stages in the graph: doubles what must be drawn and tracked.
- Replay of finished runs: a nice demo you would rarely open.
- A narrow side-strip view: get the full graph right first.
- Every run on one screen: gets small and busy.
- Extending `specd` or `agenttrail`: neither is built on this kit's tasks.

## Open Questions
- What exactly does each button send, so the coordinator cannot misread it?
- What should the tab show when no run is live: the last finished run, or nothing?
