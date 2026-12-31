// What the person is told about chats they are not looking at.

import { test } from "node:test";
import assert from "node:assert/strict";
import { news, words } from "../news.js";

const chat = (state, more = {}) => ({ id: "a", title: "Fix the login", cwd: "/x/app", kind: null, msg: "", turn: 1, state, ...more });

/** Feeds a chat's states one after another, as the bell does. Returns what was said and the sounds, in order. */
function watch() {
  let told = {};
  return (chats, { looking = [], shown = true } = {}) => {
    const r = news(told, [chats].flat(), { looking: (id) => looking.includes(id), shown });
    told = JSON.parse(JSON.stringify(r.told)); // it is kept as JSON
    return { said: r.say.map((s) => s.title), sound: r.sound, hush: r.hush };
  };
}
const quiet = { said: [], sound: null, hush: [] };
const asks = (msg, more) => chat("blocked", { kind: "permission", msg, ...more });

test("a chat that needs the person is said once, and again for its next question", () => {
  const see = watch();
  assert.deepEqual(see(chat("working")).said, []);
  assert.deepEqual(see(asks("Run it")), { said: ["“Fix the login” needs you"], sound: "blocked", hush: [] });
  assert.deepEqual(see(asks("Run it")), quiet);
  assert.equal(see(asks("Run that")).said.length, 1);
  assert.deepEqual(see(chat("working")).hush, ["a"], "a notice goes once it is dealt with");
  assert.equal(see(asks("Run that")).said.length, 1, "asked again later is asked again");
});

test("a turn that ends is said once, even one too short to be seen", () => {
  const see = watch();
  assert.deepEqual(see(chat("idle", { turn: 1 })), quiet, "an idle chat seen for the first time is not news");
  see(chat("working", { turn: 1 }));
  assert.deepEqual(see(chat("idle", { turn: 2 })), { said: ["“Fix the login” finished"], sound: "done", hush: [] });
  assert.deepEqual(see(chat("idle", { turn: 2, msg: "A new title" })), quiet);
  assert.deepEqual(see(chat("idle", { turn: 3 })).said, ["“Fix the login” finished"]);
});

test("nothing is said of the chat in front of the person, then or later", () => {
  const see = watch();
  see(chat("working"));
  const looked = see(asks("Run it"), { looking: ["a"] });
  assert.deepEqual([looked.said, looked.sound], [[], null]);
  assert.deepEqual(see(asks("Run it")), quiet, "they know, and closed the window");
  assert.deepEqual(see(asks("Run it"), { looking: ["b"] }), quiet);
});

test("while Herdr can't be seen the sound comes at once and the notice waits", () => {
  const see = watch();
  see(chat("working"));
  assert.deepEqual(see(asks("Run it"), { shown: false }), { said: [], sound: "blocked", hush: [] });
  assert.deepEqual(see(asks("Run it"), { shown: false }), quiet);
  assert.deepEqual(see(asks("Run it")), { said: ["“Fix the login” needs you"], sound: null, hush: [] });
  assert.deepEqual(see(asks("Run it")), quiet);
});

test("a notice that waited is dropped when the chat went on or was looked at", () => {
  for (const [next, more] of [[chat("working"), {}], [asks("Run it"), { looking: ["a"] }]]) {
    const see = watch();
    see(asks("Run it"), { shown: false });
    assert.deepEqual(see(next, more).said, []);
    assert.deepEqual(see(next).said, []);
  }
});

test("a crash is said; a chat the person ended is not", () => {
  const see = watch();
  see(chat("working"));
  assert.deepEqual(see(chat("done", { msg: "Error: it crashed" })).said, ["“Fix the login” stopped"]);
  const other = watch();
  other(chat("idle", { msg: "Error: out of quota" }));
  assert.deepEqual(other(chat("done", { msg: "Error: out of quota" })), quiet);
  assert.deepEqual(other([]), quiet);
});

test("a chat that is not listed for a moment, as when Herdr starts, is not said again", () => {
  const see = watch();
  see(asks("Run it"));
  see([]);
  assert.deepEqual(see(asks("Run it")), quiet);
  const away = watch();
  away(chat("working"));
  away(chat("done", { msg: "Error: it crashed" }), { shown: false });
  assert.deepEqual(away([]).said, ["“Fix the login” stopped"], "a crash nobody could see is said later");
  assert.deepEqual(away([]).said, []);
});

test("several chats: one sound, the more urgent", () => {
  const see = watch();
  see([chat("working"), chat("working", { id: "b" })]);
  const both = see([chat("idle", { turn: 2 }), asks("Run it", { id: "b" })]);
  assert.deepEqual([both.said.length, both.sound], [2, "blocked"]);
});

test("a chat that has not reported yet is not news, and keeps what was known", () => {
  const see = watch();
  see(asks("Run it"));
  assert.deepEqual(see(chat(null)), quiet);
  assert.deepEqual(see(asks("Run it")), quiet);
});

test("the words say which chat and what it wants, short enough for a toast", () => {
  const text = (c) => { const { title, body } = words(c); return `${title} | ${body}`; };
  assert.equal(text(asks("Run the tests")), "“Fix the login” needs you | Allow “Run the tests”?");
  assert.equal(text(asks("Approve this plan?")), "“Fix the login” needs you | Approve this plan?");
  assert.equal(text(asks("Pick a colour", { kind: "question" })), "“Fix the login” needs you | Pick a colour");
  assert.equal(text(chat("idle", { msg: "It builds." })), "“Fix the login” finished | It builds.");
  assert.equal(text(chat("idle", { msg: "Fix the login" })), "“Fix the login” finished | app");
  assert.equal(text(chat("idle", { msg: "Error: Out of quota" })), "“Fix the login” stopped | Out of quota");
  assert.equal(text(asks("Run it", { title: "" })), "A chat in app needs you | Allow “Run it”?"); // an older bridge
  assert.ok(words(asks("x", { title: "word ".repeat(20) })).title.length <= 44);
});
