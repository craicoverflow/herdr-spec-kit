import { test } from "node:test";
import assert from "node:assert/strict";
import { tickerLine, ticker } from "../model.js";

const TIME = "2026-01-05T10:18:07Z";
const line = (fields) => ({ time: TIME, task: "T1", ...fields });
const text = (fields) => tickerLine(line(fields)).text;

test("a line has its local time, its task and a text", () => {
  assert.deepEqual(tickerLine(line({ event: "verified" })),
    { time: new Date(TIME).toTimeString().slice(0, 8), task: "T1", text: "verified" });
  assert.deepEqual(tickerLine({ event: "paused" }), { time: "", task: "", text: "paused" });
});

test("each kind of event", () => {
  for (const [fields, said] of [
    [{ event: "dispatched", tier: "sonnet", effort: "medium", attempt: 2 }, "dispatched sonnet:medium (attempt 2)"],
    [{ event: "dispatched", tier: "haiku", effort: null, attempt: 1 }, "dispatched haiku (attempt 1)"],
    [{ event: "handover", tier: "haiku", effort: "low", attempt: 1, cleared: false }, "handover haiku:low (attempt 1)"],
    [{ event: "handover", tier: "haiku", effort: "low", attempt: 1, cleared: true },
      "handover haiku:low (attempt 1), cleared"],
    [{ event: "reported", status: "done" }, "reported done"],
    [{ event: "gate", result: "pass" }, "gate pass"],
    [{ event: "escalated", from: "haiku", to: "sonnet", triage: "capability" }, "escalated haiku → sonnet (capability)"],
    [{ event: "answered" }, "answered"],
    [{ event: "merged", pr: "https://github.com/o/r/pull/1", sha: "a" }, "merged"],
    [{ event: "verified" }, "verified"],
    [{ event: "paused" }, "paused"],
    [{ event: "resumed" }, "resumed"],
    [{ event: "ready", sha: "a", effective_merge: "ask" }, "ready"],
    [{ event: "conflict", sha: "a" }, "conflict"],
  ]) assert.equal(text(fields), said);
});

test("a status change and an unknown line fall back to what they carry", () => {
  assert.equal(text({ status: "blocked", was: "waiting", why: "no_checks", stage: "main_ci" }), "blocked: no_checks");
  assert.equal(text({ status: "running", was: "waiting", stage: "fixing" }), "running");
  assert.equal(text({ stage: "checks", was: "review" }), "checks");
  assert.equal(text({ event: "enqueue_failed", why: "no queue\nsecond line" }), "enqueue_failed: no queue");
  assert.equal(text({ event: "escalated", step: "settle", by: "tick" }), "escalated");
  assert.equal(text({ step: "dispatch", event: null, by: "tick" }), "dispatch");
  assert.equal(text({}), "event");
});

const texts = (events) => ticker(events).map((r) => `${r.task} ${r.text}`);

test("one occurrence shows once: the tick's step record and a stage line beside their event", () => {
  assert.deepEqual(texts([
    line({ by: "tick", step: "verify", event: "verified" }),
    line({ by: "tick", event: "verified" }),
  ]), ["T1 verified"]);
  assert.deepEqual(texts([
    line({ by: "tick", step: "main_passed", event: "main_passed" }),
    line({ event: "merged" }),
    line({ event: "main_passed", stage: "merged", was: "main_ci" }),
    line({ event: "merged", task: "T2" }),
    line({ stage: "merged", was: "done", task: "T2" }),
  ]), ["T1 merged", "T1 main_passed", "T2 merged"]);
});

test("a step record with no matching line beside it stays", () => {
  assert.deepEqual(texts([
    line({ by: "tick", step: "dispatch", event: "started" }),
    line({ event: "dispatched", tier: "haiku", effort: "low", attempt: 1 }),
    line({ by: "tick", step: "verify", event: "verified", task: "T2" }),
    line({ event: "verified" }),
  ]), ["T1 started", "T1 dispatched haiku:low (attempt 1)", "T2 verified", "T1 verified"]);
});

test("at most 50 rows, newest first, with keys that stay as newer lines arrive", () => {
  const old = Array.from({ length: 50 }, (_, i) => line({ event: `e${i}` }));
  old.push(line({ event: "twice" }), line({ event: "twice" }));
  const before = ticker(old.slice(-3));
  const after = ticker([line({ event: "twice" }), ...old.slice(-3)]);
  assert.deepEqual(after.slice(1).map((r) => r.key), before.map((r) => r.key));
  assert.equal(new Set(after.map((r) => r.key)).size, after.length);
  assert.equal(ticker(old).length, 50);
  assert.equal(ticker(old)[0].text, "e0");
  assert.deepEqual(ticker(undefined), []);
});
