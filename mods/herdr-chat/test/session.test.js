// The session against a stand-in for claude, with a mirror fed only the events: what a window would show.

import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdtempSync, readFileSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { claudeArgs } from "../bridge/claude-agent.js";
import { editPreview } from "../bridge/preview.js";
import { Session } from "../bridge/session.js";
import { Conversation } from "../conversation.js";

const FAKE = [process.execPath, fileURLToPath(new URL("./fake-claude.js", import.meta.url))];

function open(t, opts = {}) {
  const cwd = mkdtempSync(join(tmpdir(), "herdr-chat-"));
  const mirror = new Conversation();
  const seqs = [];
  const watchers = new Set();
  let exited = null;
  const session = new Session({ cwd, argv: FAKE, ...opts }, {
    events: (seq, events) => {
      seqs.push(seq);
      for (const ev of JSON.parse(JSON.stringify(events))) mirror.apply(ev);
      for (const w of watchers) w();
    },
    exit: (code, why) => { exited = { code, why }; for (const w of watchers) w(); },
  });
  session.start();
  t.after(() => session.child.kill());
  const until = (what, check) => new Promise((resolve, reject) => {
    const timer = setTimeout(() => { watchers.delete(look); reject(new Error(`never: ${what}\n${JSON.stringify(mirror.snapshot(), null, 1)}`)); }, 5000);
    const look = () => {
      const got = check(mirror, exited);
      if (!got) return;
      clearTimeout(timer);
      watchers.delete(look);
      resolve(got);
    };
    watchers.add(look);
    look();
  });
  const send = (text, more = {}) => {
    const id = randomUUID();
    session.send({ id, text, ...more });
    return `user:${id}`;
  };
  const idle = () => until("idle", (m) => m.meta.state === "idle" && m.items.length > 0);
  return { session, mirror, seqs, cwd, until, send, idle };
}

const kinds = (m) => m.items.map((i) => (i.kind === "tool" ? `${i.kind}:${i.state}` : i.kind));

test("a message is answered, and the mirror equals the session", async (t) => {
  const { session, mirror, seqs, send, idle } = open(t);
  const id = send("hello");
  await idle();
  assert.equal(mirror.get(id).state, "sent");
  assert.deepEqual(mirror.items.map((i) => i.text), ["hello", "You said: hello."]);
  assert.equal(mirror.items[1].done, true);
  assert.deepEqual(JSON.parse(JSON.stringify(session.snapshot().state)), mirror.snapshot());
  assert.deepEqual(seqs, seqs.map((_, i) => i + 1));
  assert.equal(mirror.meta.context, 100);
  assert.equal(mirror.meta.window, 200000);
});

test("sending the same message twice is one message", async (t) => {
  const { session, mirror, idle } = open(t);
  const id = randomUUID();
  session.send({ id, text: "once" });
  session.send({ id, text: "once" });
  await idle();
  assert.deepEqual(kinds(mirror), ["user", "text"]);
});

test("an edit waits with its real diff, and is made only once allowed", async (t) => {
  const { session, mirror, cwd, until, send, idle } = open(t);
  writeFileSync(join(cwd, "a.txt"), "one\ntwo\nthree\n");
  send("edit it");
  const ask = await until("an ask", (m) => m.asks[0]);
  assert.equal(ask.kind, "edit");
  assert.deepEqual(ask.diff.map((r) => `${r.kind} ${r.text}`), ["ctx one", "del two", "add 2", "ctx three"]);
  assert.deepEqual(ask.choices, [{ index: 0, label: "Accept all edits for this session" }]);
  assert.equal(mirror.get(`tool:${ask.toolId}`).state, "waiting");
  session.answer(ask.id, { allow: true });
  await idle();
  assert.deepEqual(mirror.asks, []);
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.equal(tool.state, "ok");
  assert.deepEqual(tool.diff.map((r) => r.kind), ["ctx", "del", "add"]);
  assert.throws(() => session.answer(ask.id, { allow: true }), /already answered/);
});

test("declining says why to the agent", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  send("edit it");
  const ask = await until("an ask", (m) => m.asks[0]);
  session.answer(ask.id, { allow: false, message: "Use b.txt" });
  await idle();
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.equal(tool.state, "declined");
  assert.equal(tool.result, "Use b.txt");
});

test("a question's answer reaches the agent under its question", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  send("ask me");
  const ask = await until("an ask", (m) => m.asks[0]);
  assert.equal(ask.kind, "questions");
  session.answer(ask.id, { allow: true, answers: { "Tea?": "Yes" } });
  await idle();
  assert.equal(mirror.items.find((i) => i.kind === "tool").result, '{"Tea?":"Yes"}');
});

test("a message sent mid-turn moves to where the agent read it", async (t) => {
  const { mirror, until, send, idle } = open(t);
  send("slow");
  await until("the call", (m) => m.items.some((i) => i.kind === "tool" && i.state === "running"));
  const steer = send("and hurry");
  await until("queued or read", (m) => ["queued", "sent"].includes(m.get(steer).state));
  await idle();
  assert.equal(mirror.get(steer).state, "sent");
  assert.deepEqual(mirror.items.map((i) => i.text ?? i.title), ["slow", "Wait", "and hurry", "You said: slow."]);
});

test("a held message waits for the turn, and can be taken back", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  send("slow");
  const first = send("next please", { hold: true });
  const second = send("never", { hold: true });
  assert.equal(session.unsend(second.slice(5)), "never");
  await until("the call", (m) => m.items.some((i) => i.kind === "tool" && i.state === "running"));
  assert.equal(mirror.get(first).state, "held");
  await session.interrupt();
  await until("the second answer", (m) => m.items.at(-1).text === "You said: next please." && m.meta.state === "idle");
  await idle();
  assert.equal(mirror.get(first).state, "sent");
  assert.equal(mirror.get(second), undefined);
  assert.throws(() => session.unsend(first.slice(5)), /already has/);
});

test("stopping a turn leaves nothing running", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  send("slow");
  await until("the call", (m) => m.items.some((i) => i.kind === "tool" && i.state === "running"));
  await session.interrupt();
  await idle();
  assert.deepEqual(kinds(mirror), ["user", "tool:stopped", "note"]);
  assert.equal(mirror.items[2].text, "Stopped");
});

test("a long output is cut in the conversation and kept whole", async (t) => {
  const { session, mirror, send, idle } = open(t);
  send("long");
  await idle();
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.equal(tool.result.length, 4000);
  assert.ok(tool.result.endsWith("END"));
  assert.equal(tool.more, 5003);
  assert.equal(session.full.get(tool.id).length, 9003);
});

test("when claude dies, unread messages say so and the reason shows", async (t) => {
  const { session, mirror, until, send } = open(t);
  send("crash");
  const held = send("later", { hold: true });
  await until("the exit", (_m, exited) => exited);
  assert.equal(mirror.meta.state, "ended");
  assert.equal(mirror.get(held).state, "failed");
  assert.match(mirror.items.at(-1).text, /the fake crashed/);
  assert.throws(() => session.send({ id: randomUUID(), text: "anyone?" }), /has ended/);
});

test("a program that is not there is said plainly", async (t) => {
  const { mirror, until } = open(t, { argv: ["/no/such/claude"] });
  await until("the exit", (_m, exited) => exited);
  assert.match(mirror.items.at(-1).text, /is not on the PATH/);
});

test("a refused control request rejects with claude's reason and changes nothing", async (t) => {
  const { session, mirror, idle, send } = open(t);
  send("hello");
  await idle();
  await assert.rejects(session.setModel("none"), /no such model/);
  assert.equal(mirror.meta.model, "fake");
});

test("claude is started with what the chat needs", () => {
  const args = claudeArgs({ session: "s1", model: "opus" });
  for (const a of ["--include-partial-messages", "--replay-user-messages", "--session-id", "opus"]) assert.ok(args.includes(a), a);
  assert.ok(!args.includes("--resume"));
  assert.deepEqual(claudeArgs({ session: "s1", resume: "s0" }).slice(-2), ["--resume", "s0"]);
});

test("an edit's preview is of the file as it is, and takes $& literally", () => {
  const read = () => "a\nb\nc\n";
  assert.deepEqual(editPreview("Edit", { file_path: "x", old_string: "b", new_string: "$&$1" }, read).filter((r) => r.kind === "add"), [{ kind: "add", text: "$&$1", new: 2 }]);
  assert.deepEqual(editPreview("Write", { file_path: "x", content: "a\nc\n" }, read).map((r) => r.kind), ["ctx", "del", "ctx"]);
  const none = () => { throw new Error("no file"); };
  assert.deepEqual(editPreview("Write", { file_path: "x", content: "new\n" }, none), [{ kind: "add", text: "new", new: 1 }]);
});

test("fake-claude is only for tests", () => {
  assert.doesNotMatch(readFileSync(new URL("../bridge/bridge.js", import.meta.url), "utf8"), /fake-claude/);
});
