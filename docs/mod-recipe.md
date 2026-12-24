# Mod recipe: the control room

The control room is a Herdr mod that draws one herdr-spec-kit run as a dependency graph in a dialog over
your work.
It is made to be the one place you work from: start work, watch it, answer, check, merge and talk to any agent.

## What you need

- Herdr with `herdr-app` and `hc` on your PATH.
- `python3` 3.9 or newer.
- A herdr-spec-kit run, or a folder to start new work in.

## Install

1. Install the plugin in Claude Code on the computer that runs the Herdr app, then start a session. The
   plugin's `SessionStart` hook links `mods/herdr-spec-kit-control-room` into Herdr, and re-points the link
   after a plugin update. To do it by hand:

   ```sh
   python3 <plugin>/skills/run/scripts/hsk.py mod install
   ```

2. Open it, as a near full-screen dialog (also in the command palette, as **Control room**):

   ```sh
   herdr-app do mod.open '{"name":"herdr-spec-kit-control-room"}'
   ```

3. For a shortcut that opens and closes it, add this to `"global"` in `~/.config/herdr-app/keys.json`
   (any free key will do):

   ```json
   "cmd-shift-s": "mod.open:herdr-spec-kit-control-room"
   ```

Open it once after installing: that also starts the watcher behind the toasts.

## What it shows

- **Graph:** one box per task, with its status and dependencies.
- **Rail:** every run on every machine, and the agents that belong to none. The menu button shows or hides it.
- **Inspector:** click a task, or walk the graph with the arrow keys. Its actions, its worker's result for each
  acceptance criterion, what it needs, its attempts, and its brief, handoff and diff.
- **Needs you:** a task waiting on you gets a button: Merge, Fix, Answer, Check (a manual gate) or Resume.
- **Run controls:** Pause, Stop run, and Start coordinator when none is running.
- **The line at the bottom:** talk to the coordinator (`/`), or describe new work (`n`) to start an interview.
- **Toasts:** when a run starts needing you while the control room is closed, a toast shows bottom
  right. Click it to open the control room on that run.
- **Other machines:** runs on every machine Herdr is connected to, where the plugin is installed. A
  space shows its own machine's run.
- **Hover:** a task's title and what it is meant to deliver, from its brief.
- **Shells:** click a selected task with a live agent again (or press Enter) to open that agent's terminal in a
  dialog, and type in it. **Coordinator shell** in the header does the same for the coordinator. Close with the × button;
  Esc goes to the terminal. The selected tab does not change.
- **Actions:** in the inspector, only those the task can take now: Merge, Gate passed or failed, Answer, Retry,
  Request change, Add to scope, Run earlier or later, Stop, Escalate. What cannot be taken back asks first.
- **Attempt trails:** one chip per attempt, with its tier and effort, result, cost and triage class.
  Hover a chip for its start time and duration.
- **Ticker:** the run's last events, newest first.

It follows the focused space's run until focus moves to another space.

## Limits

- Criteria results are what the worker says it checked, not a verification.
- Something must run the tasks: with no coordinator, an action is done but the run does not go on until you start
  one (the header's button).
- Start coordinator and New work start Claude Code, as `hsk coordinator` does.
- On a machine with an older kit, Merge, Fix and Answer still go through its coordinator.

## For developers

- Source: `mods/herdr-spec-kit-control-room/`:
  - `main.js` for the view; `rail.js`, `inspector.js`, `changes.js` (the review screen), `modal.js` and
    `reader.js` for its parts.
  - `start.js` to start agents, `kit.js` to run `hsk`, `model.js`, `work.js` and `review.js` for the data,
    `layout.js`, `edges.js` and `screen.js` for drawing.
  - `style.js`: fonts, the dark and light palettes (contrast tested), diff tints, syntax colours, durations and
    the Reduce Motion parser. No Herdr imports.
  - `highlight.js`: a line tokenizer for 10 languages and the changed words of a diff line. No Herdr imports.
  - `controls.js`: the shared buttons, tabs and icon buttons. `icons/` holds their one-colour SVGs.
- Tests: `node --test mods/herdr-spec-kit-control-room/test/*.test.js`.
- Props:
  - `{tasks_file}` opens on that run.
  - `{fixture, fixture_prev?, select?}` draws a saved report instead of a live one, for screenshots
    (`fixtures/control-room.json`), with a task selected.
  - `{changes_fixture}` draws the review screen from a saved JSON file (`fixtures/changes.json`,
    `fixtures/changes-5000.json`). It runs no `hsk` and writes no shared comments.
  - `{reduce_motion: true}` or `false` sets Reduce Motion instead of reading
    `defaults read com.apple.universalaccess reduceMotion`.
  - `{fps: true}` shows the frame monitor. The graph then pans and zooms, and the review screen scrolls its
    diff, so the frame budget can be measured.

More on the run itself is in [run.md](run.md#control-room).
