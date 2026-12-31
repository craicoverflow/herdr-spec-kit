// The window's side: its line to the bridge, and what it chooses to show.

import { test } from "node:test";
import assert from "node:assert/strict";
import { Wire } from "../wire.js";
import { completing, contextText, foldTitle, keepBreaks, lastWords, modelName, rank, rowsOf, sendState, titleOf, toolMeta } from "../transcript.js";

/** A bridge that the test plays by hand: each connection is {say(message), cut(), heard}. */
function bridge() {
  const lines = [];
  let gone = false, n = 0;
  const wait = [];
  const wire = new Wire({
    find: async () => (gone ? null : { port: 1, token: "t" }),
    connect: async () => {
      const queue = [], readers = [], heard = [];
      let broken = false;
      const line = {
        heard,
        say: (m) => { const r = readers.shift(); if (r) r.resolve(JSON.stringify(m)); else queue.push(JSON.stringify(m)); },
        cut: () => { broken = true; readers.splice(0).forEach((r) => r.reject(new Error("cut"))); },
      };
      lines.push(line);
      wait.splice(0).forEach((w) => w());
      return {
        read: () => (broken ? Promise.reject(new Error("cut")) : queue.length ? Promise.resolve(queue.shift())
          : new Promise((resolve, reject) => readers.push({ resolve, reject }))),
        write: async (text) => { if (broken) throw new Error("cut"); heard.push(JSON.parse(text)); },
        close: async () => {},
      };
    },
    sleep: () => new Promise((r) => setImmediate(r)),
    uuid: () => `re${++n}`,
    on: { changed: () => {}, status: () => {} },
  });
  const done = wire.run();
  const line = async (i) => { while (!lines[i]) await new Promise((r) => wait.push(r)); return lines[i]; };
  return { wire, line, done, end: () => { gone = true; } };
}

const tick = () => new Promise((r) => setTimeout(r, 2));
const snapshot = (seq, items = []) => ({ t: "snapshot", seq, state: { items, asks: [], meta: {} } });

test("a message sent while the line is down goes out once it is back, with the same id", async () => {
  const { wire, line } = bridge();
  const first = await line(0);
  first.say(snapshot(1));
  await tick();
  const sent = wire.ask({ t: "send", id: "m1", text: "hi" });
  await tick();
  assert.equal(first.heard.length, 1);
  first.cut(); // before the reply came: was it taken or not?
  const second = await line(1);
  second.say(snapshot(5));
  await tick();
  assert.deepEqual(second.heard.map((m) => m.id), ["m1"]);
  second.say({ t: "reply", re: second.heard[0].re, ok: true, result: null });
  await sent;
  wire.close();
});

test("an approval is never repeated by itself: a break says so", async () => {
  const { wire, line } = bridge();
  const first = await line(0);
  first.say(snapshot(1));
  await tick();
  const answer = wire.ask({ t: "answer", ask: "a", answer: { allow: true } });
  first.cut();
  await assert.rejects(answer, /connection to this chat broke/);
  const second = await line(1);
  second.say(snapshot(2));
  await tick();
  assert.deepEqual(second.heard, []);
  wire.close();
});

test("a missed event is noticed, and a fresh snapshot replaces what was shown", async () => {
  const { wire, line } = bridge();
  const first = await line(0);
  first.say(snapshot(1, [{ id: "a", kind: "text", text: "one" }]));
  first.say({ t: "events", seq: 2, events: [{ k: "delta", id: "a", text: " two" }] });
  await tick();
  assert.equal(wire.conversation.get("a").text, "one two");
  first.say({ t: "events", seq: 4, events: [{ k: "delta", id: "a", text: " four" }] });
  const second = await line(1);
  assert.equal(wire.status, "lost");
  second.say(snapshot(4, [{ id: "a", kind: "text", text: "one two three four" }]));
  await tick();
  assert.equal(wire.status, "live");
  assert.equal(wire.conversation.get("a").text, "one two three four");
  wire.close();
});

test("when the bridge has gone, waiting requests hear it and no more are taken", async () => {
  const { wire, line, done, end } = bridge();
  const first = await line(0);
  first.say(snapshot(1));
  await tick();
  const sent = wire.ask({ t: "send", id: "m1", text: "hi" });
  end();
  first.cut();
  await assert.rejects(sent, /has ended/);
  await done;
  assert.equal(wire.status, "gone");
  await assert.rejects(wire.ask({ t: "interrupt" }), /has ended/);
});

const tool = (id, name = "Read", state = "ok", more = {}) => ({ id, kind: "tool", name, state, title: `${name} ${id}`, input: {}, ...more });
const said = (id, text = "words", done = true) => ({ id, kind: "text", text, done });
const types = (rows) => rows.map((r) => r.type).join(" ");

test("quiet steps fold once the agent has moved on, and open in place", () => {
  const items = [tool("1"), tool("2", "Grep"), tool("3", "Bash"), said("t")];
  assert.equal(types(rowsOf(items)), "fold text");
  assert.equal(types(rowsOf(items, { open: new Set(["fold:1"]) })), "fold tool tool tool text");
});

test("work in progress is never folded away", () => {
  const items = [said("t"), tool("1"), tool("2"), tool("3")];
  assert.equal(types(rowsOf(items, { busy: true })), "text tool tool tool");
  assert.equal(types(rowsOf(items, { busy: false })), "text fold");
});

test("edits, failures and what needs the person always show", () => {
  const items = [tool("1"), tool("2"), tool("3"), tool("e", "Edit"), tool("4"), tool("5"), tool("6", "Bash", "error"), tool("7", "Bash", "waiting")];
  assert.equal(types(rowsOf(items)), "fold tool tool tool tool tool");
});

test("Claude's own plan file is a quiet step, not an edit", () => {
  const plan = tool("p", "Write", "ok", { input: { file_path: "/Users/x/.claude/plans/a.md" }, diff: [] });
  assert.equal(types(rowsOf([tool("1"), tool("2"), plan, said("t")])), "fold text");
});

test("a fold keeps its id as it grows, so it stays open", () => {
  const items = [tool("1"), tool("2"), tool("3")];
  assert.equal(rowsOf([...items, said("t")])[0].id, rowsOf([...items, tool("4"), said("t")])[0].id);
});

test("an empty thought leaves no row", () => {
  assert.deepEqual(rowsOf([{ id: "h", kind: "think", text: "", done: true }]), []);
  assert.equal(types(rowsOf([{ id: "h", kind: "think", text: "", done: false }], { busy: true })), "think");
});

test("a fold says what was done", () => {
  assert.equal(foldTitle([tool("1"), tool("2"), tool("3", "Bash"), tool("4", "mcp__x__y")]), "Read 2 files, ran 1 command, took 1 other step");
});

test("line breaks show, except inside code", () => {
  assert.equal(keepBreaks("a\nb\n\n```js\nx\n~~~\ny\n```\nc"), "a  \nb  \n\n```js\nx\n~~~\ny\n```\nc  ");
});

test("the small print", () => {
  assert.equal(toolMeta(tool("1", "Edit", "ok", { diff: [{ kind: "add" }, { kind: "del" }, { kind: "add" }] })), "+2 −1");
  assert.equal(toolMeta(tool("1", "Agent", "running", { steps: 3, last: "Read a" })), "3 steps · Read a");
  assert.equal(sendState({ state: "sent" }), "");
  assert.equal(sendState({ state: "failed", error: "why" }), "why");
  assert.equal(contextText({ context: 36569, window: 1000000 }), "37k of 1M (4%)");
  assert.deepEqual(["claude-haiku-4-5-20251001", "claude-opus-5-6", "claude-fable-5", "claude-opus-5-6[1m]", "my-model", null].map(modelName),
    ["Haiku 4.5", "Opus 5.6", "Fable 5", "Opus 5.6 (1M)", "my-model", "Default model"]);
  assert.equal(titleOf({ meta: {}, items: [{ kind: "user", text: "\nFix it\nplease" }] }), "Fix it");
});

test("how a turn went, in a line", () => {
  const last = (...items) => lastWords({ items: [{ kind: "user", text: "Go" }, ...items] });
  assert.equal(last({ kind: "text", text: "\n## **All** `my_test` files pass\nand more" }), "All my_test files pass");
  assert.equal(last({ kind: "text", text: "Done: see [`a.txt`](file:///p/a.txt) and x[1] (new)" }), "Done: see a.txt and x[1] (new)");
  assert.equal(last({ kind: "text", text: "First" }, { kind: "tool" }, { kind: "text", text: "```js\nlet x\n```" }), "let x");
  assert.equal(last({ kind: "text", text: "First" }, { kind: "note", tone: "error", text: "Out of quota\nmore" }), "Error: Out of quota");
  assert.equal(last({ kind: "text", text: "First" }, { kind: "note", tone: "quiet", text: "Stopped" }), "First");
  assert.equal(lastWords({ items: [{ kind: "text", text: "Old" }, { kind: "user", text: "Go" }] }), "");
});

test("what is being completed", () => {
  assert.deepEqual(completing("/comp", 5), { kind: "command", query: "comp", start: 0 });
  assert.deepEqual(completing("see @src/a and", 10), { kind: "file", query: "src/a", start: 4 });
  for (const [text, at] of [["a /comp", 7], ["me@example.com", 14], ["see @a b", 8]]) assert.equal(completing(text, at), null);
});

test("the nearest names come first", () => {
  assert.deepEqual(rank(["src/domain.js", "main.js", "src/main/x.js", "a/main.test.js", "zzz"], "main"), ["main.js", "a/main.test.js", "src/main/x.js", "src/domain.js"]);
  assert.equal(rank(["a", "b"], "").length, 2);
  assert.deepEqual(rank(["a+b"], "a+"), ["a+b"]);
});
