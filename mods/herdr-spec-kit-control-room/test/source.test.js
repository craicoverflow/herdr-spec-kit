// The views import Herdr, so no test can draw them: these read their source instead.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

const source = (name) => readFileSync(new URL(`../${name}`, import.meta.url), "utf8");
const main = source("main.js");

test("the graph takes its colours from style.js, so it follows every theme", () => {
  assert.doesNotMatch(main, /["'`]#[0-9a-f]{3,8}["'`]/i);
  assert.doesNotMatch(main, /\bSITE\b|settings\(\)\.dark/);
});

test("the header and bottom line use the shared tabs and icons", () => {
  assert.doesNotMatch(main, /IBM Plex Mono|[●☰✕]/);
});

test("main.js takes its buttons from controls.js, with no status colours of its own", () => {
  assert.doesNotMatch(main, /\b(STATUS|RESULT)\b|\.dim\b/);
  assert.doesNotMatch(source("modal.js"), /export\s*\{\s*button/);
});

test("the rail and inspector slide, and the closing inspector goes after one shot, not a loop", () => {
  assert.match(main, /transition\("width", /);
  assert.match(main, /slot\("rail-slot"/);
  assert.match(main, /slot\("inspector-slot"/);
  assert.match(main, /timer\.after\(this\.motion\(\)\.pane,/);
});

const animated = ["main.js", "changes.js", "inspector.js"];

test("every animation's length comes from style.js, so Reduce Motion reaches all of them", () => {
  for (const name of animated) {
    assert.doesNotMatch(source(name), /\bMOTION\b|\bEASE\b/, name);
    assert.doesNotMatch(source(name), /transition\("[a-z]+", *\d|\.frames\([^)]*\d/, name);
  }
});

test("under Reduce Motion a spinner is a still mark, dashes hold and nothing counts up", () => {
  assert.equal(main.match(/\.frames\(/g).length, 1);
  assert.match(main, /ms \? el\.frames\(SPIN, ms\) : el\.child\(SPIN\[0\]\)/);
  assert.match(main, /still \? 0 : dashPhase/);
  assert.match(main, /this\.reduceMotion \? \{\} : recount/);
  assert.match(main, /finished \|\| this\.reduceMotion \? \{\} : costsAt/);
});

test("the review screen fades in another file, and its lines once read", () => {
  const changes = source("changes.js");
  assert.match(changes, /view\.fade\(cx, /);
  assert.match(changes, /\.opacity\(view\.fading \? 0 : 1\)\.transition\("opacity", view\.fadeMs\)/);
});
