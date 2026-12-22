import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  card, graph, diff, matchRun, timeAgo, tabShown, peekable, shellModal, MOD,
  taskActions, taskDocs, taskContext, criteriaTally, moves,
  reviewCards, hasReviewSupport, hasFilesSupport, localReport, hasArtifactTab, shownTab,
} from "../model.js";

const load = (name) => JSON.parse(readFileSync(new URL(`../fixtures/${name}.json`, import.meta.url)));
const FIXTURES = ["empty", "mockup", "mockup-prev", "30-task", "finished", "paused"];
const byId = (list) => Object.fromEntries(list.map((x) => [x.id, x]));
const keys = (o) => Object.keys(o).sort();

test("every fixture is a full v 1 report", () => {
  const full = load("mockup");
  for (const name of FIXTURES) {
    const r = load(name);
    assert.equal(r.v, 1, name);
    assert.deepEqual(keys(r), keys(full), name);
    assert.deepEqual(keys(r.run), keys(full.run), name);
    for (const t of r.tasks) assert.deepEqual(keys(t), keys(full.tasks[0]), `${name} ${t.id}`);
    for (const g of r.groups) assert.deepEqual(keys(g), keys(full.groups[0]), name);
  }
});

test("the 30-task fixture has every status and 12 or more edges into running tasks", () => {
  const r = load("30-task");
  assert.equal(r.tasks.length, 30);
  assert.deepEqual([...new Set(r.tasks.map((t) => t.status))].sort(),
    ["accepted", "blocked", "done", "pending", "running", "waiting"]);
  assert.ok(graph(r).edges.filter((e) => e.animated).length >= 12);
});

test("the mockup's headings, status lines, colours and group label", () => {
  const g = graph(load("mockup"));
  const nodes = byId(g.nodes);
  assert.deepEqual(g.nodes.map((n) => [n.heading, n.status, n.color]), [
    ["T1 · haiku:low", "done ✓ ($0.02)", "teal"],
    ["T2 · sonnet:medium", "merged + verified ✓", "teal"],
    ["T3 · haiku:low", "done ✓ ($0.03)", "teal"],
    ["T4 · sonnet:high", "pending", "slate"],
  ]);
  assert.equal(nodes.T1.worker, "W1");
  assert.deepEqual(g.groups, [{ worker: "W1", label: "worker W1 · demo-W1 & PR #87", members: ["T1", "T2"] }]);
  assert.equal(g.unsupported, false);
});

test("a group label omits the parts that are null", () => {
  const r = load("mockup");
  r.groups[0].worktree = null;
  r.groups[0].pr_number = null;
  assert.equal(graph(r).groups[0].label, "worker W1");
});

test("dashed edges carry their pill", () => {
  const edges = byId(graph(load("mockup")).edges);
  assert.deepEqual(keys(edges), ["T1>T3", "T2>T4", "T3>T4"]);
  assert.deepEqual([edges["T2>T4"].from, edges["T2>T4"].to], ["T2", "T4"]);
  assert.deepEqual([edges["T2>T4"].dashed, edges["T2>T4"].label], [true, "@verified"]);
  assert.deepEqual([edges["T3>T4"].dashed, edges["T3>T4"].label], [false, null]);
});

test("running counts from started; waiting, blocked and failed have their colours", () => {
  const r = load("30-task");
  const now = Date.parse("2026-01-05T10:22:05Z");
  const nodes = byId(graph(r, { now }).nodes);
  assert.deepEqual([nodes.T7.status, nodes.T7.color], ["running 2m5s", "cyan"]);
  assert.deepEqual([nodes.T12.status, nodes.T12.color], ["waiting", "dim"]);
  assert.deepEqual([nodes.T13.status, nodes.T13.color], ["blocked", "amber"]);
  assert.deepEqual([nodes.T14.status, nodes.T14.color], ["blocked", "red"]);
});

test("diff marks T4 unlocked and its two edges lit", () => {
  const prev = load("mockup-prev");
  const next = load("mockup");
  const d = diff(prev, next);
  assert.deepEqual(d, { changed: ["T3"], unlocked: ["T4"], lit: ["T2>T4", "T3>T4"] });
  const g = graph(next, d);
  assert.equal(byId(g.nodes).T4.status, "unlocked!");
  assert.deepEqual(g.edges.filter((e) => e.lit && e.animated).map((e) => e.id), ["T2>T4", "T3>T4"]);
  assert.deepEqual(diff(next, next), { changed: [], unlocked: [], lit: [] });
  assert.deepEqual(diff(null, next), { changed: [], unlocked: [], lit: [] });
});

test("unlocked! needs both the flag and every need met", () => {
  const nodes = byId(graph(load("mockup-prev"), { unlocked: ["T4"] }).nodes);
  assert.equal(nodes.T4.status, "pending");
});

test("a report with another version is unsupported", () => {
  const g = graph({ ...load("mockup"), v: 2 });
  assert.deepEqual(g, { nodes: [], groups: [], edges: [], unsupported: true });
});

const run = (key, extra = {}) => ({
  key, tasks_file: `/w/${key}/plans/${key}-tasks.md`, repos: [], worktrees: [], terms: [],
  coordinator: { term: null }, live: true, changed_at: "2026-01-05T10:00:00Z", finished_at: null, ...extra,
});
const space = { tabs: [{ id: "tab1" }] };
const terminals = [{ address: "t1" }, { address: "t2" }, { address: "t9" }];
const panes = [
  { terminal: "t1", tab: "tab1", cwd: "/w/c/src" },
  { terminal: null, tab: "tab1", cwd: null },
  { terminal: "t2", tab: "tab1", cwd: "/elsewhere" },
  { terminal: "t9", tab: "other", cwd: "/w/other" },
];
const match = (runs) => matchRun(space, runs, terminals, panes)?.key ?? null;

test("matchRun tries the coordinator, then terms, then folders", () => {
  const a = run("a", { coordinator: { term: "t2" } });
  const b = run("b", { terms: ["t1"] });
  const c = run("c");
  assert.equal(match([c, b, a]), "a");
  assert.equal(match([c, b]), "b");
  assert.equal(match([c]), "c");
});

test("matchRun matches the spec folder, a repo or a worktree, and only this space's panes", () => {
  assert.equal(match([run("x", { repos: ["/w/c"] })]), "x");
  assert.equal(match([run("x", { worktrees: ["/elsewhere"] })]), "x");
  assert.equal(match([run("x", { repos: ["/w/c/sr"] })]), null);
  assert.equal(match([run("other", { coordinator: { term: "t9" }, terms: ["t9"] })]), null);
  assert.equal(match([]), null);
});

test("among several matches the latest changed live run wins, then the latest finished", () => {
  const at = (key, live, changed_at, finished_at = null) =>
    run(key, { terms: ["t1"], live, changed_at, finished_at });
  const old = at("old", true, "2026-01-05T10:00:00Z");
  const recent = at("recent", true, "2026-01-05T11:00:00Z");
  const done = at("done", false, "2026-01-05T12:00:00Z", "2026-01-05T12:00:00Z");
  const earlier = at("earlier", false, "2026-01-05T13:00:00Z", "2026-01-05T09:00:00Z");
  assert.equal(match([done, old, recent]), "recent");
  assert.equal(match([earlier, done]), "done");
});

test("a box shows its cost once: on its own line unless the status carries it", () => {
  const costs = byId(graph(load("mockup")).nodes);
  assert.equal(costs.T1.cost, null); // "done ✓ ($0.02)" has it
  assert.equal(costs.T2.cost, "$0.11"); // "merged + verified ✓" does not
  assert.equal(costs.T4.cost, null);
});

test("matchRun prefers any live match over a finished one an earlier rule finds", () => {
  const old = run("old", { coordinator: { term: "t1" }, live: false, finished_at: "2026-01-05T09:00:00Z" });
  const now = run("now", { terms: ["t1"] });
  assert.equal(match([old, now]), "now");
  assert.equal(match([old]), "old");
});

test("matchRun takes no stopped, unfinished run, and nothing for a space on another machine", () => {
  assert.equal(match([run("idle", { terms: ["t1"], live: false })]), null);
  assert.equal(matchRun({ ...space, machine: "box" }, [run("c")], terminals, panes), null);
});

test("timeAgo counts in whole minutes, hours, then days", () => {
  const now = Date.parse("2026-01-05T12:00:00Z");
  const ago = (s) => timeAgo(new Date(now - s * 1000).toISOString(), now);
  assert.equal(ago(-5), "just now");
  assert.equal(ago(59), "just now");
  assert.equal(ago(60), "1m ago");
  assert.equal(ago(3599), "59m ago");
  assert.equal(ago(7200), "2h ago");
  assert.equal(ago(86400 * 3 + 5), "3d ago");
});

test("tabShown is false only while the tab holding this copy is not the shown one", () => {
  const open = [{ mod: MOD, tab: "tab1" }, { mod: MOD, tab: "tab2" }, { terminal: "t1", tab: "tab3" }];
  assert.equal(tabShown(open, "tab1", "tab1"), true);
  assert.equal(tabShown(open, "tab2", "tab1"), false); // the other copy shows, not this one
  assert.equal(tabShown(open, "tab3", "tab1"), false);
  assert.equal(tabShown(open, "tab2", null), true); // own tab unknown: any copy's tab
  assert.equal(tabShown(open, "tab3", null), false);
  assert.equal(tabShown(open, "tab2", "gone"), true); // the pane moved
  assert.equal(tabShown([{ terminal: "t1", tab: "tab3" }], "tab3", null), true); // docked by a layout
});

test("a pane zoomed over this copy hides it", () => {
  const panes = [{ mod: MOD, tab: "tab1", zoomed: false }, { terminal: "t1", tab: "tab1", zoomed: true }];
  assert.equal(tabShown(panes, "tab1", "tab1"), false);
});

test("a task with a live terminal is peeked at, and has no tooltip", () => {
  const task = { term: "t2", last_handoff_line: "did a thing" };
  assert.deepEqual(peekable(task, [{ address: "t2", state: "live" }]), { term: "t2", tip: null });
});

test("a task with no live agent shows its last handoff line, or that there is none", () => {
  const task = { term: "t2", last_handoff_line: "**Noticed but not done:** nothing" };
  const stands = { term: null, tip: "**Noticed but not done:** nothing" };
  assert.deepEqual(peekable(task, []), stands);
  assert.deepEqual(peekable(task, [{ address: "t2", state: "finished" }]), stands);
  assert.deepEqual(peekable({ term: null, last_handoff_line: null }, [{ address: "t2" }]),
    { term: null, tip: "no handoff yet" });
});

test("a task with a PR has a pill, which opens only a web address", () => {
  const pill = (pr, pr_number) => graph({ v: 1, groups: [], tasks:
    [{ id: "T1", status: "done", needs: [], attempts: [], pr, pr_number }] }).nodes[0].pill;
  const url = "https://github.com/example/repo/pull/87";
  assert.deepEqual(pill(url, 87), { label: "PR #87", url });
  assert.deepEqual(pill("/tmp/example/run.command", null), { label: "PR", url: null });
  assert.equal(pill(null, null), null);
});

test("a hover card names the task and says what it is for", () => {
  assert.deepEqual(card({ id: "T3", title: "Add the report", summary: "Writes it, so that it shows." }),
    { heading: "T3 · Add the report", summary: "Writes it, so that it shows.", note: null, criteria: null });
  assert.deepEqual(card({ id: "T3", title: null }, "no handoff yet"),
    { heading: "T3", summary: null, note: "no handoff yet", criteria: null });
});

test("a shell modal is the terminal itself, typeable, under a title bar", () => {
  const spec = shellModal("box/t2", "T1 · Login", true);
  assert.equal(spec.kind, "dialog");
  assert.deepEqual(spec.layout.children.map((c) => c.content), [
    { mod: MOD, props: { bar: { term: "box/t2", title: "T1 · Login", keep: true, task: null } } },
    { terminal: "box/t2" },
  ]);
});

test("a shell with a tab of its own offers none", () => {
  assert.equal(shellModal("t1", "Coordinator").layout.children[0].content.props.bar.keep, false);
});

const REPORT = {
  run: { coordinator: { term: "t1", window_open: true }, supports: ["retry", "stop", "escalate", "diff"],
    spec: "/w/specs/p-spec.md", tasks_file: "/w/plans/p-tasks.md", paused: false },
};
const TASK = { id: "T1", status: "running", term: "t2", tier: "haiku", pr: null, brief: "/w/plans/p-briefs/T1.md",
  handoff: null, attempts: [{ tier: "haiku" }] };
const LIVE = [{ address: "t1" }, { address: "t2" }];
const kinds = (task, report = REPORT, terminals = LIVE) =>
  taskActions(report, task, terminals).map((a) => a.kind);

test("each task action is offered only where hsk would take it", () => {
  assert.deepEqual(kinds(TASK), ["stop", "escalate"]);
  assert.deepEqual(kinds({ ...TASK, status: "blocked", term: null }), ["retry", "escalate"]);
  assert.deepEqual(kinds({ ...TASK, status: "blocked" }), ["stop", "escalate"]);
  assert.deepEqual(kinds({ ...TASK, pr: "https://x/pull/1" }), ["stop"]);
  assert.deepEqual(kinds({ ...TASK, attempts: [{ tier: "opus" }] }), ["stop"]);
  assert.deepEqual(kinds({ ...TASK, status: "done" }), []);
  assert.deepEqual(kinds({ ...TASK, status: "pending", term: null, attempts: [] }), []);
  const paused = { run: { ...REPORT.run, paused: true } };
  assert.deepEqual(kinds({ ...TASK, status: "blocked", term: null }, paused), []);
  assert.deepEqual(kinds(TASK, { run: { ...REPORT.run, supports: undefined } }), []); // an older kit
});

test("which task actions ask first", () => {
  assert.deepEqual(taskActions(REPORT, TASK, LIVE).map((a) => [a.kind, a.task, a.confirm]),
    [["stop", "T1", true], ["escalate", "T1", true]]);
  const [retry] = taskActions(REPORT, { ...TASK, status: "blocked", term: null }, LIVE);
  assert.deepEqual([retry.kind, retry.confirm], ["retry", false]);
});

test("a task's documents: what it has, the diff once it started, and the spec", () => {
  assert.deepEqual(taskDocs(REPORT, TASK).map((d) => d.kind), ["brief", "diff", "spec"]);
  assert.deepEqual(taskDocs(REPORT, TASK)[1],
    { kind: "diff", label: "Diff", tasksFile: "/w/plans/p-tasks.md", id: "T1" });
  assert.deepEqual(taskDocs({ run: { spec: null } }, { id: "T1", attempts: [] }), []);
});

test("a task's actions need no coordinator, only the run's tasks file", () => {
  assert.equal(taskContext(REPORT, TASK, { terminals: LIVE }).coordinator, "t1");
  assert.equal(taskContext(REPORT, TASK, { terminals: [{ address: "t2" }] }).coordinator, null);
  const alone = taskContext(REPORT, TASK, { terminals: [{ address: "t2" }] });
  assert.equal(alone.tasksFile, "/w/plans/p-tasks.md");
  assert.deepEqual(alone.actions.map((a) => a.kind), ["stop", "escalate"]);
});

const FULL = { run: { ...REPORT.run, supports: ["merge", "gate", "answer", "request", "amend", "reorder"] } };

test("the tally counts the worker's results; anything unknown was not checked", () => {
  assert.equal(criteriaTally({}), null); // an older kit
  assert.equal(criteriaTally({ criteria: null }), null);
  const tally = criteriaTally({ criteria: [{ result: "pass" }, { result: "fail" }, { result: "not_checked" }, { result: "?" }] });
  assert.deepEqual([tally.text, tally.short, tally.recorded], ["1 pass, 1 fail, 2 not checked", "1✓ 1✗ 2○", true]);
  assert.equal(criteriaTally({ criteria: [{ result: "not_checked" }] }).recorded, false);
});

test("a pending task can be moved past its neighbours, its worker group as one", () => {
  const t = (id, status, worker = null) => ({ id, status, worker, attempts: [], pr: null });
  const report = { tasks: [t("T1", "done"), t("T2", "pending", "W1"), t("T3", "pending", "W1"), t("T4", "pending")] };
  const of = (i) => moves(report, report.tasks[i]);
  assert.deepEqual(of(1), { earlier: null, later: "T4" });
  assert.deepEqual(of(2), { earlier: null, later: "T4" });
  assert.deepEqual(of(3), { earlier: "T3", later: null });
  assert.deepEqual(of(0), { earlier: null, later: null });
});

test("merge, gate and answer are offered where the report asks for them; words where they are needed", () => {
  const report = (kind) => ({ ...FULL, needs_you: [{ kind, task: "T1" }] });
  const done = { ...TASK, status: "done", term: null, pr: "https://x/pull/1" };
  assert.deepEqual(kinds(done, report("merge")), ["merge", "request"]);
  assert.deepEqual(kinds({ ...done, merged: "x" }, FULL), []);
  assert.deepEqual(kinds({ ...TASK, status: "waiting" }, report("gate")), ["passed", "failed"]);
  const [answer] = taskActions(report("answer"), { ...TASK, status: "blocked" }, LIVE);
  assert.equal(answer.kind, "answer");
  assert.ok(answer.ask);
  assert.deepEqual(kinds({ ...TASK, status: "pending", attempts: [] }, FULL), ["amend"]);
});

// review.json is a newer kit's report: its run and tasks have keys the FIXTURES above do not.
const supporting = (r, ...without) =>
  ({ ...r, run: { ...r.run, supports: r.run.supports.filter((s) => !without.includes(s)) } });

test("the Diff tab goes only from an artifact task on a kit with per-file diffs", () => {
  const r = load("review");
  const kinds = (report, task) => taskDocs(report, { ...task, brief: "/b.md", handoff: "/h.md" }).map((d) => d.kind);
  const tasks = byId(r.tasks);
  assert.deepEqual(kinds(r, tasks.T2), ["brief", "handoff", "spec"]);
  assert.deepEqual(kinds(supporting(r, "files"), tasks.T2), ["brief", "handoff", "diff", "spec"]);
  // No artifact yet, so there is no Artifact tab to take its place.
  assert.deepEqual(kinds(r, { ...tasks.T1, status: "running" }), ["brief", "handoff", "diff", "spec"]);
  assert.equal(hasFilesSupport(r), true);
  assert.equal(hasFilesSupport(supporting(r, "files")), false);
});

test("a kit without review has no review support and no cards", () => {
  const r = load("review");
  assert.equal(hasReviewSupport(r), true);
  assert.equal(hasReviewSupport(supporting(r, "review")), false);
  assert.deepEqual(reviewCards(supporting(r, "review")), []);
  assert.deepEqual(reviewCards(load("mockup")), []); // no supports at all
  assert.deepEqual(reviewCards({ ...r, v: 2 }), []);
  assert.deepEqual(reviewCards(null), []);
});

test("the review fixture has each review state and yields its cards", () => {
  const r = load("review");
  assert.equal(r.v, 1);
  assert.deepEqual(r.tasks.map((t) => t.review?.state ?? null), [null, "done", "running", "failed", null]);
  const needs = structuredClone(r.needs_you);
  const done = "T2 · review by opus:medium: 2 blockers, 1 suggestion";
  const failed = "T4 · review by claude sonnet failed: timed out after 20 minutes";
  assert.deepEqual(reviewCards(r).map((c) => [c.kind, c.text]), [["review-done", done], ["review-failed", failed]]);
  assert.deepEqual(reviewCards(r, [{ address: "t99", status: "blocked" }]).map((c) => [c.kind, c.task]),
    [["review-done", "T2"], ["review-dialog", "T3"], ["review-failed", "T4"]]);
  assert.deepEqual(r.needs_you, needs);
  assert.equal(graph(r).nodes.length, 5);
});

test("another machine's reviewer is found by the name Herdr gives it", () => {
  const r = localReport(load("review"), "box");
  const cards = reviewCards(r, [{ address: "box/t99", status: "blocked" }]);
  assert.equal(cards.find((c) => c.kind === "review-dialog").term, "box/t99");
  assert.equal(byId(r.tasks).T1.review, null);
  assert.equal("review" in localReport(load("mockup"), "box").tasks[0], false);
});

test("an artifact task's tabs follow the report: Artifact for Diff, and back to Overview without one", () => {
  const r = load("review");
  const { T1, T5 } = byId(r.tasks);
  assert.equal(hasArtifactTab(r, T1), true);
  assert.equal(hasArtifactTab(r, T5), false);
  assert.equal(hasArtifactTab(supporting(r, "files"), T1), false);
  assert.equal(shownTab(r, T1, "diff"), "artifact");
  assert.equal(shownTab(r, T1, "brief"), "brief");
  assert.equal(shownTab(r, T5, "artifact"), "overview");
  assert.equal(shownTab(supporting(r, "files"), T1, "diff"), "diff");
});
