# Mod recipe: the control room

The control room is a Herdr mod that draws one herdr-spec-kit run as a dependency graph in a dialog over
your work.
It never changes the run itself: you act through the coordinator, by its buttons or in its shell.

## What you need

- Herdr with `herdr-app` and `hc` on your PATH.
- `python3` 3.9 or newer.
- A herdr-spec-kit run, with its coordinator running if you want the buttons to work.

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
- **Needs you:** a task waiting on you gets a button. Pressing it types one fixed sentence into the
  coordinator's terminal.
- **Toasts:** when a run starts needing you while the control room is closed, a toast shows bottom
  right. Click it to open the control room on that run.
- **Other machines:** runs on every machine Herdr is connected to, where the plugin is installed. A
  space shows its own machine's run.
- **Hover:** a task's title and what it is meant to deliver, from its brief.
- **Shells:** click a task with a live agent to open that agent's terminal in a dialog, and type in it.
  **Coordinator shell** in the header does the same for the coordinator. Close with ✕; Esc goes to the
  terminal. The selected tab does not change.
- **Actions:** `Retry`, `Stop` and `Escalate` in a task's dialog; the last two ask first.
- **Reading:** a task's brief, handoff and diff, and the run's spec.
- **Task details:** click a task with no live agent for its status, summary, last handoff line, attempts
  and PR.
- **Attempt trails:** one chip per attempt, with its tier and effort, result, cost and triage class.
  Hover a chip for its start time and duration.
- **Ticker:** the run's last events, newest first.

The header switches to another live run. It follows the focused space's run until focus moves to another space.

## Limits

- It only reads the run: `hsk runs`, `hsk report`, and `hsk diff` and the run's files when you open them.
- Each needs-you button and task action is one sentence typed into the coordinator. With no coordinator
  running, those buttons do nothing.

## For developers

- Source: `mods/herdr-spec-kit-control-room/` (`main.js` for the view, `modal.js` and `reader.js` for the dialogs,
  `model.js` for the data, `layout.js`
  and `edges.js` for drawing).
- Tests: `node --test mods/herdr-spec-kit-control-room/test/`.
- Props: `{tasks_file}` opens on that run. `{fixture, fixture_prev?}` draws a saved report instead of a live
  one, for screenshots. `{fps: true}` shows the frame monitor.

More on the run itself is in [run.md](run.md#control-room).
