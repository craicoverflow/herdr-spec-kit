// Reaching `hsk` on this computer and on every other machine Herdr is connected to.

import { exec, readTextFile, appHome, machines } from "herdr";
import { MOD, localRuns } from "./model.js";

// The newest hsk.py of the installed plugin: another machine has no kit.json.
const FIND = 'ls -d "$HOME"/.claude/plugins/cache/*/herdr-spec-kit/*/skills/run/scripts/hsk.py '
  + "2>/dev/null | sort -V | tail -1";

const found = {}; // {machine: hsk.py's path}

async function kitOn(machine) {
  if (!machine) {
    const kit = await readTextFile(`${appHome()}/data/${MOD}/kit.json`);
    if (kit == null) throw new Error("Run hsk mod install");
    return JSON.parse(kit);
  }
  if (!found[machine]) {
    const r = await exec("sh", ["-c", FIND], { on: machine });
    const hsk = r.stdout.trim();
    if (!hsk) return null; // the kit is not installed there
    found[machine] = hsk;
  }
  return { python: "python3", hsk: found[machine] };
}

const ACT_MS = 600000; // Herdr's longest: an escalation waits for the new agent to start

// exec has no stdin, so a shell pipes `input` in; both it and the command are arguments, never shell text.
const PIPE = 'input=$1; shift; printf "%s" "$input" | "$@"';

async function hsk(machine, args, timeout, input) {
  const kit = await kitOn(machine);
  if (!kit) return null;
  const options = { ...(machine ? { on: machine } : {}), ...(timeout ? { timeout } : {}) };
  // ["tasks", ...] is tasks.py, beside hsk.py.
  const argv = args[0] === "tasks"
    ? [kit.python, kit.hsk.replace(/hsk\.py$/, "tasks.py"), ...args.slice(1)] : [kit.python, kit.hsk, ...args];
  const r = input == null
    ? await exec(argv[0], argv.slice(1), options)
    : await exec("sh", ["-c", PIPE, "sh", input, ...argv], options);
  if (r.code !== 0) {
    delete found[machine]; // a plugin update may have moved it
    throw new Error(r.stderr.trim().split("\n").at(-1) || `hsk ${args[0]} exited ${r.code}`);
  }
  return JSON.parse(r.stdout);
}

/** `hsk <args>` on `machine` (null: here) as parsed JSON, or null where the kit is not installed. */
export const ask = (machine, ...args) => hsk(machine, args);

/** The same for a command that changes the run, which may take minutes. `input` goes on its stdin. */
export const act = (machine, args, input) => hsk(machine, args, ACT_MS, input);

/** {runs, failed}: every machine's runs, latest changed first, and {machine: why} for those that
 *  could not be read (the key of this computer is ""). `old` marks an answer of another schema. */
export async function listRuns() {
  const names = machines().filter((m) => m.name && m.layout !== "unavailable").map((m) => m.name);
  const failed = {};
  const lists = await Promise.all([null, ...names].map(async (machine) => {
    try {
      const list = await ask(machine, "runs");
      if (!list) return [];
      if (list.v !== 1) {
        failed[machine ?? ""] = { old: list };
        return [];
      }
      return localRuns(list.runs, machine);
    } catch (e) {
      failed[machine ?? ""] = { error: String(e?.message ?? e) };
      return [];
    }
  }));
  const runs = lists.flat().sort((a, b) => ((b.changed_at ?? "") > (a.changed_at ?? "") ? 1 : -1));
  return { runs, failed };
}
