import { test } from "node:test";
import assert from "node:assert/strict";
import { Conversation, coalesce } from "../conversation.js";
import { counts, diffLines, fromPatch, hunks } from "../diff.js";
import { describe, reply, suggestionLabel, toolTitle } from "../asks.js";
import { ClaudeTranslator, clipResult, currentBranch, history, typedText } from "../claude.js";
import { Paste, plain, statusReport } from "../bridge/terminal.js";

test("joining deltas changes how many events there are, not what they make", () => {
  const events = [
    { k: "item", item: { id: "a", kind: "text", text: "" } }, { k: "delta", id: "a", text: "x" }, { k: "delta", id: "a", text: "y" },
    { k: "item", item: { id: "b", kind: "text", text: "" } }, { k: "delta", id: "b", text: "1" }, { k: "delta", id: "a", text: "z" },
  ];
  const joined = coalesce(events);
  assert.equal(joined.length, 5);
  const build = (list) => { const c = new Conversation(); structuredClone(list).forEach((e) => c.apply(e)); return c.snapshot(); };
  assert.deepEqual(build(joined), build(events));
});

test("events about something unknown change nothing", () => {
  const c = new Conversation();
  for (const ev of [{ k: "delta", id: "x", text: "a" }, { k: "patch", id: "x", set: {} }, { k: "last", id: "x" }, { k: "drop", id: "x" }, { k: "new-in-v9" }]) assert.equal(c.apply(ev), null);
  assert.deepEqual(c.items, []);
});

test("a diff rebuilds both sides", () => {
  const texts = ["", "a\n", "a\nb\nc\nd\n", "b\nc\nx\nd\ne\n", "z\n", "a\na\nb\na\n"];
  for (const before of texts) {
    for (const after of texts) {
      const rows = diffLines(before, after);
      const side = (skip) => rows.filter((r) => r.kind !== skip).map((r) => `${r.text}\n`).join("");
      assert.equal(side("add"), before);
      assert.equal(side("del"), after);
    }
  }
  assert.deepEqual(counts(diffLines("a\nb\n", "a\nc\nd\n")), { added: 2, removed: 1 });
});

test("hunks keep line numbers and mark what is left out", () => {
  const before = Array.from({ length: 40 }, (_, i) => `l${i + 1}`);
  const after = [...before];
  after[4] = "X";
  after[30] = "Y";
  const rows = hunks(diffLines(before.join("\n"), after.join("\n")), 1);
  assert.deepEqual(rows.map((r) => r.kind), ["ctx", "del", "add", "ctx", "gap", "ctx", "del", "add", "ctx"]);
  assert.equal(rows[6].old, 31);
});

test("a structured patch becomes numbered rows", () => {
  assert.deepEqual(fromPatch([{ oldStart: 5, newStart: 6, lines: [" a", "-b", "+c", "\\ No newline"] }]),
    [{ kind: "ctx", text: "a", old: 5, new: 6 }, { kind: "del", text: "b", old: 6 }, { kind: "add", text: "c", new: 7 }]);
});

test("a permission shows the whole command, and a choice sends back its own suggestion", () => {
  const request = { tool_name: "Bash", input: { command: "rm -rf x\necho hi" }, tool_use_id: "t", permission_suggestions: [
    { type: "somethingNew", destination: "session" },
    { type: "addRules", rules: [{ toolName: "Bash", ruleContent: "echo hi" }], behavior: "allow", destination: "localSettings" },
  ] };
  const ask = describe("r", request, "/w");
  assert.equal(ask.code, "rm -rf x\necho hi");
  assert.deepEqual(ask.choices, [{ index: 1, label: "Always allow Bash(echo hi) in this project" }]);
  assert.deepEqual(reply(request, { allow: true, choice: 1 }).updatedPermissions, [request.permission_suggestions[1]]);
  assert.equal(reply(request, { allow: true }).updatedPermissions, undefined);
  assert.equal(reply(request, { allow: false }).behavior, "deny");
});

test("a suggestion that denies is never offered as allowing", () => {
  assert.equal(suggestionLabel({ type: "addRules", rules: [{ toolName: "Bash" }], behavior: "deny", destination: "session" }), null);
});

test("titles say what a call does", () => {
  assert.equal(toolTitle("Read", { file_path: "/w/src/a.js" }, "/w"), "Read src/a.js");
  assert.equal(toolTitle("Bash", { command: "ls\npwd" }), "ls");
  assert.equal(toolTitle("mcp__home_assistant__get_state", {}), "get state (home assistant)");
});

test("the end of a long output is what is kept", () => {
  assert.deepEqual(clipResult("short"), { result: "short", more: 0 });
  assert.equal(clipResult(`${"a".repeat(5000)}Z`).result.at(-1), "Z");
});

const user = (uuid, parentUuid, content, more = {}) => ({ type: "user", uuid, parentUuid, message: { role: "user", content }, ...more });
const agent = (uuid, parentUuid, id, ...content) => ({ type: "assistant", uuid, parentUuid, message: { id, content } });

test("a rewound transcript shows only the branch it ended on", () => {
  const lines = [user("1", null, "first"), agent("2", "1", "m1", { type: "text", text: "old" }), user("3", "1", "second try"), agent("4", "3", "m2", { type: "text", text: "new" })];
  assert.deepEqual(currentBranch(lines).map((l) => l.uuid), ["1", "3", "4"]);
});

test("the chain runs through lines that are not messages", () => {
  const link = (uuid, parentUuid, type, subtype) => ({ type, subtype, uuid, parentUuid });
  const lines = [user("1", null, "first"), link("a", "1", "attachment"), agent("2", "a", "m1", { type: "text", text: "one" }),
    link("d", "2", "system", "turn_duration"), user("3", "d", "second"), agent("4", "3", "m2", { type: "text", text: "two" }),
    { ...link("c", null, "system", "compact_boundary"), logicalParentUuid: "4" }, user("s", "c", "summary", { isCompactSummary: true }), user("5", "s", "third")];
  const c = new Conversation();
  history(lines, new ClaudeTranslator()).forEach((e) => c.apply(e));
  assert.deepEqual(c.items.map((i) => (i.kind === "note" ? "NOTE" : i.text)), ["first", "one", "second", "two", "NOTE", "third"]);
});

test("calls made side by side all keep their results", () => {
  const call = (id) => ({ type: "tool_use", id, name: "Read", input: {} });
  const result = (id) => [{ type: "tool_result", tool_use_id: id, content: id }];
  const lines = [user("1", null, "go"), agent("2", "1", "m1", call("A")), agent("3", "2", "m1", call("B")),
    user("4", "2", result("A")), user("5", "3", result("B")), agent("6", "5", "m2", { type: "text", text: "both" })];
  const c = new Conversation();
  history(lines, new ClaudeTranslator()).forEach((e) => c.apply(e));
  assert.deepEqual(c.items.map((i) => i.result ?? i.text), ["go", "A", "B", "both"]);
  assert.ok(c.items.filter((i) => i.kind === "tool").every((i) => i.state === "ok"));
});

test("history keeps typed words and commands, and leaves out what Claude Code adds", () => {
  assert.equal(typedText(user("1", null, "hi")), "hi");
  assert.equal(typedText(user("1", null, "<command-name>/compact</command-name><command-args>keep x</command-args>")), "/compact keep x");
  for (const text of ["<local-command-stdout>x</local-command-stdout>", "<task-notification>x", "[Request interrupted by user]"]) assert.equal(typedText(user("1", null, text)), null);
  assert.equal(typedText(user("1", null, "hi", { isMeta: true })), null);
});

const read = (...chunks) => {
  const got = [];
  const p = new Paste({ line: (t) => got.push(t), interrupt: () => got.push("INT") });
  chunks.forEach((c) => p.push(c));
  return got;
};

test("a pasted message keeps its lines, however it is cut up", () => {
  const whole = "\x1b[200~one\rtwo\nthree é🙂\x1b[201~\r";
  const want = ["one\ntwo\nthree é🙂"];
  assert.deepEqual(read(whole), want);
  for (let i = 1; i < whole.length; i++) {
    if (whole.slice(0, i) === "\x1b") continue; // a lone Esc is the Esc key
    assert.deepEqual(read(whole.slice(0, i), whole.slice(i)), want, `cut at ${i}`);
  }
});

test("typing, keys and Esc in the terminal", () => {
  assert.deepEqual(read("helo\x7flo\x1b[A\r", "\r", "\x1b"), ["hello", "INT"]);
});

test("the status says what the person must do, and a title cannot break out of it", () => {
  const decode = (s, field = "msg") => Buffer.from(new RegExp(`${field}=([^\x1b:]*)`).exec(s)[1], "base64").toString();
  const blocked = statusReport({ items: [], meta: { state: "requires_action" }, asks: [{ kind: "command", title: "Run \x1b]0;x\x07" }] });
  assert.match(blocked, /^\x1b\]7501;state=blocked:app=herdr-chat:kind=permission:msg=/);
  assert.equal(decode(blocked), "Run ]0;x");
  const working = statusReport({ items: [{ kind: "user", text: "Fix the build\nplease" }], meta: { state: "running" }, asks: [] });
  assert.match(working, /state=working/);
  assert.equal(decode(working), "Fix the build");
  const items = [{ kind: "user", text: "Fix the build" }, { kind: "text", text: "Done: it builds.\nMore" }];
  const idle = statusReport({ items, meta: { state: "idle" }, asks: [] });
  assert.deepEqual([decode(idle), decode(idle, "title")], ["Done: it builds.", "Fix the build"]);
  assert.equal(decode(statusReport({ items, meta: { state: "running" }, asks: [{ kind: "command", title: "Run it" }] }), "title"), "Fix the build");
  assert.equal(plain("a\x1b[2Jb\tc\nd"), "a[2Jb\tc\nd");
});
