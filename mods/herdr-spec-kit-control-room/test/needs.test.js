import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import {
  sentence, needsRows, rowKey, pruneSent, deliver, command, perform, GO_ON, NOT_RUNNING, wantsYes,
  mergeWarning,
} from "../model.js";

const load = (name) => JSON.parse(readFileSync(new URL(`../fixtures/${name}.json`, import.meta.url)));
const FILE = "/tmp/example/demo/plans/demo-tasks.md";
const at = (minute) => `2026-01-05T10:${minute}:00Z`;
const task = (id, more = {}) => ({ id, pr_number: null, term: null, status: "running", ...more });
const need = (kind, id, since, more = {}) =>
  ({ kind, task: id, pr: null, question: null, since, ...more });
const report = (more = {}) => ({
  v: 1,
  run: { coordinator: { term: "t1", window_open: true } },
  tasks: [task("T1", { pr_number: 87 }), task("T2", { term: "t2" }), task("T3")],
  needs_you: [],
  ...more,
});
const TERMINALS = [{ address: "t1" }, { address: "t2" }];
const rows = (r, { terminals = TERMINALS, sent } = {}) =>
  needsRows(r, { terminals, sent, file: FILE });
// Herdr's terminals() with t2 reporting `status`, since minute `since`.
const reporting = (status, since = null, address = "t2") => [{ address: "t1" },
  { address, state: "live", status, status_ms: since == null ? null : Date.parse(at(since)) }];

test("each button's sentence, character for character", () => {
  assert.equal(sentence({ kind: "merge", task: "T3", pr_number: 87 }), "Merge T3's PR #87.");
  assert.equal(sentence({ kind: "fix", task: "T3" }),
    "T3: send the code-review findings back to the worker and fix them.");
  assert.equal(sentence({ kind: "answer", task: "T3" }, "use sqlite"), "Answer for T3: use sqlite");
  for (const kind of ["resume", "retry", "stop", "escalate"]) {
    assert.equal(sentence({ kind, task: "T3" }), null); // an hsk command, not a sentence
  }
});

test("an answer is trimmed, and an empty one sends nothing", () => {
  const item = { kind: "answer", task: "T3" };
  assert.equal(sentence(item, "  yes \n"), "Answer for T3: yes");
  for (const text of ["", "   ", "\n\t", undefined]) assert.equal(sentence(item, text), null);
});

test("Show agent has no sentence, nor does a merge with no PR number", () => {
  assert.equal(sentence({ kind: "show", task: "T3" }), null);
  assert.equal(sentence({ kind: "merge", task: "T3", pr_number: null }), null);
});

test("rows are oldest first, with the task's PR number", () => {
  const r = report({ needs_you: [
    need("answer", "T3", at(20), { question: "Which store?" }),
    need("merge", "T1", at(10)),
    need("resume", null, at(30)),
  ] });
  const { rows: out } = rows(r);
  assert.deepEqual(out.map((x) => [x.kind, x.button]),
    [["merge", "Merge"], ["answer", "Answer"], ["resume", "Resume"]]);
  assert.equal(sentence(out[0]), "Merge T1's PR #87.");
  assert.deepEqual(out.map((x) => x.text), [
    "T1 · PR #87 is ready to merge",
    "T3 asks: Which store?",
    "The run is paused",
  ]);
  assert.equal(out[1].key, rowKey(FILE, out[1]));
});

test("a blocked agent the report does not list adds a Show agent row, by age", () => {
  // A worker is a sub-agent with no pane: it is in terminals(), and never in agents().
  const r = report({ needs_you: [need("merge", "T1", at(10)), need("fix", "T3", at(30))] });
  const { rows: out } = rows(r, { terminals: reporting("blocked", 20) });
  assert.deepEqual(out.map((x) => x.kind), ["merge", "show", "fix"]);
  assert.deepEqual([out[1].task, out[1].term, out[1].button], ["T2", "t2", "Show agent"]);
});

test("no Show agent row for a listed task, another status, or an unknown terminal", () => {
  const listed = report({ needs_you: [need("answer", "T2", at(10))] });
  const blocked = reporting("blocked");
  assert.deepEqual(rows(listed, { terminals: blocked }).rows.map((x) => x.kind), ["answer"]);
  assert.deepEqual(rows(report(), { terminals: reporting("working") }).rows, []);
  assert.deepEqual(rows(report(), { terminals: reporting("blocked", null, "t9") }).rows, []);
  const ended = [{ address: "t2", state: "finished", status: "blocked" }];
  assert.deepEqual(rows(report(), { terminals: ended }).rows, []);
});

test("tasks sharing a terminal make one Show agent row, for the running one", () => {
  const r = report({
    tasks: [task("T1", { term: "t2", status: "done" }), task("T2", { term: "t2" })],
    needs_you: [need("merge", "T1", at(10))],
  });
  assert.deepEqual(rows(r, { terminals: reporting("blocked") }).rows.map((x) => [x.kind, x.task]),
    [["merge", "T1"], ["show", "T2"]]);
});

test("the coordinator is live only with an open window and a known terminal", () => {
  const closed = report({ run: { coordinator: { term: "t1", window_open: false } } });
  const none = report({ run: { coordinator: { term: null, window_open: true } } });
  assert.equal(rows(report()).live, true);
  assert.equal(rows(closed).live, false);
  assert.equal(rows(none).live, false);
  assert.equal(rows(report(), { terminals: [{ address: "t2" }] }).live, false);
});

test("not live: only what types a sentence is disabled, with the tooltip, and still listed", () => {
  const r = report({ needs_you: ["merge", "fix", "answer", "resume"]
    .map((kind, i) => need(kind, kind === "resume" ? null : "T1", at(10 + i))) });
  const gone = reporting("blocked", 20).slice(1); // the coordinator's t1 is not there
  const { rows: out } = rows(r, { terminals: gone });
  assert.deepEqual(out.map((x) => [x.kind, x.disabled]),
    [["merge", true], ["fix", true], ["answer", true], ["resume", false], ["show", false]]);
  assert.equal(NOT_RUNNING, "Start the coordinator to act on this run.");
  assert.deepEqual(out.map((x) => x.tooltip),
    [NOT_RUNNING, NOT_RUNNING, NOT_RUNNING, null, null]);
  assert.ok(rows(r).rows.every((x) => !x.disabled && x.tooltip == null));
});

test("paused.json with no live coordinator: Resume still works", () => {
  const { live, rows: out } = rows(load("paused"), { terminals: [] });
  assert.equal(live, false);
  assert.deepEqual(out.map((x) => [x.kind, x.disabled]), [["resume", false]]);
});

test("another schema version has no rows", () => {
  assert.deepEqual(rows({ v: 2 }).rows, []);
  assert.deepEqual(rows(null).rows, []);
});

test("a sent row is disabled until the report drops its item", () => {
  const r = report({ needs_you: [need("merge", "T1", at(10))] });
  const key = rowKey(FILE, r.needs_you[0]);
  const other = rowKey("/tmp/other-tasks.md", r.needs_you[0]);
  const sent = { [key]: { at: 1 }, [other]: { at: 2 } };
  const [row] = rows(r, { sent }).rows;
  assert.deepEqual([row.sent.at, row.disabled, row.tooltip], [1, true, null]);
  // A later report with a new time is the same item.
  const later = [need("merge", "T1", at(40))];
  assert.deepEqual(pruneSent(sent, FILE, later), sent);
  assert.deepEqual(pruneSent(sent, FILE, []), { [other]: { at: 2 } });
});

test("a send in flight disables its row; a failed one stays enabled with the error", () => {
  const r = report({ needs_you: [need("fix", "T1", at(10))] });
  const key = rowKey(FILE, r.needs_you[0]);
  assert.equal(rows(r, { sent: { [key]: { pending: true } } }).rows[0].disabled, true);
  const [failed] = rows(r, { sent: { [key]: { error: "blocked" } } }).rows;
  assert.deepEqual([failed.disabled, failed.sent.error], [false, "blocked"]);
});

test("deliver sends the sentence to the terminal as one argument after --", async () => {
  const calls = [];
  const hc = async (args) => { calls.push(args); return { code: 0, stdout: "", stderr: "" }; };
  assert.deepEqual(await deliver(hc, "t1", "Resume the run.", () => 5), { at: 5 });
  assert.deepEqual(calls, [["send", "t1", "--", "Resume the run."]]);
});

test("deliver returns the error of a non-zero exit or a rejected send", async () => {
  const exit = async () => ({ code: 1, stdout: "", stderr: "warning\nterminal is blocked\n" });
  const quiet = async () => ({ code: 3, stdout: "", stderr: "" });
  const reject = async () => { throw new Error("timed out"); };
  assert.deepEqual(await deliver(exit, "t1", "x"), { error: "terminal is blocked" });
  assert.deepEqual(await deliver(quiet, "t1", "x"), { error: "hc send exited 3" });
  assert.deepEqual(await deliver(reject, "t1", "x"), { error: "timed out" });
});

test("each action's command", () => {
  const of = (kind, id = "T3") => command({ kind, task: id }, FILE);
  assert.deepEqual(of("resume", null), ["resume", FILE]);
  assert.deepEqual(of("retry"), ["resume", FILE, "T3"]);
  assert.deepEqual(of("stop"), ["stop", FILE, "T3"]);
  assert.deepEqual(of("escalate"), ["escalate", FILE, "T3"]);
  assert.deepEqual(of("merge"), ["merge", FILE, "T3", "--yes"]);
  assert.deepEqual(of("fix"), ["fix", FILE, "T3", "--yes"]);
  assert.deepEqual(of("answer"), ["answer", FILE, "T3"]);
  assert.deepEqual(of("passed"), ["settle", FILE, "T3", "--gate-result", "pass"]);
  assert.deepEqual(of("failed"), ["settle", FILE, "T3", "--gate-result", "fail"]);
  assert.deepEqual(of("pause", null), ["pause", FILE]);
  assert.deepEqual(of("stoprun", null), ["stop", FILE]); // every agent: no task
  for (const kind of ["show", "gate", "request", "amend"]) assert.equal(of(kind), null);
});

test("words typed are one argument, whatever they start with", () => {
  const of = (kind, words, more) => command({ kind, task: "T3", words, ...more }, FILE);
  assert.deepEqual(of("request", " --yes please "), ["fix", FILE, "T3", "--request=--yes please"]);
  assert.deepEqual(of("request", "x", { force: true }), ["fix", FILE, "T3", "--request=x", "--yes"]);
  assert.deepEqual(of("fix", "mind the $PATH"), ["fix", FILE, "T3", "--yes", "--note=mind the $PATH"]);
  assert.deepEqual(of("amend", "two\n lines"), ["tasks", "amend", FILE, "T3", "scope=two lines"]);
  assert.equal(of("amend", "  "), null);
  assert.deepEqual(of("earlier", undefined, { anchor: "T2" }).slice(0, 7),
    ["tasks", "reorder", FILE, "T3", "--before", "T2", "--yes"]);
});

test("a kit that supports them does merge, fix, answer and gate with no coordinator", () => {
  const supports = ["merge", "fix", "answer", "gate"];
  const r = report({ run: { coordinator: null, supports }, needs_you: supports.map((kind, i) =>
    need(kind, "T1", at(10 + i), { question: "did it pass?" })) });
  const { live, rows: out } = rows(r, { terminals: [] });
  assert.equal(live, false);
  assert.deepEqual(out.map((x) => [x.kind, x.direct, x.disabled]), supports.map((kind) => [kind, true, false]));
  assert.equal(out[3].text, "T1 · did it pass?");
});

test("a merge and a gate show what the worker reports, as its word", () => {
  const criteria = [{ result: "pass" }, { result: "not_checked" }, { result: "pass" }];
  const r = report({ tasks: [task("T1", { criteria })], needs_you: [need("merge", "T1", at(10)), need("fix", "T1", at(11))] });
  assert.deepEqual(rows(r).rows.map((x) => x.note), ["Worker reports: 2 pass, 1 not checked", null]);
});

test("only an answer's words go on stdin, and a refusal that wants a yes is known", async () => {
  const inputs = [];
  const run = async (_args, input) => { inputs.push(input); return { ok: true }; };
  await perform(run, { kind: "answer", task: "T3", words: "yes\n$HOME" }, { tasksFile: FILE });
  await perform(run, { kind: "request", task: "T3", words: "x" }, { tasksFile: FILE });
  assert.deepEqual(inputs, ["yes\n$HOME", undefined]);
  const no = "hsk: u is approved and a push clears the approval; run hsk fix T3 --yes only on the person's yes";
  assert.equal(wantsYes({ kind: "request" }, no), true);
  assert.equal(wantsYes({ kind: "request", force: true }, no), false);
  assert.equal(wantsYes({ kind: "request" }, "hsk: T3 has no pr"), false);
});

const doing = async (kind, reply, more = {}) => {
  const calls = [];
  const told = [];
  const run = async (args) => { calls.push(args); return reply; };
  const tell = async (text) => { told.push(text); return { at: 1 }; };
  const result = await perform(run, { kind, task: "T3" }, { tasksFile: FILE, tell, ...more }, () => 5);
  return { result, calls, told };
};

test("perform runs the command, then tells a listening coordinator to go on", async () => {
  assert.deepEqual(await doing("retry", { ok: true }),
    { result: { at: 5 }, calls: [["resume", FILE, "T3"]], told: [GO_ON] });
  assert.deepEqual((await doing("escalate", { event: "escalated" })).told, [GO_ON]);
  assert.deepEqual((await doing("stop", { ok: true })).told, []); // nothing follows a stop
  assert.deepEqual((await doing("resume", { ok: true }, { tell: null })).result, { at: 5, unfollowed: true });
  assert.deepEqual((await doing("stop", { ok: true }, { tell: null })).result, { at: 5 });
});

test("perform says why it failed: a refusal, no kit, an agent that did not start", async () => {
  const refused = async () => { throw new Error("hsk: T3 is already on opus, the top tier"); };
  assert.deepEqual(await perform(refused, { kind: "escalate", task: "T3" }, { tasksFile: FILE }),
    { error: "hsk: T3 is already on opus, the top tier" });
  assert.match((await doing("stop", null)).result.error, /not installed/);
  const blocked = await doing("escalate", { event: "blocked", why: "git refused\nmore" });
  assert.deepEqual([blocked.result, blocked.told], [{ error: "git refused" }, []]);
  const deaf = await doing("retry", { ok: true }, { tell: async () => ({ error: "blocked" }) });
  assert.match(deaf.result.error, /not told to go on: blocked/);
});

const reviewing = { id: "T1", review: { state: "running" } };

test("mergeWarning is null with nothing under way", () => {
  for (const task of [undefined, {}, { review: null }, { review: { state: "done" } }, { review: { state: "failed" } }]) {
    assert.equal(mergeWarning(task), null);
    assert.equal(mergeWarning(task, 0), null);
  }
});

test("mergeWarning names a running review, the unsent comments or both", () => {
  assert.equal(mergeWarning(reviewing), "a review is still running");
  assert.equal(mergeWarning({}, 1), "1 comment not sent");
  assert.equal(mergeWarning({}, 3), "3 comments not sent");
  assert.equal(mergeWarning(reviewing, 1), "a review is still running · 1 comment not sent");
  assert.equal(mergeWarning(reviewing, 2), "a review is still running · 2 comments not sent");
  assert.deepEqual(command({ kind: "merge", task: "T1" }, FILE), ["merge", FILE, "T1", "--yes"]);
});
