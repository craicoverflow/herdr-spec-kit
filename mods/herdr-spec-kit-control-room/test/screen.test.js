import { test } from "node:test";
import assert from "node:assert/strict";
import { lineMaps, parsePatch } from "../review.js";
import {
  openReviewOf, pathsNeeded, screenItems, requestBody, afterSend, saveComment, removeComment, wrap, listRows,
  preparePatch, mergeSpans, rowSpans,
} from "../screen.js";

const HEAD = "abcdef1234567";
const rows = parsePatch("@@ -1,2 +1,2 @@\n a\n-b\n+B\n");
const files = { "f": lineMaps(rows) };
const review = { n: 1, state: "done", closed: false, label: "opus", head: HEAD, ended: "2026-01-05T10:00:00Z",
  findings: [
    { severity: "blocker", path: "f", line: 2, side: "new", quote: "B", text: "found" },
    { severity: "suggestion", path: null, line: null, side: "new", quote: null, text: "general" },
  ] };
const empty = { comments: [], dropped: [] };
const target = { path: "f", side: "old", line: 2, quote: "b", head: HEAD };
const mine = (at, id) => saveComment(empty, target, `said ${id}`, null, at, id);
const items = (state) => screenItems(state, review, files, HEAD);

test("only an unclosed done review with readable findings is open", () => {
  assert.equal(openReviewOf({ review }), review);
  for (const task of [undefined, { review: null }, { review: { ...review, closed: true } },
    { review: { ...review, state: "running" } }, { review: { ...review, findings: undefined } }]) {
    assert.equal(openReviewOf(task), null);
  }
  assert.equal(openReviewOf({ review }, true), null);
});

test("the patches needed are those of commented text files", () => {
  const list = [{ path: "f" }, { path: "g" }, { path: "h", binary: true }];
  const state = { comments: [{ path: "h" }, { path: "gone" }], dropped: [] };
  assert.deepEqual(pathsNeeded(list, state, review), ["f"]);
});

test("comments and findings are listed oldest first, and sent that way", () => {
  const before = items(mine(1, "early"));
  assert.deepEqual(before.placed.map((i) => i.id), ["early", "r1f0"]);
  assert.deepEqual(before.unanchored.map((i) => i.id), ["r1f1"]);
  const body = requestBody("u", HEAD, items(mine(Date.parse("2027-01-01"), "late")));
  assert.equal(body, `Review comments on u at abcdef1. Address each one.

1. f:2 (removed line)
   > b
   said late
2. f:2
   > B
   found
3. General
   general`);
});

test("an edited finding replaces its original, and dropping it keeps it gone", () => {
  const [found] = items(empty).placed;
  const state = saveComment(empty, { item: found }, "reworded", review, 5, "unused");
  assert.deepEqual(state.comments.map((c) => [c.id, c.text, c.line, c.quote, c.head, c.from.finding]),
    [["r1f0", "reworded", 2, "B", HEAD, 0]]);
  assert.deepEqual(items(state).placed.map((i) => i.text), ["reworded"]);
  assert.deepEqual(items(removeComment(state, items(state).placed[0])).placed, []);
  assert.deepEqual(items(removeComment(empty, found)).placed, []); // untouched
});

test("editing a moved comment changes only its text", () => {
  const state = saveComment(empty, { ...target, line: 9, head: "old" }, "one", null, 1, "m");
  const [moved] = screenItems(state, null, files, HEAD).placed;
  assert.equal(moved.line, 2);
  const next = saveComment(state, { item: moved }, "two", null, 2, "x");
  assert.deepEqual(next.comments, [{ ...state.comments[0], text: "two" }]);
});

test("after a send only what went unchanged is cleared, and the review's findings are dealt with", () => {
  const sent = mine(1, "a").comments;
  const later = { comments: [{ ...sent[0], text: "changed since" }, ...mine(2, "b").comments], dropped: [] };
  assert.equal(afterSend(later, sent, review).comments.length, 2);
  const done = afterSend(mine(1, "a"), sent, review);
  assert.deepEqual(done, { comments: [], dropped: [{ review: 1, finding: 0 }, { review: 1, finding: 1 }] });
  assert.deepEqual(screenItems(done, review, files, HEAD), { placed: [], unanchored: [] });
  assert.deepEqual(afterSend(empty, [], null), empty);
});

test("wrap cuts at spaces and keeps blank lines", () => {
  assert.deepEqual(wrap("aa bb cc\n\nabcdefg", 5), ["aa bb", "cc", "", "abcde", "fg"]);
});

test("the list puts cards, the text box and their buttons under their line, one key each", () => {
  const list = (over) => listRows({ rows, items: items(mine(1, "a")).placed, editor: null, selected: null,
    canAct: true, cols: 40, lineH: 20, ...over });
  const keys = (over) => list(over).map((r) => r.key);
  assert.deepEqual(keys(), ["l:0", "l:1", "l:2", "c:a", "l:3", "c:r1f0"]);
  assert.deepEqual(keys({ selected: "a" }), ["l:0", "l:1", "l:2", "c:a", "edit:a", "remove:a", "l:3", "c:r1f0"]);
  assert.deepEqual(keys({ selected: "a", canAct: false }), keys());
  assert.deepEqual(keys({ editor: { side: "new", line: 1 } }),
    ["l:0", "l:1", "ed", "save", "cancel", "l:2", "c:a", "l:3", "c:r1f0"]);
  assert.deepEqual(keys({ editor: { item: { id: "a" } } }),
    ["l:0", "l:1", "l:2", "ed", "save", "cancel", "l:3", "c:r1f0"]);
  assert.deepEqual(keys({ editor: { side: "new", line: 99 } }).slice(0, 4), ["ed", "save", "cancel", "l:0"]);
  assert.equal(list({ cols: 4 }).find((r) => r.key === "c:a").h, 20 * 3 + 12);
});

test("wide glyphs wrap sooner than narrow ones, and nothing is lost", () => {
  assert.equal(wrap("i".repeat(30), 20).length, 1);
  assert.ok(wrap("W".repeat(20), 20).length > 1);
  assert.ok(wrap("漢".repeat(15), 20).length > 1);
  const long = "😀".repeat(30);
  assert.equal(wrap(long, 7).join(""), long);
  assert.ok(wrap(long, 7).every((line) => !/^[\udc00-\udfff]|[\ud800-\udbff]$/.test(line)));
  assert.equal(wrap("ab", 0.1).join(""), "ab");
});

test("changed words split the syntax spans without losing a character", () => {
  const spans = [{ kind: "keyword", text: "const" }, { kind: "plain", text: " total = " }, { kind: "number", text: "1" }];
  const words = [{ text: "const to", changed: false }, { text: "tal", changed: true }, { text: " = 1", changed: false }];
  assert.deepEqual(mergeSpans(spans, words), [
    { kind: "keyword", text: "const", changed: false }, { kind: "plain", text: " to", changed: false },
    { kind: "plain", text: "tal", changed: true }, { kind: "plain", text: " = ", changed: false },
    { kind: "number", text: "1", changed: false }]);
  assert.deepEqual(mergeSpans(spans, null).map((s) => s.changed), [false, false, false]);
  const spaced = [["plain", "\t"], ["keyword", "if"], ["plain", " "], ["number", "1"]];
  assert.deepEqual(mergeSpans(spaced.map(([kind, text]) => ({ kind, text })), null).map((s) => [s.kind, s.text]),
    [["keyword", "\tif "], ["number", "1"]]);
});

test("a patch's rows are highlighted when first asked for, paired lines with their changed words", () => {
  const patch = preparePatch(parsePatch("@@ -1,2 +1,2 @@\n \tx\n-const a = 1;\n+const a = 2;\n"), "src/a.js");
  assert.equal(patch.longest, "@@ -1,2 +1,2 @@".length); // the hunk header is the widest here
  const del = rowSpans(patch, 2);
  assert.deepEqual(del.filter((s) => s.changed), [{ kind: "number", text: "1", changed: true }]);
  assert.equal(del.map((s) => s.text).join(""), "const a = 1;");
  assert.deepEqual(rowSpans(patch, 3).filter((s) => s.changed).map((s) => s.text), ["2"]);
  assert.equal(rowSpans(patch, 2), del); // kept
  assert.deepEqual(rowSpans(patch, 1), [{ kind: "plain", text: "\tx", changed: false }]);
  assert.deepEqual(rowSpans(preparePatch(patch.rows, "notes.txt"), 3).map((s) => s.kind), ["plain", "plain", "plain"]);
});
