// An `hsk report` (schema v 1) as graph data. Pure: no herdr or gpui-kit, so node --test covers it.

import { hasArtifact, reviewCard } from "./review.js";

export const MOD = "herdr-spec-kit-control-room";

const DONE = ["done", "accepted"];
const FAILED = ["fail", "timeout", "exit"];

const money = (dollars) => `$${dollars.toFixed(2)}`;
const elapsed = (from, now) => {
  const s = Math.max(0, Math.floor((now - Date.parse(from)) / 1000));
  return `${Math.floor(s / 60)}m${s % 60}s`;
};
const unmet = (task) => task.needs.some((n) => !n.met);
const edgeId = (need, task) => `${need.id}>${task.id}`;

const EFFORT = { medium: "med" };
const MARKS = { pass: "✓", fail: "✗", not_checked: "○" };

/** The worker's own results for a task's acceptance criteria: {pass, fail, not_checked, recorded, text, short},
 *  or null for a brief with none (or a report from an older kit). They are its word, not a check. */
export function criteriaTally(task) {
  const list = task.criteria ?? [];
  if (!list.length) return null;
  const count = (result) => list.filter((c) => c.result === result).length;
  const n = { pass: count("pass"), fail: count("fail") };
  n.not_checked = list.length - n.pass - n.fail; // anything unknown was not checked
  const kinds = Object.keys(MARKS).filter((k) => n[k]);
  return {
    ...n,
    recorded: n.pass + n.fail > 0,
    text: kinds.map((k) => `${n[k]} ${k.replace("_", " ")}`).join(", "),
    short: kinds.map((k) => `${n[k]}${MARKS[k]}`).join(" "),
  };
}

const MARK = { pass: "✓", fail: "✗", timeout: "◷", exit: "⎋" };

/** A task's trail, oldest first: [{text, tip, result, running}]. A running chip has no mark: the view
 *  draws its spinner. `now` is in ms. */
export function chips(task, now = Date.now()) {
  return (task.attempts ?? []).map(({ tier, effort, result, cost, started, ended, triage }) => {
    const agent = [tier, EFFORT[effort] ?? effort].filter(Boolean).join(":");
    const text = [agent, MARK[result], cost == null ? null : money(cost)].filter(Boolean).join(" ");
    const running = result === "running";
    let took = null;
    if (running) took = `running ${elapsed(started, now)}`;
    else if (ended) took = `took ${elapsed(started, Date.parse(ended))}`;
    const tip = started
      ? [`started ${new Date(started).toTimeString().slice(0, 5)}`, took].filter(Boolean).join(" · ")
      : "start time unknown";
    return { text: triage ? `${text} ${triage}` : text, tip, result, running };
  });
}

function statusLine(task, now, unlocked) {
  if (DONE.includes(task.status)) {
    if (task.merged && task.verified) return "merged + verified ✓";
    return task.cost == null ? "done ✓" : `done ✓ (${money(task.cost)})`;
  }
  if (task.status === "running" && task.started) return `running ${elapsed(task.started, now)}`;
  if (task.status === "pending" && unlocked.has(task.id) && !unmet(task)) return "unlocked!";
  return task.status;
}

function color(task) {
  if (DONE.includes(task.status)) return "teal";
  if (task.status === "running") return "cyan";
  if (task.status === "waiting") return "dim";
  if (task.status === "blocked") return FAILED.includes(task.attempts.at(-1)?.result) ? "red" : "amber";
  return "slate";
}

function node(task, now, unlocked) {
  const agent = [task.tier, task.effort].filter(Boolean).join(":");
  const status = statusLine(task, now, unlocked);
  const cost = task.cost == null ? null : money(task.cost);
  return {
    id: task.id,
    heading: [task.id, agent].filter(Boolean).join(" · "),
    status,
    cost: cost && !status.includes(cost) ? cost : null,
    color: color(task),
    worker: task.worker,
    tally: criteriaTally(task),
    chips: chips(task, now),
    pill: prPill(task),
    task,
  };
}

/** What a task's hover card says. `tip` is peekable()'s, for a task with no live agent. A report
 *  from an older kit has no summary. */
export function card(task, tip = null) {
  const tally = criteriaTally(task);
  return {
    criteria: tally?.recorded ? `Worker reports: ${tally.text}` : null,
    heading: [task.id, task.title].filter(Boolean).join(" · "),
    summary: task.summary ?? null,
    note: tip,
  };
}

// The pill of a task with a PR. `url` is null unless it is a web address: `open` would run a file.
function prPill(task) {
  if (!task.pr) return null;
  return {
    label: task.pr_number == null ? "PR" : `PR #${task.pr_number}`,
    url: /^https?:\/\//.test(task.pr) ? task.pr : null,
  };
}

/** What a task's box offers: {term} of its live agent to open, else the {tip} to show instead.
 *  `terminals` are Herdr's. */
export function peekable(task, terminals) {
  return isLive(task.term, terminals)
    ? { term: task.term, tip: null }
    : { term: null, tip: task.last_handoff_line || "no handoff yet" };
}

// ---- modals: what a click opens above the control room

export const BAR = 34; // the shell modal's title bar, in px

export const isLive = (term, terminals) =>
  Boolean(term) && terminals.some((t) => t.address === term && t.state !== "finished");

/** The openOverlay() spec for terminal `term` itself, under a title bar this mod draws. It is typed
 *  into like any pane. `keep` offers to give it a tab, for an agent that has no pane. */
export function shellModal(term, title, keep = false, task = null) {
  return {
    kind: "dialog",
    width: 0.92,
    height: 0.88,
    layout: {
      type: "column",
      children: [
        { type: "block", size: { px: BAR }, content: { mod: MOD, props: { bar: { term, title, keep, task } } } },
        { type: "block", content: { terminal: term } },
      ],
    },
  };
}

/** The dialog that reads `docs` (taskDocs() or specDocs()), showing `open` first. */
export function readerModal(title, docs, open, machine = null) {
  return { mod: MOD, kind: "dialog", width: 0.8, height: 0.9, props: { reader: { title, docs, open, machine } } };
}

export const can = (report, what) => Boolean(report.run.supports?.includes(what));

export const hasReviewSupport = (report) => can(report, "review");
export const hasFilesSupport = (report) => can(report, "files");

/** Whether the inspector gives `task` an Artifact tab, in place of its Diff tab. */
export const hasArtifactTab = (report, task) => hasFilesSupport(report) && hasArtifact(task);

/** The tab to show for `task` when `tab` was open, as a report may add or remove the Artifact tab. */
export function shownTab(report, task, tab) {
  if (hasArtifactTab(report, task)) return tab === "diff" ? "artifact" : tab;
  return tab === "artifact" ? "overview" : tab;
}

/** The needs-you bar's review cards, made from the tasks: `needs_you` never lists a review. */
export function reviewCards(report, terminals = []) {
  if (report?.v !== 1 || !hasReviewSupport(report)) return [];
  return report.tasks.map((task) => reviewCard(task, terminals)).filter(Boolean);
}

/** What the Merge confirmation adds, or null. A review never blocks a merge. */
export function mergeWarning(task, unsentCount = 0) {
  return [
    task?.review?.state === "running" ? "a review is still running" : null,
    unsentCount > 0 ? `${unsentCount} ${unsentCount === 1 ? "comment" : "comments"} not sent` : null,
  ].filter(Boolean).join(" · ") || null;
}

/** The run's spec, as a list for readerModal(). */
export const specDocs = (report) =>
  (report?.run?.spec ? [{ kind: "spec", label: "Spec", path: report.run.spec }] : []);

/** What can be read about a task. The diff needs a kit that has `hsk diff`; with per-file diffs, a task
 *  with an artifact shows its changes on the Artifact tab instead. */
export function taskDocs(report, task) {
  const file = (kind, label, path) => (path ? [{ kind, label, path }] : []);
  const diffs = can(report, "diff") && task.attempts?.length && !hasArtifactTab(report, task);
  return [
    ...file("brief", "Brief", task.brief),
    ...file("handoff", "Handoff", task.handoff),
    ...(diffs ? [{ kind: "diff", label: "Diff", tasksFile: report.run.tasks_file, id: task.id }] : []),
    ...specDocs(report),
  ];
}

// Each task action: its button, what it asks for in words (`ask`) or whether it only asks to confirm, and
// what a kit must say it supports.
const ACTIONS = {
  merge: { label: "Merge", confirm: true },
  passed: { label: "Gate passed", confirm: true, needs: "gate" },
  failed: { label: "Gate failed", confirm: true, needs: "gate" },
  answer: { label: "Answer", ask: "Your answer, sent to the worker word for word" },
  retry: { label: "Retry" },
  request: { label: "Request change", ask: "What to change on the open PR" },
  amend: { label: "Add to scope", ask: "What to add to this task's brief" },
  earlier: { label: "Run earlier", needs: "reorder" },
  later: { label: "Run later", needs: "reorder" },
  stop: { label: "Stop", confirm: true },
  escalate: { label: "Escalate", confirm: true },
};

const unstarted = (task) => task.status === "pending" && !task.attempts?.length && !task.pr;

/** The tasks a pending one can be moved before and after: {earlier, later} ids, null for none. A worker
 *  group moves as one, so its own members are stepped over. */
export function moves(report, task) {
  const order = report.tasks ?? [];
  const own = (t) => t.id === task.id || (task.worker != null && t.worker === task.worker);
  if (!unstarted(task) || order.some((t) => own(t) && !unstarted(t))) return { earlier: null, later: null };
  const first = order.findIndex(own);
  const last = order.findLastIndex(own);
  const before = order[first - 1];
  return {
    earlier: before && unstarted(before) ? before.id : null,
    later: order[last + 1]?.id ?? null,
  };
}

/** What can be done to a task now, each a command of the kit. Retry unblocks a task with no agent left, Stop
 *  ends an agent, Escalate moves a task with no PR up a tier. What cannot be taken back asks first. */
export function taskActions(report, task, terminals) {
  const { status } = task;
  const live = isLive(task.term, terminals);
  const paused = Boolean(report.run.paused);
  const tier = task.attempts?.length ? task.attempts.at(-1).tier ?? task.tier : null;
  const asked = (kind) => report.needs_you?.some((item) => item.kind === kind && item.task === task.id);
  const move = moves(report, task);
  const allowed = {
    merge: asked("merge"),
    passed: asked("gate"),
    failed: asked("gate"),
    answer: asked("answer"),
    request: Boolean(task.pr) && !task.merged && ["waiting", "blocked", "done"].includes(status),
    amend: unstarted(task),
    earlier: Boolean(move.earlier),
    later: Boolean(move.later),
    retry: status === "blocked" && !live && !paused,
    stop: status === "running" || (status === "blocked" && live),
    escalate: (status === "running" || status === "blocked") && !task.pr && !paused
      && Boolean(tier) && tier !== "opus",
  };
  return Object.entries(ACTIONS)
    .filter(([kind, { needs = kind }]) => allowed[kind] && can(report, needs))
    .map(([kind, { label, confirm = false, ask }]) => ({
      kind,
      task: task.id,
      label,
      confirm,
      ...(ask ? { ask } : {}),
      ...(move[kind] ? { anchor: move[kind] } : {}),
    }));
}

/** What a task's dialog can do and read. `coordinator` is null while none listens. */
export function taskContext(report, task, { terminals, machine = null }) {
  const { term, window_open } = report.run.coordinator ?? {};
  return {
    machine,
    tasksFile: report.run.tasks_file,
    coordinator: window_open === true && terminals.some((t) => t.address === term) ? term : null,
    actions: taskActions(report, task, terminals),
    docs: taskDocs(report, task),
  };
}

function group(g, tasks) {
  const folder = g.worktree?.replace(/\/+$/, "").split("/").at(-1);
  let label = [`worker ${g.worker}`, folder].filter(Boolean).join(" · ");
  if (g.pr_number != null) label += ` & PR #${g.pr_number}`;
  return { worker: g.worker, label, members: tasks.filter((t) => t.worker === g.worker).map((t) => t.id) };
}

/** {nodes, groups, edges, unsupported}. `unlocked` and `lit` are the ids diff() returned, for as long
 *  as the view flags them; `costs` are what costsAt() says to show while counting; `now` is in ms. */
export function graph(report, { now = Date.now(), unlocked = [], lit = [], costs = {} } = {}) {
  if (report.v !== 1) return { nodes: [], groups: [], edges: [], unsupported: true };
  const flagged = new Set(unlocked);
  const shining = new Set(lit);
  const tasks = new Map(report.tasks.map((t) => [t.id, t]));
  const edges = report.tasks.flatMap((task) =>
    task.needs.filter((n) => tasks.has(n.id)).map((need) => {
      const id = edgeId(need, task);
      return {
        id,
        from: need.id,
        to: task.id,
        dashed: need.at != null,
        label: need.at == null ? null : `@${need.at}`,
        met: need.met,
        lit: shining.has(id),
        animated: task.status === "running" || shining.has(id),
      };
    }));
  return {
    nodes: report.tasks.map((t) => node(t.id in costs ? { ...t, cost: costs[t.id] } : t, now, flagged)),
    groups: report.groups.map((g) => group(g, report.tasks)),
    edges,
    unsupported: false,
  };
}

/** What happened between two reports: {changed: task ids, unlocked: task ids, lit: edge ids}. */
export function diff(prev, next) {
  const out = { changed: [], unlocked: [], lit: [] };
  if (prev?.v !== 1 || next?.v !== 1) return out;
  const before = new Map(prev.tasks.map((t) => [t.id, t]));
  for (const task of next.tasks) {
    const old = before.get(task.id);
    if (!old) continue;
    if (old.status !== task.status) out.changed.push(task.id);
    const was = new Map(old.needs.map((n) => [edgeId(n, task), n.met]));
    const met = task.needs.filter((n) => n.met && was.get(edgeId(n, task)) === false);
    out.lit.push(...met.map((n) => edgeId(n, task)));
    if (met.length && task.status === "pending" && !unmet(task)) out.unlocked.push(task.id);
  }
  return out;
}

// ---- motion: the times are all in ms, and passed in

export const FLAG_MS = 5000;
export const COUNT_MS = 600;

/** The flags still held at `now`, plus what diff() just found, each for 5 s from then. */
export function hold(held, { unlocked, lit }, now) {
  const keep = (was = {}, ids) => Object.fromEntries([
    ...Object.entries(was).filter(([, until]) => until > now),
    ...ids.map((id) => [id, now + FLAG_MS]),
  ]);
  return { unlocked: keep(held?.unlocked, unlocked), lit: keep(held?.lit, lit) };
}

/** {unlocked: task ids, lit: edge ids} as graph() takes them. */
export function heldFlags(held, now) {
  const ids = (map = {}) => Object.keys(map).filter((id) => map[id] > now);
  return { unlocked: ids(held?.unlocked), lit: ids(held?.lit) };
}

/** From `from` to `to` over COUNT_MS, `elapsed` ms in. */
export function countUp(from, to, elapsed) {
  const t = Math.max(0, elapsed / COUNT_MS);
  return t < 1 ? from + (to - from) * t : to;
}

/** {task id: {from, to, at}}: the cost counts running after report `prev` became `next`. */
export function recount(counts, prev, next, now) {
  const before = new Map((prev?.tasks ?? []).map((t) => [t.id, t]));
  const out = {};
  for (const task of next.tasks ?? []) {
    const old = before.get(task.id);
    if (!old || task.cost == null) continue;
    const count = counts[task.id];
    if (old.cost !== task.cost) {
      const from = count ? countUp(count.from, count.to, now - count.at) : old.cost ?? 0;
      out[task.id] = { from, to: task.cost, at: now };
    } else if (count) out[task.id] = count;
  }
  return out;
}

/** {task id: cost to show} for the counts not yet done; empty once all are. */
export function costsAt(counts, now) {
  return Object.fromEntries(Object.entries(counts)
    .filter(([, c]) => now - c.at < COUNT_MS)
    .map(([id, c]) => [id, countUp(c.from, c.to, now - c.at)]));
}

/** A box's two colour layers: {base, over, top}, `over` showing while `top`. A new colour goes to
 *  the side that is hidden, so only `over`'s opacity has to change, which GPUI can ease. */
export function crossfade(layers, color) {
  if (!layers) return { base: color, over: color, top: false };
  if ((layers.top ? layers.over : layers.base) === color) return layers;
  return layers.top
    ? { base: color, over: layers.over, top: false }
    : { base: layers.base, over: color, top: true };
}

const inside = (path, folder) => path === folder || path.startsWith(`${folder}/`);
const parent = (path) => path.slice(0, path.lastIndexOf("/"));
const latest = (runs, key) => runs.reduce((a, b) => ((b[key] ?? "") > (a[key] ?? "") ? b : a));

// ---- machines: a report names terminals as its own machine does, Herdr prefixes another's

const onMachine = (term, machine) => (term && machine && !term.includes("/") ? `${machine}/${term}` : term);

/** `hsk runs` rows of `machine` (null: here), each with the `id` the app knows it by. */
export function localRuns(runs, machine) {
  return runs.map((run) => ({
    ...run,
    machine,
    id: machine ? `${machine}:${run.tasks_file}` : run.tasks_file,
    terms: run.terms.map((t) => onMachine(t, machine)),
    coordinator: run.coordinator && { ...run.coordinator, term: onMachine(run.coordinator.term, machine) },
  }));
}

/** A report read on `machine`, its terminals named as Herdr names them. */
export function localReport(report, machine) {
  if (!machine || report?.v !== 1) return report;
  const { coordinator } = report.run;
  return {
    ...report,
    run: { ...report.run, coordinator: coordinator && { ...coordinator, term: onMachine(coordinator.term, machine) } },
    tasks: report.tasks.map((t) => ({
      ...t,
      term: onMachine(t.term, machine),
      ...(t.review ? { review: { ...t.review, term: onMachine(t.review.term, machine) } } : {}),
    })),
  };
}

/** Whether a run may need the person: it is live, and lists something or has an agent blocked. */
export function wantsReport(run, terminals) {
  if (!run.live) return false;
  return run.needs_you > 0
    || terminals.some((t) => run.terms.includes(t.address) && t.status === "blocked" && t.state !== "finished");
}

/** {rows, seen}: the rows of run `id` not yet told, and `seen` with exactly that run's rows now. */
export function unseen(seen, id, rows) {
  const had = new Set(seen);
  return {
    rows: rows.filter((row) => !had.has(row.key)),
    seen: [...seen.filter((key) => !key.startsWith(`${id}|`)), ...rows.map((row) => row.key)],
  };
}

/** The run a space shows, or null: a live one, else its last finished one. `terminals` and `panes`
 *  are shaped like Herdr's. A space shows only its own machine's runs. */
export function matchRun(space, runs, terminals, panes) {
  const own = runs.filter((r) => (r.machine ?? null) === (space.machine ?? null));
  const tabs = new Set(space.tabs.map((t) => t.id));
  const mine = panes.filter((p) => tabs.has(p.tab));
  const live = new Set(terminals.map((t) => t.address));
  const here = new Set(mine.map((p) => p.terminal).filter((t) => live.has(t)));
  const cwds = mine.map((p) => p.cwd).filter(Boolean);
  const folders = (run) => [parent(parent(run.tasks_file)), ...run.repos, ...run.worktrees].filter(Boolean);
  const rules = [
    (run) => here.has(run.coordinator?.term),
    (run) => run.terms.some((t) => here.has(t)),
    (run) => folders(run).some((f) => cwds.some((c) => inside(c, f))),
  ];
  const pools = [
    [own.filter((r) => r.live), "changed_at"],
    [own.filter((r) => !r.live && r.finished_at), "finished_at"],
  ];
  for (const [pool, when] of pools) {
    for (const rule of rules) {
      const found = pool.filter(rule);
      if (found.length) return latest(found, when);
    }
  }
  return null;
}

/** "2h ago", for an ISO time and `now` in ms. */
export function timeAgo(iso, now) {
  const minutes = Math.floor((now - Date.parse(iso)) / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes}m ago`;
  if (minutes < 1440) return `${Math.floor(minutes / 60)}h ago`;
  return `${Math.floor(minutes / 1440)}d ago`;
}

// ---- ticker: the run's events, newest first

const agent = (e) => [e.tier, e.effort].filter(Boolean).join(":");

// The kinds with more to say than their name, each only when the line has what it says.
const SAID = {
  dispatched: (e) => e.tier && `dispatched ${agent(e)} (attempt ${e.attempt})`,
  handover: (e) => e.tier && `handover ${agent(e)} (attempt ${e.attempt})${e.cleared ? ", cleared" : ""}`,
  reported: (e) => e.status && `reported ${e.status}`,
  gate: (e) => e.result && `gate ${e.result}`,
  escalated: (e) => e.from && `escalated ${e.from} → ${e.to} (${e.triage})`,
};

/** One line of events.jsonl as {time, task, text}. */
export function tickerLine(event) {
  const { time, task, why, status, stage, step } = event;
  const name = event.event;
  const said = SAID[name]?.(event);
  const why1 = why ? String(why).split("\n")[0] : null;
  return {
    time: time ? new Date(time).toTimeString().slice(0, 8) : "",
    task: task ?? "",
    text: said || [name ?? status ?? stage ?? step ?? "event", why1].filter(Boolean).join(": "),
  };
}

// The tick's step record, and a bare stage line, repeat the event written beside them (within two
// lines: a merge after main CI writes `merged` between the two).
function echo(e, i, events) {
  const name = e.event ?? (e.status ? null : e.stage);
  if (!name || (e.event && !e.step)) return false;
  return events.slice(Math.max(0, i - 2), i + 3)
    .some((o) => o !== e && !o.step && o.event === name && o.task === e.task);
}

/** The rows of a report's `events` (newest first): [{key, time, task, text}]. A key is the line itself
 *  and how many like it are older, so it holds as newer lines arrive. */
export function ticker(events = []) {
  const seen = new Map();
  const keys = events.map((e) => JSON.stringify(e)).reverse().map((line) => {
    const n = seen.get(line) ?? 0;
    seen.set(line, n + 1);
    return `${n}|${line}`;
  }).reverse();
  return events.map((e, i) => (echo(e, i, events) ? null : { key: keys[i], ...tickerLine(e) }))
    .filter(Boolean).slice(0, 50);
}

// ---- needs you: what waits on the person, and what each button does about it. Each is a command of the kit,
// run on the run's machine with no coordinator and no tokens. A kit too old for one (its report's `supports`
// says) gets one sentence typed to its coordinator instead.

export const NOT_RUNNING = "Start the coordinator to act on this run.";
export const GO_ON = "Continue the run.";
export const UNFOLLOWED = "start the coordinator to go on with the run";

const oneLine = (text) => text.trim().split(/\s+/).join(" ");

/** The command that does `item`, or null for none: hsk's arguments, or tasks.py's after "tasks". `item.words`
 *  is what the person typed, `force` their yes to what hsk would not do without one. */
export function command({ kind, task, words: said, anchor, force }, tasksFile) {
  const words = said?.trim();
  const yes = force ? ["--yes"] : [];
  switch (kind) {
    case "resume": return ["resume", tasksFile];
    case "retry": return ["resume", tasksFile, task];
    case "pause": return ["pause", tasksFile];
    case "stoprun": return ["stop", tasksFile];
    case "stop":
    case "escalate": return [kind, tasksFile, task];
    case "merge": return ["merge", tasksFile, task, "--yes"];
    case "fix": return ["fix", tasksFile, task, "--yes", ...(words ? [`--note=${words}`] : [])];
    case "answer": return ["answer", tasksFile, task]; // the words go on stdin
    case "passed": return ["settle", tasksFile, task, "--gate-result", "pass"];
    case "failed": return ["settle", tasksFile, task, "--gate-result", "fail"];
    case "request": return words ? ["fix", tasksFile, task, `--request=${words}`, ...yes] : null;
    case "amend": return words ? ["tasks", "amend", tasksFile, task, `scope=${oneLine(words)}`] : null;
    case "earlier": return ["tasks", "reorder", tasksFile, task, "--before", anchor, "--yes",
      "--request", `Control room: run ${task} before ${anchor}`];
    case "later": return ["tasks", "reorder", tasksFile, task, "--after", anchor, "--yes",
      "--request", `Control room: run ${task} after ${anchor}`];
    default: return null;
  }
}

// The needs-you kinds every kit takes as a command; the others only when its report says so.
const ALWAYS = ["resume", "retry"];
const isDirect = (report, kind) =>
  ALWAYS.includes(kind) || (["merge", "fix", "answer", "gate"].includes(kind) && can(report, kind));

// After these there is nothing for a coordinator to go on with.
const QUIET = ["stop", "stoprun", "pause", "amend", "earlier", "later"];

/** Whether `error` is hsk asking for the person's yes, which `force` then gives. */
export const wantsYes = (item, error) =>
  item.kind === "request" && !item.force && /--yes only on the person's yes/.test(error ?? "");

/** Does `item` with hsk: {at} when it went (and `unfollowed` when no coordinator goes on from it), else {error}. `run` takes a command and gives its JSON (null
 *  where the kit is not installed) and what goes on its stdin. When work follows, `tell` types
 *  GO_ON to the coordinator; it is null while none listens. */
export async function perform(run, item, { tasksFile, tell = null }, now = Date.now) {
  const follows = !QUIET.includes(item.kind);
  try {
    const out = await run(command(item, tasksFile), item.kind === "answer" ? item.words : undefined);
    if (!out) return { error: "herdr-spec-kit is not installed on that machine." };
    if (["blocked", "trust", "dialog"].includes(out.event)) {
      return { error: String(out.say ?? out.why ?? out.msg ?? out.event).split("\n")[0] };
    }
    if (follows && tell) {
      const told = await tell(GO_ON);
      if (told.error) return { error: `the coordinator was not told to go on: ${told.error}` };
    }
    return { at: now(), ...(follows && !tell ? { unfollowed: true } : {}) };
  } catch (e) {
    return { error: String(e?.message ?? e) };
  }
}

const BUTTONS = { merge: "Merge", fix: "Fix", answer: "Answer", resume: "Resume", show: "Show agent", gate: "Check" };

/** What `item` types to the coordinator, or null for nothing. `text` is the person's answer. */
export function sentence(item, text) {
  const { kind, task, pr_number } = item;
  if (kind === "merge") return pr_number == null ? null : `Merge ${task}'s PR #${pr_number}.`;
  if (kind === "fix") return `${task}: send the code-review findings back to the worker and fix them.`;
  const answer = kind === "answer" ? text?.trim() : "";
  return answer ? `Answer for ${task}: ${answer}` : null;
}

/** A needs-you item's identity: the report's `since` moves, so it is no part of it. */
export function rowKey(file, { kind, task }) {
  return `${file}|${kind}:${task ?? ""}`;
}

/** `sent` without the items of `file` that the report no longer lists. */
export function pruneSent(sent, file, needsYou) {
  const listed = new Set(needsYou.map((item) => rowKey(file, item)));
  return Object.fromEntries(Object.entries(sent)
    .filter(([key]) => !key.startsWith(`${file}|`) || listed.has(key)));
}

function described(item, report) {
  const { kind, task, question, pr_number } = item;
  if (kind === "merge") return `${task} · PR #${pr_number} is ready to merge`;
  if (kind === "fix") return `${task} · the PR still fails its checks`;
  if (kind === "gate") return `${task} · ${question}`;
  if (kind === "answer") return question ? `${task} asks: ${question}` : `${task} is blocked`;
  if (kind === "show") return `${task} waits at a permission dialog`;
  return "The run is paused";
}

// One row per terminal Herdr calls blocked, unless the report already lists its task. Read from
// terminals(), not agents(): workers are sub-agents with no pane, which agents() leaves out.
function dialogs(report, terminals) {
  const blocked = new Map(terminals.filter((t) => t.status === "blocked" && t.state !== "finished")
    .map((t) => [t.address, t]));
  const listed = new Set(report.needs_you.map((item) => item.task));
  const holder = new Map(); // a worker's tasks share its terminal: the running one, else the last
  for (const task of report.tasks) {
    if (!blocked.has(task.term) || holder.get(task.term)?.status === "running") continue;
    holder.set(task.term, task);
  }
  return [...holder.values()].filter((task) => !listed.has(task.id)).map((task) =>
    ({ kind: "show", task: task.id, term: task.term, since: blocked.get(task.term).status_ms }));
}

const millis = (since) => (typeof since === "string" ? Date.parse(since) : since ?? Infinity);

/** {live, rows}: whether the coordinator can be told anything, and the bar's rows, oldest first. A row
 *  that is an hsk command (`direct`) needs no coordinator.
 *  `terminals` are Herdr's; `sent` is {rowKey: {pending} | {at} | {error}}. */
export function needsRows(report, { terminals, sent = {}, file }) {
  if (report?.v !== 1) return { live: false, rows: [] };
  const { term, window_open } = report.run.coordinator ?? {};
  const live = window_open === true && terminals.some((t) => t.address === term);
  const tasks = new Map(report.tasks.map((t) => [t.id, t]));
  const rows = [...report.needs_you, ...dialogs(report, terminals)]
    .sort((a, b) => millis(a.since) - millis(b.since))
    .map((found) => {
      const item = { ...found, pr_number: tasks.get(found.task)?.pr_number ?? null };
      const key = rowKey(file, item);
      const acts = item.kind !== "show";
      const direct = isDirect(report, item.kind);
      const tally = tasks.has(item.task) ? criteriaTally(tasks.get(item.task)) : null;
      const deaf = acts && !direct && !live;
      const was = acts ? sent[key] : undefined;
      return {
        ...item,
        key,
        button: BUTTONS[item.kind],
        text: described(item, report),
        // What the worker says it checked, for the person about to decide.
        note: ["merge", "gate"].includes(item.kind) && tally ? `Worker reports: ${tally.text}` : null,
        sent: was ?? null,
        direct,
        disabled: deaf || Boolean(was?.pending || was?.at),
        tooltip: deaf ? NOT_RUNNING : null,
      };
    });
  return { live, rows };
}

/** Sends `text` to terminal `term`: {at} when it went, else {error}. `hc` is Herdr's. */
export async function deliver(hc, term, text, now = Date.now) {
  try {
    const r = await hc(["send", term, "--", text]);
    if (r.code === 0) return { at: now() };
    return { error: r.stderr.trim().split("\n").at(-1) || `hc send exited ${r.code}` };
  } catch (e) {
    return { error: String(e?.message ?? e) };
  }
}

/** Whether this copy's tab is the shown one. `tab` is the shown tab, `own` the tab this copy opened
 *  in (null if unknown). A copy docked by a layout has no pane in panes(), so it counts as shown. */
export function tabShown(panes, tab, own) {
  const tabs = panes.filter((p) => p.mod === MOD).map((p) => p.tab);
  if (!tabs.length) return true;
  if (tabs.includes(own) ? tab !== own : !tabs.includes(tab)) return false;
  return !panes.some((p) => p.tab === tab && p.zoomed && p.mod !== MOD);
}
