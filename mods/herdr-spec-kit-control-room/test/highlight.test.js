import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import { languageForPath, pairDiffRows, tokenizeLine, wordDiff } from "../highlight.js";
import { parsePatch } from "../review.js";

/** The spans as [kind, text] pairs, plain ones left out. */
const marked = (line, lang) => tokenizeLine(line, lang).filter((s) => s.kind !== "plain").map((s) => [s.kind, s.text]);
const joined = (spans) => spans.map((s) => s.text).join("");

const SAMPLES = {
  js: ["\tconst n = 0x1F + 1_000 + 2.5e3; // done", [["keyword", "const"], ["number", "0x1F"],
    ["number", "1_000"], ["number", "2.5e3"], ["comment", "// done"]]],
  py: ["    def f(x=1): return rb'a\\'b' + \"\"\"c\"\"\"  # why", [["keyword", "def"], ["number", "1"],
    ["keyword", "return"], ["string", "rb'a\\'b'"], ["string", '"""c"""'], ["comment", "# why"]]],
  go: ["func f() { x := `raw` + 'r' /* c */; return nil } // e", [["keyword", "func"], ["string", "`raw`"],
    ["string", "'r'"], ["comment", "/* c */"], ["keyword", "return"], ["keyword", "nil"], ["comment", "// e"]]],
  sh: ['  if [ $# -gt ${#x} ]; then echo "hi $USER" \'$1\' $1; fi # end', [["keyword", "if"],
    ["variable", "$#"], ["variable", "${#x}"], ["keyword", "then"], ["keyword", "echo"],
    ["string", '"hi $USER"'], ["string", "'$1'"], ["variable", "$1"], ["keyword", "fi"], ["comment", "# end"]]],
  json: ['  "a": ["b", -1.5e-3, true, null],', [["key", '"a"'], ["string", '"b"'], ["number", "-1.5e-3"],
    ["literal", "true"], ["literal", "null"]]],
  yaml: ['  - name: "x" # note', [["key", "name"], ["string", '"x"'], ["comment", "# note"]]],
  toml: ['port = 0x50 # p', [["key", "port"], ["number", "0x50"], ["comment", "# p"]]],
  css: ['  a { margin: -1.5em 50% "s" \'t\'; } /* c */', [["property", "margin"], ["number", "-1.5em"],
    ["number", "50%"], ["string", '"s"'], ["string", "'t'"], ["comment", "/* c */"]]],
  html: ['<a href="x" hidden>a = "b"</a><!-- c -->', [["tag", "a"], ["attr", "href"], ["attrValue", '"x"'],
    ["attr", "hidden"], ["tag", "a"], ["comment", "<!-- c -->"]]],
  md: ["run `npm test`, see [docs](a.md)", [["code", "`npm test`"], ["link", "[docs](a.md)"]]],
};

const MORE = [
  ["js", "s = 'a' + \"b\\\"\" + `c ${d}`; /* open", [["string", "'a'"], ["string", '"b\\""'],
    ["string", "`c ${d}`"], ["comment", "/* open"]]],
  ["js", "important(foo1, constructor, don't)", []],
  ["yaml", "port: 8080", [["key", "port"], ["number", "8080"]]],
  ["yaml", '"a b": it\'s 1.2.3 on 2024-01-02 at http://x/#y', [["key", '"a b"']]],
  ["yaml", "steps:", [["key", "steps"]]],
  ["toml", "[tool.x] # t", [["key", "[tool.x]"], ["comment", "# t"]]],
  ["toml", "[[bin]]", [["key", "[[bin]]"]]],
  ["toml", "  [1, 2],", [["number", "1"], ["number", "2"]]],
  ["toml", "a.b = 'c'", [["key", "a.b"], ["string", "'c'"]]],
  ["css", "a:hover {", []],
  ["css", "h1 { color: #123abc }", [["property", "color"]]],
  ["sh", "a#b --if \\\"x", []],
  ["md", "## Title `x`", [["heading", "## Title `x`"]]],
  ["md", "#tag and ``a ` b``", [["code", "``a ` b``"]]],
  ["html", "x < y = 'z' >", []],
];

test("highlight.js is pure", () => {
  const source = readFileSync(new URL("../highlight.js", import.meta.url), "utf8");
  assert.doesNotMatch(source, /from\s+["'](herdr|gpui-kit)["']|import\s*\(?\s*["'](herdr|gpui-kit)["']/);
});

test("a language is chosen by file name", () => {
  const names = {
    js: ["a.js", "a.mjs", "a.cjs", "a.jsx", "a.TS", "src/a.tsx", "a.mts", "a.cts"], py: ["a.py", "a.pyi", "a.pyw"],
    go: ["a.go"], sh: ["a.sh", "a.bash", "a.zsh", "a.ksh", "~/.bashrc", ".zshrc", ".profile"],
    json: ["a.json", "a.jsonc"], yaml: ["a.yaml", "a.yml"], toml: ["a.toml"], css: ["a.css", "a.scss"],
    html: ["a.html", "a.htm", "a.xhtml"], md: ["README.md", "a.markdown"],
  };
  for (const [lang, paths] of Object.entries(names)) {
    for (const path of paths) assert.equal(languageForPath(path), lang, path);
  }
  for (const path of ["Makefile", "a.svg", "a.txt", "js", "x.js/README", "a.constructor", "", null, undefined]) {
    assert.equal(languageForPath(path), null, String(path));
  }
});

test("each language marks its tokens", () => {
  for (const [lang, [line, want]] of Object.entries(SAMPLES)) assert.deepEqual(marked(line, lang), want, lang);
  for (const [lang, line, want] of MORE) assert.deepEqual(marked(line, lang), want, `${lang}: ${line}`);
});

test("spans always join back to the line, with neighbours of a kind merged", () => {
  const lines = [...Object.values(SAMPLES).map(([line]) => line), ...MORE.map(([, line]) => line),
    "", "\t \t", "  trailing  ", "'open \"open ` 😀 é <!-- [a]( ${", "\\".repeat(999)];
  for (const lang of Object.keys(SAMPLES)) {
    for (const line of lines) {
      const spans = tokenizeLine(line, lang);
      assert.equal(joined(spans), line, `${lang}: ${line}`);
      spans.forEach((s, i) => assert.notEqual(s.kind, spans[i - 1]?.kind, `${lang}: ${line}`));
    }
  }
});

test("unknown files, empty and very long lines are plain", () => {
  assert.deepEqual(tokenizeLine("\tconst a", null), [{ kind: "plain", text: "\tconst a" }]);
  assert.deepEqual(tokenizeLine("", "js"), [{ kind: "plain", text: "" }]);
  const long = `//${"x".repeat(999)}`;
  assert.deepEqual(tokenizeLine(long, "js"), [{ kind: "plain", text: long }]);
  assert.equal(tokenizeLine(long.slice(0, -1), "js")[0].kind, "comment");
});

const changed = (spans) => spans.filter((s) => s.changed).map((s) => s.text);

test("a one-word edit marks that word on both lines", () => {
  const { del, add } = wordDiff("\tconst total = count(a);", "\tconst total = count(b);");
  assert.deepEqual(changed(del), ["a"]);
  assert.deepEqual(changed(add), ["b"]);
  assert.equal(joined(del), "\tconst total = count(a);");
  assert.equal(joined(add), "\tconst total = count(b);");
});

test("an insertion is marked on the added line only", () => {
  const { del, add } = wordDiff("return the value", "return the new value");
  assert.deepEqual(changed(del), []);
  assert.equal(changed(add).length, 1);
  assert.match(changed(add)[0], /new/);
  assert.equal(joined(add), "return the new value");
});

test("lines with under 30% in common get no word tints", () => {
  assert.equal(wordDiff("alpha", "omega"), null);
  assert.equal(wordDiff("abc.defghij", "xyz.klmnopq"), null);
  assert.equal(wordDiff("", ""), null);
  assert.equal(wordDiff("", "added"), null);
  assert.notEqual(wordDiff("ab cdefghi", "ab klmnopq"), null); // exactly 3 of 10
  assert.equal(wordDiff("ab cdefghij", "ab klmnopqr"), null); // 3 of 11
});

test("very long lines get no word tints", () => {
  const long = "a ".repeat(500);
  assert.notEqual(wordDiff(long, long), null);
  assert.equal(wordDiff(`${long}b`, long), null);
  assert.equal(wordDiff(long, `${long}b`), null);
});

test("del and add runs pair by position", () => {
  const rows = parsePatch("@@ -1,4 +1,5 @@\n-a\n-b\n+c\n+d\n+e\n-f\n x\n+g\n");
  assert.deepEqual(rows.map((r) => r.kind), ["hunk", "del", "del", "add", "add", "add", "del", "context", "add"]);
  assert.deepEqual([...pairDiffRows(rows)].sort(([a], [b]) => a - b), [[1, 3], [2, 4], [3, 1], [4, 2]]);
});

test("only the differing middle is compared, and a huge one is skipped", () => {
  const dense = "a.".repeat(200);
  const { del, add } = wordDiff(`${dense}x;${dense}`, `${dense}y;${dense}`);
  assert.equal(joined(del), `${dense}x;${dense}`);
  assert.equal(changed(del)[0], "x");
  assert.equal(changed(add)[0], "y");
  // Over 40,000 cells: the app's engine interrupts a script that compares much more.
  assert.equal(wordDiff(`${"a.".repeat(101)}`, `${".b".repeat(100)}.`), null);
  assert.notEqual(wordDiff(`${"a.".repeat(100)}`, `${".b".repeat(100)}`), null);
});
