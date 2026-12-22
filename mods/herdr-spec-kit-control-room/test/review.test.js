import { test } from "node:test";
import assert from "node:assert/strict";
import { parsePatch, lineMaps } from "../review.js";

// The patches below are real `git diff` output for these base and head texts.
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
