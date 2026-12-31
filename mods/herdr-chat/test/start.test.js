// What the start screen needs to know: whether a folder is trusted, and which conversations can go on.

import { test } from "node:test";
import assert from "node:assert/strict";
import { mkdirSync, mkdtempSync, realpathSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { savedSessions } from "../bridge/sessions.js";
import { accept, trusted } from "../bridge/trust.js";

test("a folder is trusted when Claude Code or the person said so, for it or a folder above it", () => {
  const home = realpathSync(mkdtempSync(join(tmpdir(), "herdr-chat-")));
  for (const f of ["a/in", "b", "ab"]) mkdirSync(join(home, f), { recursive: true });
  process.env.CLAUDE_CONFIG_DIR = home;
  process.env.HERDR_CHAT_STATE = join(home, "state");
  assert.equal(trusted(join(home, "a")), false); // no files at all
  writeFileSync(join(home, ".claude.json"), JSON.stringify({ projects: { [join(home, "a")]: { hasTrustDialogAccepted: true }, [join(home, "b")]: { hasTrustDialogAccepted: false } } }));
  assert.deepEqual(["a", "a/in", "b", "ab"].map((f) => trusted(join(home, f))), [true, true, false, false]);
  accept(join(home, "b"));
  assert.deepEqual(["b", "ab"].map((f) => trusted(join(home, f))), [true, false]);
});

test("saved conversations: titles, those open elsewhere, and those already in a chat", () => {
  const home = mkdtempSync(join(tmpdir(), "herdr-chat-"));
  process.env.HERDR_CHAT_STATE = join(home, "state");
  for (const f of ["projects/-p", "sessions", "state"]) mkdirSync(join(home, f), { recursive: true });
  const write = (id, ...lines) => writeFileSync(join(home, "projects/-p", `${id}.jsonl`), lines.map((l) => JSON.stringify({ cwd: "/p", ...l })).join("\n"));
  const said = (text) => ({ type: "user", uuid: "u", message: { role: "user", content: text } });
  write("typed", said("Fix it\nplease"));
  write("named", said("Fix it"), { type: "ai-title", aiTitle: "The fix" });
  write("empty", { type: "system" });
  write("elsewhere", said("Hello"));
  write("stale", said("Hello"));
  write("chat", said("Hello"));
  writeFileSync(join(home, "sessions/1.json"), JSON.stringify({ pid: process.pid, sessionId: "elsewhere" }));
  writeFileSync(join(home, "sessions/2.json"), JSON.stringify({ pid: 2 ** 30, sessionId: "stale" }));
  writeFileSync(join(home, "state/c.json"), JSON.stringify({ pid: process.pid, session: "chat" }));
  const found = Object.fromEntries(savedSessions(30, home).map((s) => [s.id, [s.title, s.open]]));
  assert.deepEqual(found, { typed: ["Fix it", false], named: ["The fix", false], elsewhere: ["Hello", true], stale: ["Hello", false] });
});
