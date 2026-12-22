// What the control room shows beside the graph, and how it starts agents. Pure: no herdr or gpui-kit.

import { isLive } from "./model.js";

const FINISHED = 8; // finished runs listed, the latest first

/** The labels on a terminal the control room starts: every one, and the key of the run it coordinates. */
export const ROOM = "hsk.room";
export const FOR = "hsk.for";

/** "3/9 done · 1 running · 1 blocked · $3.20" */
export function progress(report) {
  const count = (...statuses) => report.tasks.filter((t) => statuses.includes(t.status)).length;
  const { cost } = report.run;
  return [
    `${count("done", "accepted")}/${report.tasks.length} done`,
    ...["running", "waiting", "blocked"].map((s) => (count(s) ? `${count(s)} ${s}` : null)),
    cost == null ? null : `$${cost.toFixed(2)}`,
  ].filter(Boolean).join(" · ");
}

/** The rail's lists of runs, empty ones left out: [{title, runs}]. A run with work left and nobody on it is
 *  stopped: it goes on once a coordinator starts. */
export function runSections(runs) {
  const needs = (r) => r.needs_you > 0 && !r.finished_at;
  return [
    { title: "Needs you", runs: runs.filter(needs) },
    { title: "Running", runs: runs.filter((r) => r.live && !needs(r)) },
    { title: "Stopped", runs: runs.filter((r) => !r.live && !r.finished_at && !needs(r)) },
    { title: "Finished", runs: runs.filter((r) => r.finished_at).slice(0, FINISHED) },
  ].filter((s) => s.runs.length);
}

const machineOf = (address) => (address.includes("/") ? address.slice(0, address.lastIndexOf("/")) : null);

/** The rail's agents: [{term, label, status}], those the control room started, then any other agent waiting on
 *  the person. The runs' own agents are left out: their runs show them. */
export function sessions(terminals, agents, runs) {
  const taken = new Set(runs.flatMap((r) => [...r.terms, r.coordinator?.term]));
  const mine = terminals.filter((t) => t.labels?.[ROOM] && isLive(t.address, terminals)
    && !t.labels[FOR] && !taken.has(t.address));
  const listed = new Set(mine.map((t) => t.address));
  return [
    ...mine.map((t) => ({ term: t.address, label: t.title || t.name || t.address, status: t.status ?? null })),
    ...agents.filter((a) => a.status === "blocked" && !listed.has(a.address) && !taken.has(a.address))
      .map((a) => ({ term: a.address, label: `${a.space_name} · ${a.title || a.program?.name || a.address}`, status: a.status })),
  ];
}

/** The live terminal of a run's coordinator, or null: the report's, else one started here that has not run a
 *  command of the kit yet. */
export function coordinatorTerm(report, terminals, machine = null) {
  const { coordinator, key } = report?.run ?? {};
  if (isLive(coordinator?.term, terminals)) return coordinator.term;
  return terminals.find((t) => t.labels?.[FOR] === key && key != null && machineOf(t.address) === (machine ?? null)
    && isLive(t.address, terminals))?.address ?? null;
}

const parent = (path) => path.slice(0, path.lastIndexOf("/"));

/** The folder a run's coordinator starts in: the one that holds plans/ and specs/. */
export const runFolder = (tasksFile) => parent(parent(tasksFile)) || "/";

export const runPrompt = (tasksFile) => `/herdr-spec-kit:run ${tasksFile}`;
export const workPrompt = (words) => `/herdr-spec-kit:interview ${words.trim()}`;

/** `hc run`'s arguments for an agent started here. No parent, so that it outlives the control room. */
export function startArgs({ argv, folder, machine = null, key = null }) {
  return ["run", "--bg", "--json", "--keep", "--no-parent", "--cwd", folder, "--label", `${ROOM}=1`,
    ...(key ? ["--label", `${FOR}=${key}`] : []), ...(machine ? ["--on", machine] : []), "--", ...argv];
}

/** The tasks that need `task`, by id. */
export const dependents = (report, task) =>
  report.tasks.filter((t) => t.needs.some((n) => n.id === task.id)).map((t) => t.id);
