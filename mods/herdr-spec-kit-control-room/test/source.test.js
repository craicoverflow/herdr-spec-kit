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
