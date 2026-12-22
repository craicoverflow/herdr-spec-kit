import { test } from "node:test";
import assert from "node:assert/strict";
import {
  progress, runSections, sessions, coordinatorTerm, runFolder, runPrompt, workPrompt, startArgs, dependents,
} from "../work.js";
import { neighbour, reveal } from "../layout.js";

test("progress counts the tasks and the cost", () => {
  const tasks = ["done", "accepted", "running", "blocked", "pending"].map((status) => ({ status }));
  assert.equal(progress({ run: { cost: 3.2 }, tasks }), "2/5 done · 1 running · 1 blocked · $3.20");
  assert.equal(progress({ run: { cost: null }, tasks: [] }), "0/0 done");
});

test("the rail lists every run once, a stopped one too", () => {
  const run = (id, more) => ({ id, live: false, finished_at: null, needs_you: 0, ...more });
  const runs = [run("a", { live: true }), run("b", { needs_you: 1 }), run("c"), run("d", { finished_at: "x", needs_you: 1 })];
  assert.deepEqual(runSections(runs).map((s) => [s.title, s.runs.map((r) => r.id)]),
    [["Needs you", ["b"]], ["Running", ["a"]], ["Stopped", ["c"]], ["Finished", ["d"]]]);
  assert.deepEqual(runSections([]), []);
});

test("agents: those started here, and any that waits, but none a run shows", () => {
  const room = { "hsk.room": "1" };
  const terminals = [{ address: "t1", labels: room, title: "Idea" }, { address: "t2", labels: room, state: "finished" },
    { address: "t3", labels: { ...room, "hsk.for": "p" } }, { address: "t4", labels: room }, { address: "t5" }];
  const agents = [{ address: "t6", status: "blocked", space_name: "app", title: "fix" }, { address: "t7", status: "blocked" },
    { address: "t8", status: "working" }];
  const runs = [{ terms: ["t7"], coordinator: { term: "t4" } }];
  assert.deepEqual(sessions(terminals, agents, runs).map((s) => [s.term, s.label]), [["t1", "Idea"], ["t6", "app · fix"]]);
});

test("the coordinator is the report's, else the one started here for this run on this machine", () => {
  const report = { run: { key: "p", coordinator: { term: "t1" } } };
  const labels = { "hsk.for": "p" };
  assert.equal(coordinatorTerm(report, [{ address: "t1" }, { address: "t2", labels }]), "t1");
  assert.equal(coordinatorTerm(report, [{ address: "t2", labels }]), "t2");
  assert.equal(coordinatorTerm(report, [{ address: "vps/t2", labels }]), null);
  assert.equal(coordinatorTerm(report, [{ address: "vps/t2", labels }], "vps"), "vps/t2");
  assert.equal(coordinatorTerm(report, [{ address: "t2", labels, state: "finished" }]), null);
});

test("starting an agent: its folder, first message and hc arguments", () => {
  assert.equal(runFolder("/w/plans/p-tasks.md"), "/w");
  assert.equal(runPrompt("/w/plans/p-tasks.md"), "/herdr-spec-kit:run /w/plans/p-tasks.md");
  assert.equal(workPrompt(" add login "), "/herdr-spec-kit:interview add login");
  assert.deepEqual(startArgs({ argv: ["claude", "x"], folder: "/w", machine: "vps", key: "p" }),
    ["run", "--bg", "--json", "--keep", "--no-parent", "--cwd", "/w", "--label", "hsk.room=1", "--label", "hsk.for=p",
      "--on", "vps", "--", "claude", "x"]);
});

test("dependents are the tasks that need one", () => {
  const tasks = [{ id: "T1", needs: [] }, { id: "T2", needs: [{ id: "T1" }] }];
  assert.deepEqual(dependents({ tasks }, tasks[0]), ["T2"]);
});

test("an arrow goes to the nearest box that way, and stays put at an edge", () => {
  const box = (x, y) => ({ x, y, w: 100, h: 50 });
  const boxes = { a: box(0, 0), b: box(200, 0), c: box(200, 100), d: box(400, 0) };
  assert.equal(neighbour(boxes, "a", "right"), "b");
  assert.equal(neighbour(boxes, "b", "down"), "c");
  assert.equal(neighbour(boxes, "c", "left"), "a");
  assert.equal(neighbour(boxes, "a", "left"), null);
});

test("reveal moves the view only when the box is outside it", () => {
  const size = { width: 500, height: 300 };
  const view = { x: 0, y: 0, zoom: 1 };
  assert.deepEqual(reveal(view, { x: 100, y: 100, w: 100, h: 50 }, size), { x: 0, y: 0, zoom: 1 });
  assert.equal(reveal(view, { x: 600, y: 100, w: 100, h: 50 }, size).x, -224);
  assert.equal(reveal(view, { x: -50, y: 100, w: 100, h: 50 }, size).x, 74);
});
