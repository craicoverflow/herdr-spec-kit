// Starting agents from the control room: a run's coordinator, or a session for new work. Each opens in a
// dialog over it. Both are the kit's lean coordinator (`hsk coordinator`) with a first message.

import { hc, openOverlay, notify } from "herdr";
import { shellModal } from "./model.js";
import { startArgs, runFolder, runPrompt, workPrompt } from "./work.js";
import { ask } from "./kit.js";

async function start({ machine, folder, prompt, key, title }) {
  const line = await ask(machine, "coordinator", `--prompt=${prompt}`);
  if (!line) throw new Error("herdr-spec-kit is not installed on that machine.");
  const r = await hc(startArgs({ argv: line.argv, folder, machine, key }));
  if (r.code !== 0) throw new Error(r.stderr.trim().split("\n").at(-1) || `hc run exited ${r.code}`);
  const { address } = JSON.parse(r.stdout);
  openOverlay(shellModal(address, title, true));
  return address;
}

const told = (title, starting) => starting.then(
  (address) => ({ address }),
  (e) => {
    const error = String(e?.message ?? e);
    notify({ title, body: error, level: "error" });
    return { error };
  },
);

/** Starts the coordinator of `run` (a report's) on its machine: {address} or {error}, told in a toast. */
export const startCoordinator = (run, machine) => told("The coordinator did not start", start({
  machine, folder: runFolder(run.tasks_file), prompt: runPrompt(run.tasks_file), key: run.key, title: "Coordinator",
}));

/** Starts a session that interviews the person about `words`, then writes a spec. */
export const startWork = (words, folder, machine) => told("The new work did not start", start({
  machine, folder, prompt: workPrompt(words), title: "New work",
}));
