import { test } from "node:test";
import assert from "node:assert/strict";
import { localRuns, localReport, wantsReport, unseen, matchRun, needsRows } from "../model.js";

const FILE = "/home/u/demo/plans/demo-tasks.md";
const row = {
  key: "demo", tasks_file: FILE, live: true, needs_you: 0, terms: ["t2"], repos: ["/home/u/demo"],
  worktrees: [], changed_at: "2026-01-05T10:00:00Z", coordinator: { term: "t1", window_open: true },
};

test("another machine's runs name their terminals as Herdr does", () => {
  const [run] = localRuns([row], "box");
  assert.equal(run.id, `box:${FILE}`);
  assert.deepEqual(run.terms, ["box/t2"]);
  assert.equal(run.coordinator.term, "box/t1");
  const [here] = localRuns([row], null);
  assert.equal(here.id, FILE);
  assert.deepEqual(here.terms, ["t2"]);
});

test("a space shows only its own machine's runs", () => {
  const runs = [...localRuns([row], "box"), ...localRuns([row], null)];
  const panes = [{ tab: "tab", terminal: null, cwd: "/home/u/demo" }];
  const space = (machine) => ({ machine, tabs: [{ id: "tab" }] });
  assert.equal(matchRun(space("box"), runs, [], panes).id, `box:${FILE}`);
  assert.equal(matchRun(space(null), runs, [], panes).id, FILE);
  assert.equal(matchRun(space("other"), runs, [], panes), null);
});

test("a remote report's coordinator and tasks match Herdr's terminals", () => {
  const report = localReport({
    v: 1,
    run: { coordinator: { term: "t1", window_open: true } },
    tasks: [{ id: "T1", term: "t2", status: "running", pr_number: null }],
    needs_you: [{ kind: "resume", task: null, since: "2026-01-05T10:00:00Z" }],
  }, "box");
  const terminals = [{ address: "box/t1" }, { address: "box/t2", status: "blocked", status_ms: 0 }];
  const { live, rows } = needsRows(report, { terminals, file: "f" });
  assert.equal(live, true);
  assert.deepEqual(rows.map((r) => [r.kind, r.term]), [["show", "box/t2"], ["resume", undefined]]);
});

test("only a live run that lists something or has a blocked agent is read", () => {
  const [run] = localRuns([row], "box");
  const blocked = [{ address: "box/t2", status: "blocked" }];
  assert.equal(wantsReport(run, []), false);
  assert.equal(wantsReport(run, [{ address: "t2", status: "blocked" }]), false); // this computer's t2
  assert.equal(wantsReport(run, blocked), true);
  assert.equal(wantsReport({ ...run, needs_you: 1 }, []), true);
  assert.equal(wantsReport({ ...run, needs_you: 1, live: false }, blocked), false);
});

test("each row is told once, and again if it goes and comes back", () => {
  const rows = [{ key: "a|merge:T1" }];
  const first = unseen(["b|resume:"], "a", rows);
  assert.deepEqual(first.rows, rows);
  assert.deepEqual(unseen(first.seen, "a", rows).rows, []);
  const gone = unseen(first.seen, "a", []);
  assert.deepEqual(gone.seen, ["b|resume:"]); // another run's rows are kept
  assert.deepEqual(unseen(gone.seen, "a", rows).rows, rows);
});
