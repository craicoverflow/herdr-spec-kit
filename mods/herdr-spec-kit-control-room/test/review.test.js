import { test } from "node:test";
import assert from "node:assert/strict";
import {
  parsePatch, lineMaps, commentKey, placeComments, placeFindings, formatRequest,
  modelOptions, reviewSentence, reviewButtonState, reviewCard, hasArtifact, commentableReason, isCommentable,
  diffTotals, commentState, withCommentState, unsentCount, withoutReview, askedSince,
} from "../review.js";

// The patches below are as `git diff` writes them for these base and head texts.
const BASE = ["a", "b", "-- old comment", "d", "e", "f", "g", "h", "i", "j", "k", "l", "last"];
const HEAD = ["a", "B", "++ new", "d", "e", "f", "g", "h", "i", "j", "k", "l", "last!"];
const PATCH = `diff --git a/f.sql b/f.sql
index 1111111..2222222 100644
--- a/f.sql
+++ b/f.sql
@@ -1,6 +1,6 @@
 a
-b
--- old comment
+B
+++ new
 d
 e
 f
@@ -10,4 +10,4 @@ i
 j
 k
 l
-last
\\ No newline at end of file
+last!
\\ No newline at end of file
`;

test("parsePatch numbers every row as the base and head files do", () => {
  const rows = parsePatch(PATCH);
  assert.deepEqual(rows.filter((r) => r.kind === "hunk"), [
    { kind: "hunk", text: "@@ -1,6 +1,6 @@", oldStart: 1, newStart: 1 },
    { kind: "hunk", text: "@@ -10,4 +10,4 @@ i", oldStart: 10, newStart: 10 },
  ]);
  for (const r of rows.filter((row) => row.kind !== "hunk")) {
    if (r.oldLine !== null) assert.equal(BASE[r.oldLine - 1], r.text);
    if (r.newLine !== null) assert.equal(HEAD[r.newLine - 1], r.text);
  }
  assert.deepEqual(rows.filter((r) => r.kind === "del").map((r) => [r.oldLine, r.newLine]),
    [[2, null], [3, null], [13, null]]);
  assert.deepEqual(rows.filter((r) => r.kind === "add").map((r) => [r.oldLine, r.newLine]),
    [[null, 2], [null, 3], [null, 13]]);
  assert.equal(rows.length, 2 + 6 + 2 + 3 + 2);
});

test("parsePatch skips rename headers, numbers a new file and takes a count of one as written", () => {
  const renamed = `diff --git a/old.py b/new.py
similarity index 90%
rename from old.py
rename to new.py
index 1111111..2222222 100644
--- a/old.py
+++ b/new.py
@@ -3 +3 @@ def f():
-    x = 1
+    x = 2
`;
  assert.deepEqual(parsePatch(renamed).slice(1), [
    { kind: "del", oldLine: 3, newLine: null, text: "    x = 1" },
    { kind: "add", oldLine: null, newLine: 3, text: "    x = 2" },
  ]);
  const created = `diff --git a/n b/n
new file mode 100644
index 0000000..2222222
--- /dev/null
+++ b/n
@@ -0,0 +1,2 @@
+one\r
+
`;
  assert.deepEqual(parsePatch(created).slice(1), [
    { kind: "add", oldLine: null, newLine: 1, text: "one" },
    { kind: "add", oldLine: null, newLine: 2, text: "" },
  ]);
});

test("parsePatch gives no rows for an empty, blank or header-only patch", () => {
  for (const text of ["", "  \n\n", null, undefined,
    "diff --git a/a b/b\nsimilarity index 100%\nrename from a\nrename to b\n"]) {
    assert.deepEqual(parsePatch(text), []);
  }
});

test("lineMaps gives each side's text by line number", () => {
  const { oldLines, newLines } = lineMaps(parsePatch(PATCH));
  assert.equal(oldLines.get(3), "-- old comment");
  assert.equal(newLines.get(3), "++ new");
  assert.equal(oldLines.get(4), "d");
  assert.equal(newLines.get(4), "d");
  assert.equal(newLines.get(7), undefined);
});

const OLD_HEAD = "1a2b3c4d5e6f", NEW_HEAD = "9f8e7d6c5b4a";
const FILES = {
  "a.py": {
    oldLines: new Map([[5, "gone"]]),
    newLines: new Map([[1, "x"], [8, "return total"], [10, "moved"], [12, "return total"], [20, ""]]),
  },
};
const comment = (over) => ({
  id: "c", path: "a.py", side: "new", line: 1, quote: "x", text: "t", head: NEW_HEAD, from: null, ...over,
});
const where = (list) => list.map((c) => [c.id, c.line, c.older]);

test("commentKey is scoped by machine, tasks file and task", () => {
  assert.equal(commentKey(undefined, "/p/tasks.md", "T1"), commentKey("", "/p/tasks.md", "T1"));
  const keys = [["", "/p/a", "T1"], ["box", "/p/a", "T1"], ["", "/p/b", "T1"], ["", "/p/a", "T2"]];
  assert.equal(new Set(keys.map((k) => commentKey(...k))).size, 4);
});

test("a comment stays on its line at the same head", () => {
  const { placed, unanchored } = placeComments(
    [comment({ id: "a" }), comment({ id: "b", side: "old", line: 5, quote: "gone" })], FILES, NEW_HEAD);
  assert.deepEqual(where(placed), [["a", 1, false], ["b", 5, false]]);
  assert.deepEqual(unanchored, []);
});

test("after the head moves, a comment follows its text to the nearest line, the smaller on a tie", () => {
  const input = [
    comment({ id: "near", line: 11, quote: "return total", head: OLD_HEAD }),
    comment({ id: "tie", line: 10, quote: "return total", head: OLD_HEAD }),
    comment({ id: "blank", line: 3, quote: "", head: OLD_HEAD }),
  ];
  const { placed } = placeComments(input, FILES, NEW_HEAD);
  assert.deepEqual(where(placed), [["near", 12, false], ["tie", 8, false], ["blank", 20, false]]);
  assert.equal(input[0].line, 11); // the stored comment is not changed
});

test("a comment whose text is gone goes above the files, on an older version", () => {
  const { placed, unanchored } = placeComments([
    comment({ id: "gone", line: 1, quote: "removed text", head: OLD_HEAD }),
    comment({ id: "side", side: "old", line: 1, quote: "x", head: OLD_HEAD }),
    comment({ id: "file", path: "b.py", head: OLD_HEAD }),
    comment({ id: "noLine", line: null, quote: null, head: OLD_HEAD }),
    comment({ id: "general", path: null, line: null, quote: null, head: OLD_HEAD }),
  ], FILES, NEW_HEAD);
  assert.deepEqual(placed, []);
  assert.deepEqual(where(unanchored), [
    ["gone", 1, true], ["side", 1, true], ["file", 1, true], ["noLine", null, false], ["general", null, false],
  ]);
});

const finding = (over) => ({
  severity: "blocker", path: "a.py", line: 1, side: "new", text: "f", quote: "x", ...over,
});

test("findings are placed as comments that name their review", () => {
  const review = { n: 2, label: "opus:medium", head: NEW_HEAD, findings: [
    finding(),
    finding({ severity: "suggestion" }),
    finding({ line: 99, quote: "return total" }), // outside the diff, though its text is in it
    finding({ line: 4, quote: null }),
    finding({ path: null, line: null, quote: null }),
  ] };
  const { placed, unanchored } = placeFindings(review, FILES, NEW_HEAD, [{ review: 2, finding: 1 }]);
  assert.deepEqual(placed, [{
    id: "r2f0", path: "a.py", side: "new", line: 1, quote: "x", text: "f", head: NEW_HEAD, older: false,
    from: { review: 2, finding: 0, severity: "blocker", label: "opus:medium" },
  }]);
  assert.deepEqual(unanchored.map((c) => [c.from.finding, c.path, c.line, c.older]),
    [[2, "a.py", 99, false], [3, "a.py", null, false], [4, null, null, false]]);
});

test("a finding follows its text after the head moves, and a review with no findings has none", () => {
  const review = { n: 1, label: "l", head: OLD_HEAD, findings: [finding({ line: 9, quote: "moved" })] };
  assert.deepEqual(where(placeFindings(review, FILES, NEW_HEAD).placed), [["r1f0", 10, false]]);
  // Another review's dropped finding does not drop this one.
  assert.equal(placeFindings(review, FILES, NEW_HEAD, [{ review: 2, finding: 0 }]).placed.length, 1);
  assert.deepEqual(placeFindings({ n: 1, head: NEW_HEAD }, FILES, NEW_HEAD), { placed: [], unanchored: [] });
});

test("formatRequest writes every item form, by path then line, removed first, then oldest", () => {
  const c = (path, line, quote, text, over) => ({ path, line, quote, text, side: "new", head: NEW_HEAD, ...over });
  const older = { older: true, head: OLD_HEAD };
  const text = formatRequest("https://github.com/o/r/pull/7", "9f8e7d6c5b4a3210", [
    c(null, null, null, "The README still names the old flag."),
    c("src/app.py", 80, "return total", "Round this to two places.", older),
    c("src/app.py", 57, "check(total)", "new side, same line"),
    c("src/app.py", 57, "check(total)", "Why was this check dropped?", { side: "old" }),
    c("src/app.py", 42, "total = a + b", "Use Decimal here, this is money."),
    c("src/app.py", 80, "log(total)", "Was this meant to go?", { ...older, side: "old" }),
    c("src/app.py", 42, undefined, "Second on 42.\n  Indented.\n\nLast."),
    c("src/app.py", null, null, "This file has no tests."),
    c("src/Z.py", 9, "", "blank line"),
    c("src/app.py", 100, "end", "a tenth item"),
  ]);
  assert.equal(text, `Review comments on https://github.com/o/r/pull/7 at 9f8e7d6. Address each one.

1. src/Z.py:9
   > 
   blank line
2. src/app.py
   This file has no tests.
3. src/app.py:42
   > total = a + b
   Use Decimal here, this is money.
4. src/app.py:42
   Second on 42.
     Indented.
   
   Last.
5. src/app.py:57 (removed line)
   > check(total)
   Why was this check dropped?
6. src/app.py:57
   > check(total)
   new side, same line
7. src/app.py:80 (removed line at 1a2b3c4, since changed)
   > log(total)
   Was this meant to go?
8. src/app.py:80 (line at 1a2b3c4, since changed)
   > return total
   Round this to two places.
9. src/app.py:100
   > end
   a tenth item
10. General
   The README still names the old flag.`);
});

const NOW = Date.parse("2026-12-22T12:00:00Z");
const NOT_RUNNING = "No coordinator is running.";

test("modelOptions puts Default first, then the list grouped by CLI", () => {
  const models = [
    { id: "claude/sonnet:low", cli: "claude", label: "sonnet:low" },
    { id: "agy/gemini", cli: "agy", label: "gemini" },
    { id: "claude/opus:medium", cli: "claude", label: "opus:medium" },
  ];
  assert.deepEqual(modelOptions(models, null), {
    groups: [
      { id: null, label: "Default", cli: null },
      { cli: "claude", items: [{ id: "claude/sonnet:low", label: "sonnet:low" },
        { id: "claude/opus:medium", label: "opus:medium" }] },
      { cli: "agy", items: [{ id: "agy/gemini", label: "gemini" }] },
    ],
    defaultOnly: false,
    error: null,
  });
});

test("modelOptions gives Default alone for an empty, missing or bad list", () => {
  const only = [{ id: null, label: "Default", cli: null }];
  for (const models of [[], undefined, null, "x"]) {
    assert.deepEqual(modelOptions(models, null), { groups: only, defaultOnly: true, error: null });
  }
  assert.deepEqual(modelOptions([{ id: "a/b", cli: "a", label: "b" }], "bad [review.models]"),
    { groups: only, defaultOnly: true, error: "bad [review.models]" });
});

test("reviewSentence names the task and any model", () => {
  assert.equal(reviewSentence("T3", null), "Review T3.");
  assert.equal(reviewSentence("T3", ""), "Review T3.");
  assert.equal(reviewSentence("T3", "claude/sonnet:low"), "Review T3 with claude/sonnet:low.");
});

const button = (over) => reviewButtonState({
  task: { review: null }, liveCoordinator: true, filesLoaded: true, hasFiles: true, askedAt: null,
  now: NOW, notRunningText: NOT_RUNNING, ...over,
});
const doneReview = { state: "done", closed: false };

test("the Review button is ready, or disabled with the first reason that applies", () => {
  assert.deepEqual(button({}), { label: "Review", disabled: false, tooltip: null });
  const off = (tooltip) => ({ label: "Review", disabled: true, tooltip });
  const all = { liveCoordinator: false, filesLoaded: false, hasFiles: false, task: { review: doneReview } };
  assert.deepEqual(button(all), off(NOT_RUNNING));
  assert.deepEqual(button({ ...all, liveCoordinator: true }), off("Reading the changes…"));
  assert.deepEqual(button({ hasFiles: false, task: all.task }), off("No code changes to review."));
  assert.deepEqual(button({ task: all.task }), off("Send or dismiss the last review first."));
});

test("a failed or closed review does not disable the Review button", () => {
  for (const review of [{ state: "failed", closed: false }, { state: "done", closed: true }]) {
    assert.deepEqual(button({ task: { review } }), { label: "Review", disabled: false, tooltip: null });
  }
});

test("a running review shows its model and time, whatever else is true", () => {
  const task = { review: { state: "running", label: "opus:medium", started: "2026-12-22T11:59:48Z" } };
  const running = { label: "Reviewing · opus:medium · 0m12s", disabled: true, tooltip: null };
  assert.deepEqual(button({ task }), running);
  assert.deepEqual(button({ task, liveCoordinator: false, askedAt: NOW }), running);
});

test("after a click the button says Asked for two minutes, then can be pressed again", () => {
  assert.deepEqual(button({ askedAt: NOW - 119999 }), { label: "Asked", disabled: true, tooltip: null });
  const late = "The coordinator has not started it";
  assert.deepEqual(button({ askedAt: NOW - 120000 }), { label: late, disabled: false, tooltip: null });
  assert.deepEqual(button({ askedAt: NOW - 120000, liveCoordinator: false }),
    { label: late, disabled: true, tooltip: NOT_RUNNING });
});

const reviewed = (review) => ({ id: "T3", review: { n: 2, label: "opus:medium", term: "t9", ...review } });

test("a finished review's card counts its findings", () => {
  assert.deepEqual(reviewCard(reviewed({ state: "done", blockers: 2, suggestions: 1 })), {
    kind: "review-done", task: "T3", n: 2, buttons: ["Open", "Dismiss"],
    text: "T3 · review by opus:medium: 2 blockers, 1 suggestion",
  });
  assert.equal(reviewCard(reviewed({ state: "done", blockers: 1, suggestions: 0 })).text,
    "T3 · review by opus:medium: 1 blocker, 0 suggestions");
  // A done review whose findings file did not read has no counts to give.
  assert.equal(reviewCard(reviewed({ state: "done" })).text, "T3 · review by opus:medium");
});

test("a failed review's card says why", () => {
  assert.deepEqual(reviewCard(reviewed({ state: "failed", why: "it timed out" })), {
    kind: "review-failed", task: "T3", n: 2, buttons: ["Dismiss"],
    text: "T3 · review by opus:medium failed: it timed out",
  });
});

test("a reviewer at a permission dialog has a card while Herdr says so", () => {
  const task = reviewed({ state: "running" });
  assert.deepEqual(reviewCard(task, [{ address: "t9", status: "blocked" }]), {
    kind: "review-dialog", task: "T3", term: "t9", buttons: ["Show agent"],
    text: "T3 · the reviewer waits at a permission dialog",
  });
  for (const terminals of [undefined, [], [{ address: "t9", status: "working" }],
    [{ address: "t1", status: "blocked" }], [{ address: "t9", status: "blocked", state: "finished" }]]) {
    assert.equal(reviewCard(task, terminals), null);
  }
});

test("there is no card without a review or once it is closed", () => {
  assert.equal(reviewCard({ id: "T3", review: null }), null);
  assert.equal(reviewCard({ id: "T3" }), null);
  assert.equal(reviewCard(reviewed({ state: "done", closed: true })), null);
  assert.equal(reviewCard(reviewed({ state: "failed", closed: true })), null);
});

test("a task has an artifact once it is done or accepted, or has a PR", () => {
  assert.equal(hasArtifact({ status: "done" }), true);
  assert.equal(hasArtifact({ status: "accepted" }), true);
  assert.equal(hasArtifact({ status: "running", pr: "u" }), true);
  assert.equal(hasArtifact({ status: "running", pr: null }), false);
});

// Each task also matches every later reason, so these check the order.
const reason = (task, foreign, expected) => {
  assert.equal(commentableReason(task, foreign), expected);
  assert.equal(isCommentable(task, foreign), expected === null);
};
test("read only: Merged comes first", () => reason({ merged: true, pr: null, status: "running" }, true, "Merged"));
test("read only: then No PR", () => reason({ pr: null, status: "accepted" }, true, "No PR"));
test("read only: then Task accepted", () => reason({ pr: "u", status: "accepted" }, true, "Task accepted"));
test("read only: then another branch", () => reason({ pr: "u", status: "running" }, true,
  "The PR is on another branch"));
test("read only: then the worker is on it", () => reason({ pr: "u", status: "running" }, false,
  "The worker is on it"));
test("a waiting, blocked or done task with a PR takes comments", () => {
  for (const status of ["waiting", "blocked", "done"]) reason({ pr: "u", status }, undefined, null);
});

test("diffTotals counts files and lines", () => {
  assert.equal(diffTotals([{ added: 100, removed: 30 }, { added: 20, removed: 0 }]), "2 files · +120 −30");
  assert.equal(diffTotals([{ added: 1, removed: 0 }]), "1 file · +1 −0");
  assert.equal(diffTotals([]), "0 files · +0 −0");
});

const mine = { id: "m", from: null };
const edited = { id: "e", from: { review: 2, finding: 0 } };

test("the comment store keeps one entry per task and drops an empty one", () => {
  assert.deepEqual(commentState(undefined, "k"), { comments: [], dropped: [] });
  const store = { other: { comments: [mine], dropped: [] } };
  const next = withCommentState(store, "k", { comments: [mine], dropped: [] });
  assert.deepEqual(commentState(next, "k").comments, [mine]);
  assert.deepEqual(Object.keys(store), ["other"]); // the value read is not changed
  assert.deepEqual(withCommentState(next, "k", { comments: [], dropped: [] }), store);
});

test("unsent counts comments and the kept findings of an unclosed done review, each once", () => {
  const review = { n: 2, state: "done", closed: false, findings: [{}, {}, {}] };
  const state = { comments: [mine, edited], dropped: [{ review: 2, finding: 1 }, { review: 1, finding: 2 }] };
  assert.equal(unsentCount({ review }, state), 3); // two comments and finding 2
  for (const other of [null, { ...review, closed: true }, { ...review, state: "running" }]) {
    assert.equal(unsentCount({ review: other }, state), 2);
  }
  assert.equal(unsentCount({ review: { n: 3, state: "done" } }, { comments: [], dropped: [] }), 0);
});

test("dismissing a review drops all its findings and keeps the person's comments", () => {
  const older = { id: "o", from: { review: 1, finding: 0 } };
  const state = { comments: [mine, edited, older], dropped: [{ review: 2, finding: 1 }, { review: 1, finding: 1 }] };
  assert.deepEqual(withoutReview(state, 2), { comments: [mine, older], dropped: [{ review: 1, finding: 1 }] });
});

test("an ask counts until the report shows another review", () => {
  assert.equal(askedSince(undefined, null), null);
  assert.equal(askedSince({ at: 5, n: null }, null), 5);
  assert.equal(askedSince({ at: 5, n: null }, { n: 1 }), null);
  assert.equal(askedSince({ at: 5, n: 1 }, { n: 1 }), 5);
  assert.equal(askedSince({ at: 5, n: 1 }, { n: 2 }), null);
});
