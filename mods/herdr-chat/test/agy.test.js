// The session with agy: its adapter against a stand-in, with a mirror fed only the events, and the translator alone.

import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, readFileSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { AcpTranslator, formAsk, formContent, permissionAsk, permissionOption, settings, toolOf } from "../acp.js";
import { Session } from "../bridge/session.js";
import { agySessions, openIn } from "../bridge/sessions.js";
import { trusted } from "../bridge/trust.js";
import { Conversation } from "../conversation.js";
import { isEdit } from "../transcript.js";

const FAKE = [process.execPath, fileURLToPath(new URL("./fake-agy.js", import.meta.url))];

function open(t, opts = {}) {
  const cwd = realpathSync(mkdtempSync(join(tmpdir(), "herdr-chat-")));
  writeFileSync(join(cwd, "a.txt"), "one\ntwo\nthree\n");
  const mirror = new Conversation();
  const watchers = new Set();
  let exited = null;
  const session = new Session({ agent: "agy", cwd, argv: FAKE, ...opts }, {
    events: (_seq, events) => {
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
  return { session, mirror, cwd, until, send, idle: () => until("idle", (m) => m.meta.state === "idle") };
}

const shown = (m) => m.items.map((i) => (i.kind === "tool" ? `${i.title} (${i.state})` : i.text));
const running = (m) => m.items.some((i) => i.kind === "tool" && i.state === "running");

test("a message sent before agy is ready is answered, and the mirror equals the session", async (t) => {
  const { session, mirror, send, idle } = open(t);
  assert.equal(session.id, null);
  const id = send("hello");
  await idle();
  assert.equal(mirror.get(id).state, "sent");
  assert.deepEqual(shown(mirror), ["hello", "You said: hello."]);
  assert.equal(mirror.items[1].done, true);
  assert.deepEqual(JSON.parse(JSON.stringify(session.snapshot().state)), mirror.snapshot());
  assert.equal(session.id, "s-new");
  const { provider, model, effort, mode, title, context, window, commands } = mirror.meta;
  assert.deepEqual({ session: mirror.meta.session, provider, model, effort, mode, title, context, window, commands: commands.map((c) => c.name) },
    { session: "s-new", provider: "agy", model: "fast", effort: "high", mode: "default", title: "About hello", context: 100, window: 1000, commands: ["compact"] });
});

test("an edit waits with its real diff, and is made only once allowed", async (t) => {
  const { session, mirror, cwd, until, send, idle } = open(t);
  send("edit it");
  const ask = await until("an ask", (m) => m.asks[0]);
  assert.deepEqual([ask.kind, ask.title, ask.choices], ["edit", "Edit a.txt", []]);
  assert.deepEqual(ask.diff.map((r) => `${r.kind} ${r.text}`), ["ctx one", "del two", "add 2", "ctx three"]);
  assert.equal(mirror.get(`tool:${ask.toolId}`).state, "waiting");
  assert.match(readFileSync(join(cwd, "a.txt"), "utf8"), /two/);
  await session.answer(ask.id, { allow: true });
  await idle();
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.deepEqual([tool.state, isEdit(tool), tool.diff.map((r) => r.kind)], ["ok", true, ["ctx", "del", "add", "ctx"]]);
  assert.match(readFileSync(join(cwd, "a.txt"), "utf8"), /2/);
  assert.deepEqual(mirror.asks, []);
  await assert.rejects(session.answer(ask.id, { allow: true }), /already answered/);
});

test("declining leaves the file, and the person's words follow as a message", async (t) => {
  const { session, mirror, cwd, until, send, idle } = open(t);
  send("edit it");
  const ask = await until("an ask", (m) => m.asks[0]);
  await session.answer(ask.id, { allow: false, message: "Use b.txt", typed: true });
  await until("its answer", (m) => m.items.at(-1).text === "You said: Use b.txt.");
  await idle();
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.deepEqual([tool.state, tool.result], ["declined", undefined]);
  assert.deepEqual(mirror.items.filter((i) => i.kind === "user").map((i) => [i.text, i.state]), [["edit it", "sent"], ["Use b.txt", "sent"]]);
  assert.match(readFileSync(join(cwd, "a.txt"), "utf8"), /two/);
});

test("a question waits as a card; a choice, other words and a skip each reach agy", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  const sent = { choice: { allow: true, answers: { "Tea?": "No, thanks" } }, words: { allow: true, answers: { "Tea?": "Coffee" } }, skip: { allow: false, message: "canned" } };
  for (const answer of Object.values(sent)) {
    send("ask me");
    const ask = await until("an ask", (m) => m.asks[0]);
    assert.deepEqual([ask.kind, ask.title, ask.reason, ask.questions[0].options.map((o) => o.label)], ["questions", "Tea?", null, ["Yes", "No, thanks"]]);
    await session.answer(ask.id, answer);
    await idle();
  }
  assert.deepEqual(mirror.items.filter((i) => i.kind === "text").map((i) => i.text),
    ['{"action":"accept","content":{"q1":"2"}}', '{"action":"accept","content":{"q1_other":"Coffee"}}', '{"action":"decline"}']);
  assert.deepEqual(mirror.items.filter((i) => i.kind === "tool").map((i) => [i.title, i.state, i.result]), [["Tea?", "ok", "No, thanks"], ["Tea?", "ok", "Coffee"], ["Tea?", "ok", "Skipped"]]);
});

test("a message sent mid-turn is queued, then moves to where agy came to it", async (t) => {
  const { mirror, until, send, idle } = open(t);
  send("slow");
  await until("the call", running);
  const steer = send("and hurry");
  assert.equal(mirror.get(steer)?.state ?? "queued", "queued");
  await idle();
  assert.equal(mirror.get(steer).state, "sent");
  assert.deepEqual(shown(mirror), ["slow", "Wait (ok)", "and hurry", "Steered: and hurry."]);
});

test("stopping leaves nothing running, and what agy had not come to goes next", async (t) => {
  const { session, mirror, until, send } = open(t);
  send("slow and deaf");
  await until("the call", running);
  const steer = send("now");
  const held = send("later", { hold: true });
  await until("queued", (m) => m.get(steer)?.state === "queued");
  await session.interrupt();
  await until("the last answer", (m) => m.items.at(-1).text === "You said: later." && m.meta.state === "idle");
  assert.deepEqual(shown(mirror), ["slow and deaf", "Wait (stopped)", "Stopped", "now", "You said: now.", "later", "You said: later."]);
  assert.deepEqual([steer, held].map((id) => mirror.get(id).state), ["sent", "sent"]);
});

test("a stop before agy is ready: that message is not sent, and one held for later is", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  const first = send("first");
  send("later", { hold: true });
  await session.interrupt();
  await until("the answer", (m) => m.items.at(-1).text === "You said: later.");
  await idle();
  assert.equal(mirror.get(first).state, "failed");
  assert.deepEqual(shown(mirror), ["first", "later", "You said: later."]);
});

test("a stop closes the card that waits", async (t) => {
  const { session, mirror, until, send, idle } = open(t);
  send("edit it");
  await until("an ask", (m) => m.asks[0]);
  await session.interrupt();
  await idle();
  assert.deepEqual(mirror.asks, []);
});

test("a plan gets a card once its turn is over: approving it sets the mode and says so", async (t) => {
  const { session, mirror, until, send, idle } = open(t, { mode: "plan" });
  send("plan it");
  const ask = await until("an ask", (m) => m.asks[0]);
  assert.deepEqual([ask.kind, ask.plan, mirror.meta.state, mirror.meta.mode], ["plan", "# The plan\n", "idle", "plan"]);
  assert.deepEqual(shown(mirror).slice(1), ["Write down the plan (ok)", "Please review the plan"]);
  assert.equal(isEdit(mirror.items[1]), false);
  await session.answer(ask.id, { allow: true, mode: "acceptEdits" });
  await until("the go-ahead", (m) => /^You said: I approve the plan/.test(m.items.at(-1).text));
  await idle();
  assert.deepEqual([mirror.meta.mode, mirror.asks], ["accept-edits", []]);
});

test("words sent some other way answer the plan too", async (t) => {
  const { mirror, until, send, idle } = open(t);
  send("plan it");
  await until("an ask", (m) => m.asks[0]);
  send("make it shorter");
  await idle();
  assert.deepEqual(mirror.asks, []);
});

test("a command that fails says so, without agy's own wrapping", async (t) => {
  const { mirror, send, idle } = open(t);
  send("fail");
  await idle();
  const tool = mirror.items.find((i) => i.kind === "tool");
  assert.deepEqual([tool.name, tool.title, tool.input.command, tool.state, tool.result], ["Bash", "List nope", "ls nope", "error", "ls: nope: No such file\n"]);
});

test("a refused turn says why, and the chat goes on", async (t) => {
  const { mirror, send, idle } = open(t);
  send("quota");
  await idle();
  assert.deepEqual(mirror.items.at(-1).text, "Out of quota");
  send("hello");
  await idle();
  assert.equal(mirror.items.at(-1).text, "You said: hello.");
});

test("what the chat starts with is set before its first message; what can't be is said", async (t) => {
  const { session, mirror, send, idle } = open(t, { model: "deep", effort: "low", mode: "none" });
  send("hello");
  await idle();
  assert.deepEqual([mirror.meta.model, mirror.meta.effort, mirror.meta.mode], ["deep", "low", "default"]);
  assert.match(mirror.items.find((i) => i.kind === "note").text, /Could not set the mode to none: no such Mode/);
  await session.setEffort("high");
  await assert.rejects(session.setModel("none"), /no such Model/);
  session.flush();
  assert.deepEqual([mirror.meta.model, mirror.meta.effort], ["deep", "high"]);
});

test("a resumed conversation is told again, and goes on", async (t) => {
  const { session, mirror, send, idle } = open(t, { resume: "old" });
  assert.equal(session.id, "old");
  await idle();
  assert.deepEqual(shown(mirror), ["Fix it", "Hmm", "Edit /p/a.txt (ok)", "Fixed."]);
  assert.ok(mirror.items.every((i) => i.done !== false));
  send("hello");
  await idle();
  assert.deepEqual(shown(mirror).slice(4), ["hello", "You said: hello."]);
});

test("why agy can't start is said in words, and the message it never read shows as unread", async (t) => {
  const out = open(t, { argv: [...FAKE, "signed-out"] });
  const id = out.send("hello");
  const { why } = await out.until("the exit", (_m, exited) => exited);
  assert.match(why, /not signed in.*agy login/);
  assert.deepEqual([out.mirror.get(id).state, out.mirror.items.at(-1).text], ["failed", why]);
  const gone = open(t, { resume: "gone" });
  assert.match((await gone.until("the exit", (_m, exited) => exited)).why, /did not start: Session not found/);
  const none = open(t, { argv: ["/no/such/agy"] });
  assert.match((await none.until("the exit", (_m, exited) => exited)).why, /is not on the PATH/);
});

test("when agy dies, the reason shows", async (t) => {
  const { mirror, until, send } = open(t);
  send("crash");
  await until("the exit", (_m, exited) => exited);
  assert.equal(mirror.meta.state, "ended");
  assert.match(mirror.items.at(-1).text, /the fake crashed/);
});

test("an image goes with its type", async (t) => {
  const { mirror, cwd, send, idle } = open(t);
  writeFileSync(join(cwd, "p.png"), "x");
  send("look", { images: [join(cwd, "p.png")] });
  await idle();
  assert.equal(mirror.items.at(-1).text, "You said: [image image/png] look.");
});

// ---- the translator alone

const feed = (translator, ...updates) => {
  const c = new Conversation();
  for (const u of updates) for (const ev of translator.feed(u)) c.apply(ev);
  return c;
};
const chunk = (text, messageId, sessionUpdate = "agent_message_chunk") => ({ sessionUpdate, content: { type: "text", text }, messageId });

test("chunks join by message, and a chunk that names none goes on with the last", () => {
  const c = feed(new AcpTranslator(), chunk("a", "1", "agent_thought_chunk"), chunk("b", "1"), chunk("c"), chunk("d", "2"));
  assert.deepEqual(c.items.map((i) => [i.kind, i.text, i.done]), [["think", "a", true], ["text", "bc", true], ["text", "d", false]]);
});

test("messages told again: two in a row stay apart, and only then are they shown", () => {
  const translator = new AcpTranslator();
  assert.deepEqual(translator.feed(chunk("mine", undefined, "user_message_chunk")), []);
  translator.replaying = true;
  const c = feed(translator, chunk("one", undefined, "user_message_chunk"), chunk("two", undefined, "user_message_chunk"),
    { sessionUpdate: "user_message_chunk", content: { type: "image" } }, chunk("x", "1"), chunk("three", undefined, "user_message_chunk"));
  assert.deepEqual(c.items.map((i) => [i.text, i.images]), [["one\n\ntwo", 1], ["x", undefined], ["three", 0]]);
});

test("agy's tools in the words the window knows, and the rest in their own", () => {
  const look = (call) => { const { name, title } = toolOf(call, "/p"); return [name, title]; };
  assert.deepEqual([
    { name: "run_command", kind: "execute", title: "ls", rawInput: { CommandLine: "ls" } },
    { name: "read_file", kind: "read", title: "File a", rawInput: { Path: "/p/a" } },
    { name: "write_file", kind: "edit", title: "File a", locations: [{ path: "/p/a" }] },
    { name: "delete_file", kind: "delete", title: "File a", locations: [{ path: "/p/a" }] },
    { name: "invoke_subagent", kind: "other", title: "Run invoke_subagent", rawInput: { Role: "File Reader", Prompt: "Read" } },
    { name: "call_mcp_tool", kind: "other", rawInput: { ServerName: "docs", ToolName: "find_page" } },
    { name: "write_file", kind: "edit", locations: [{ path: "/b/walk_through.md" }], rawInput: { ArtifactMetadata: {} } },
    { name: "manage_task", kind: "other", title: "Run manage_task" },
    { kind: "search", title: "Look for x" },
    {},
  ].map(look), [["Bash", "ls"], ["Read", "Read a"], ["Write", "Write a"], ["Edit", "Delete a"], ["Agent", "File Reader"], ["mcp__docs__find_page", "find page (docs)"],
    ["Artifact", "Write its walk through"], ["manage_task", "Manage task"], ["Grep", "Look for x"], ["Tool", "Tool"]]);
});

test("a yes for good is offered when agy offers it, and nothing else is made up", () => {
  const params = { toolCall: { toolCallId: "1", name: "run_command", kind: "execute", rawInput: { CommandLine: "ls" } },
    options: [{ optionId: "a", name: "Allow", kind: "allow_once" }, { optionId: "b", name: "Always allow ls", kind: "allow_always" }, { optionId: "c", name: "Deny", kind: "reject_once" }] };
  assert.deepEqual(permissionAsk("p1", params, "/p").ask.choices, [{ index: 1, label: "Always allow ls" }]);
  assert.deepEqual([{ allow: true }, { allow: true, choice: 1 }, { allow: false }].map((a) => permissionOption(params, a)), ["a", "b", "c"]);
  assert.equal(permissionOption({ options: [] }, { allow: true }), null);
});

test("forms: many choices, plain fields, and what does not fit is refused", () => {
  const form = { message: "Set it up", requestedSchema: { properties: {
    many: { type: "array", title: "Which?", items: { anyOf: [{ const: "a", title: "A, really" }, { const: "b", title: "B" }] } },
    size: { type: "string", title: "Size?", enum: ["s", "l"] }, sure: { type: "boolean", title: "Sure?" }, count: { type: "integer", title: "How many?" }, name: { type: "string", title: "Name?" } } } };
  const ask = formAsk("f1", form);
  assert.equal(ask.reason, "Set it up");
  assert.deepEqual(ask.questions.map((q) => [q.question, q.multi, q.options.map((o) => o.label)]),
    [["Which?", true, ["A, really", "B"]], ["Size?", false, ["s", "l"]], ["Sure?", false, ["Yes", "No"]], ["How many?", false, []], ["Name?", false, []]]);
  assert.deepEqual(formContent(form, { "Which?": "A, really, B", "Size?": "l", "Sure?": "No", "How many?": "3", "Name?": "x" }), { many: ["a", "b"], size: "l", sure: false, count: 3, name: "x" });
  assert.throws(() => formContent(form, { "Size?": "huge" }), /one of its choices/);
  assert.throws(() => formContent(form, { "How many?": "few" }), /a number/);
});

test("a setting agy does not offer is null, so the window can leave it out", () => {
  const got = settings([{ id: "mode", category: "mode", type: "select", currentValue: "default", options: [{ group: "g", name: "G", options: [{ value: "default", name: "Default" }] }] }]);
  assert.deepEqual([got.model, got.models, got.effort, got.efforts, got.mode, got.modes[0].name], [null, null, null, null, "default", "Ask first"]);
});

// ---- before a chat starts

test("agy's saved conversations: newest first, without those in a chat, marking those open in a terminal", async () => {
  const home = mkdtempSync(join(tmpdir(), "herdr-chat-"));
  process.env.HERDR_CHAT_STATE = home;
  writeFileSync(join(home, "c.json"), JSON.stringify({ pid: process.pid, session: "33333333-3333-3333-3333-333333333333" }));
  const found = await agySessions(30, FAKE);
  assert.deepEqual(found.map((s) => [s.title, s.cwd, s.open]), [["Chat 2", "/p", true], ["Chat 1", "/p", false]]);
  assert.equal(await agySessions(30, ["/no/such/agy"]), null);
  assert.equal(openIn("nonsense").size, 0);
});

test("a folder is trusted for agy by agy's own answer or the chat's, never by Claude Code's", () => {
  const home = realpathSync(mkdtempSync(join(tmpdir(), "herdr-chat-")));
  const was = process.env.HOME;
  Object.assign(process.env, { HOME: home, CLAUDE_CONFIG_DIR: home, HERDR_CHAT_STATE: join(home, "state") });
  try {
    for (const f of ["a/in", "b", ".gemini/antigravity-cli"]) mkdirSync(join(home, f), { recursive: true });
    assert.equal(trusted(join(home, "a"), "agy"), false);
    writeFileSync(join(home, ".gemini/antigravity-cli/settings.json"), JSON.stringify({ trustedWorkspaces: [join(home, "a")] }));
    writeFileSync(join(home, ".claude.json"), JSON.stringify({ projects: { [join(home, "b")]: { hasTrustDialogAccepted: true } } }));
    assert.deepEqual(["a", "a/in", "b"].map((f) => trusted(join(home, f), "agy")), [true, false, false]);
    assert.deepEqual(["a", "b"].map((f) => trusted(join(home, f))), [false, true]);
  } finally {
    process.env.HOME = was;
  }
});
