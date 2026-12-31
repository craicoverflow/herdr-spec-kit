// A mod can only import from its own folder, so two files are copies of the control room's.

import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

for (const name of ["style.js", "highlight.js"]) {
  test(`${name} is the control room's`, () => {
    const read = (mod) => readFileSync(new URL(`../../${mod}/${name}`, import.meta.url), "utf8");
    assert.equal(read("herdr-chat"), read("herdr-spec-kit-control-room"), `copy mods/herdr-spec-kit-control-room/${name} here`);
  });
}
