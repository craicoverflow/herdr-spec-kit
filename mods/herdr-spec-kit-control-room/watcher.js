// The watcher: a copy of the mod in an empty window, which Herdr keeps across restarts. While the
// control room is closed it reads the live runs, posts a toast for each new thing that needs the
// person, and opens the control room when that toast is clicked.

import {
  terminals, notify, nextCommand, openOverlay, run as command, shared, setShared, window as appWindow,
} from "herdr";
import { MOD, needsRows, localReport, wantsReport, unseen } from "./model.js";
import { ask, listRuns } from "./kit.js";

const EVERY = 10000;
const SHOWN_FOR = 30000;
const SEEN = `${MOD}.seen`; // the rows already told, by rowKey
const TOASTS = `${MOD}.toasts`; // {number in a toast's command: run id}

/** The run a clicked toast asks the dialog to show, until a dialog takes it. */
export const GOTO = `${MOD}.goto`;

export function startWatcher() {
  openOverlay({ mod: MOD, props: { watch: true }, kind: "window", frame: "none", key: `${MOD}-watch`, keep: true });
}

// An open dialog takes GOTO as it redraws. Else one is opened the way the shortcut opens it, so
// the shortcut also closes it.
async function show(id, cx) {
  setShared(GOTO, id);
  await cx.sleep(200);
  if (shared(GOTO)) command("mod.open", { name: MOD });
}

function toast(run, row) {
  const toasts = shared(TOASTS) ?? {};
  const n = Math.max(0, ...Object.keys(toasts).map(Number)) + 1;
  // Only the latest few stay clickable.
  const kept = Object.entries(toasts).slice(-19);
  setShared(TOASTS, { ...Object.fromEntries(kept), [n]: run.id });
  notify({
    title: row.task ? `${row.task} needs you` : "A run needs you",
    body: `${run.title || run.key} · ${row.text}`,
    level: "warning",
    timeout: SHOWN_FOR,
    action: { name: `${MOD}.show:${n}` },
  });
}

async function look() {
  const { runs, failed } = await listRuns();
  let seen = shared(SEEN) ?? [];
  const before = JSON.stringify(seen);
  for (const run of runs) {
    let rows = [];
    if (wantsReport(run, terminals())) {
      try {
        const report = localReport(await ask(run.machine, "report", run.tasks_file), run.machine);
        rows = needsRows(report, { terminals: terminals(), file: run.id }).rows;
      } catch {
        continue; // read it again next time, and keep what was told
      }
    }
    // A toast nobody can see is no news told: try again once the window shows.
    if (rows.length && !appWindow()?.visible) continue;
    const next = unseen(seen, run.id, rows);
    next.rows.forEach((row) => toast(run, row));
    seen = next.seen;
  }
  if (JSON.stringify(seen) !== before) setShared(SEEN, seen);
  return failed;
}

export function watch(cx) {
  let looking = false;
  const tick = (cx) => {
    if (looking) return;
    looking = true;
    cx.spawn(async () => {
      try {
        await look();
      } catch (e) {
        console.log(`control room watcher: ${e?.message ?? e}`);
      }
      looking = false;
    });
  };
  cx.timer.every(EVERY, tick);
  tick(cx);
  cx.spawn(async (cx) => {
    for (;;) {
      const n = /show:(\d+)$/.exec(await nextCommand())?.[1];
      const id = n && shared(TOASTS)?.[n];
      if (id) await show(id, cx);
    }
  });
}
