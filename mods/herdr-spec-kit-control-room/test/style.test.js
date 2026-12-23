import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  FALLBACK_CODE_FONT, UI_FONT, MOTION, blendOver, codeFont, contrastRatio, duration, durations,
  isDark, luminance, palette, parseReduceMotion, strongerText,
} from "../style.js";

const themes = JSON.parse(readFileSync(new URL("../fixtures/themes.json", import.meta.url), "utf8"));
const LOOKS = ["slate", "dim", "cyan", "teal", "verified", "amber", "red"];
const RESULTS = ["pass", "fail", "timeout", "exit", "running"];
const SYNTAX = ["comment", "string", "number", "keyword", "variable", "key", "literal", "property",
  "tag", "attr", "attrValue", "heading", "code", "link", "plain"];

const atLeast = (min, fg, bg, what) => {
  const ratio = contrastRatio(fg, bg);
  assert.ok(ratio >= min, `${what}: ${fg} on ${bg} is ${ratio.toFixed(2)}, under ${min}`);
};

test("style.js is pure", () => {
  const source = readFileSync(new URL("../style.js", import.meta.url), "utf8");
  assert.doesNotMatch(source, /from\s+["'](herdr|gpui-kit)["']|import\s*\(?\s*["'](herdr|gpui-kit)["']/);
});

test("the code font is the terminal's when installed, else the fallback", () => {
  assert.equal(UI_FONT, "Geist");
  assert.equal(FALLBACK_CODE_FONT, "JetBrains Mono");
  assert.equal(codeFont({ font_family: "Berkeley Mono" }, ["Geist", "Berkeley Mono"]), "Berkeley Mono");
  for (const settings of [{ font_family: "" }, { font_family: null }, { font_family: "Absent" }, {}, null, undefined]) {
    assert.equal(codeFont(settings, ["Geist"]), "JetBrains Mono");
  }
  assert.equal(codeFont({ font_family: "Geist" }, undefined), "JetBrains Mono");
});

test("colours parse, blend and compare as WCAG says", () => {
  assert.equal(contrastRatio("#000", "#ffffff"), 21);
  assert.equal(luminance("#ffffff"), 1);
  assert.equal(blendOver("#00000080", "#ffffff"), "#7f7f7f");
  assert.equal(blendOver("#ff0000", "#ffffff"), "#ff0000");
  assert.equal(contrastRatio("#00000000", "#ffffff"), 1);
  assert.throws(() => luminance(undefined));
  assert.throws(() => luminance("red"));
});

test("stronger text is the first candidate that reads, else the best", () => {
  assert.equal(strongerText(["#999999", "#555555", "#000000"], "#ffffff"), "#555555");
  assert.equal(strongerText(["#eeeeee", "#999999"], "#ffffff"), "#999999");
});

test("dark or light comes from settings, else the background", () => {
  assert.equal(isDark(themes.graphite.colors, {}), true);
  assert.equal(isDark(themes.paper.colors, {}), false);
  assert.equal(isDark(themes.paper.colors, { dark: true }), true);
  assert.equal(isDark(themes.graphite.colors, { dark: false }), false);
});

test("Reduce Motion is on only for 1", () => {
  for (const out of ["1", "1\n"]) assert.equal(parseReduceMotion(out), true);
  for (const out of ["0", "", null, undefined, "yes", "2"]) assert.equal(parseReduceMotion(out), false);
});

test("durations are zero with Reduce Motion on", () => {
  assert.equal(duration(160, true), 0);
  assert.equal(duration(160, false), 160);
  assert.deepEqual(durations(true), Object.fromEntries(Object.keys(MOTION).map((k) => [k, 0])));
  const on = durations(false);
  assert.deepEqual(Object.keys(on), ["pane", "fade", "status", "ticker", "count", "spin"]);
  for (const k of ["pane", "fade"]) assert.ok(on[k] >= 120 && on[k] <= 200, k);
  assert.equal(on.status, 300);
  assert.equal(on.ticker, 300);
});

for (const [name, { light, colors }] of Object.entries(themes)) {
  const p = palette(colors, {});
  const background = colors.background;
  const canvas = colors.canvas;
  const groups = [background, canvas].map((under) => blendOver(p.groupBg, under));
  const surfaces = [background, canvas, ...groups];
  const fills = LOOKS.map((k) => p.status[k].fill);
  const tint = (key, under = background) => blendOver(p[key], under);
  // Plain, each tint, and a changed word's tint stacked on its line's.
  const code = {
    background,
    addBg: tint("addBg"),
    delBg: tint("delBg"),
    addWordBg: tint("addWordBg"),
    delWordBg: tint("delWordBg"),
    addStacked: tint("addWordBg", tint("addBg")),
    delStacked: tint("delWordBg", tint("delBg")),
  };

  test(`${name}: the palette matches the theme's lightness`, () => {
    assert.equal(p.dark, !light);
  });

  test(`${name}: the seven box looks are distinct and readable`, () => {
    assert.deepEqual(Object.keys(p.status), LOOKS);
    const pairs = LOOKS.map((k) => `${p.status[k].border.toLowerCase()} ${p.status[k].width}`);
    assert.equal(new Set(pairs).size, LOOKS.length, pairs.join(", "));
    for (const key of LOOKS) {
      const look = p.status[key];
      for (const under of [look.fill, ...surfaces]) {
        atLeast(3, look.border, under, `${name} ${key} border`);
        atLeast(3, look.mark, under, `${name} ${key} mark`);
      }
      atLeast(4.5, look.text, look.fill, `${name} ${key} text`);
      for (const [bg, under] of Object.entries(code)) atLeast(4.5, look.text, under, `${name} ${key} text on ${bg}`);
      atLeast(4.5, p.boxFg, look.fill, `${name} boxFg on ${key}`);
      atLeast(4.5, p.boxMuted, look.fill, `${name} boxMuted on ${key}`);
    }
  });

  test(`${name}: graph surfaces, pills, edges and attempt chips`, () => {
    const pills = surfaces.map((under) => blendOver(p.pillBg, under));
    for (const under of [...surfaces, ...pills]) {
      atLeast(4.5, p.pillText, under, `${name} pillText`);
      atLeast(4.5, p.boxFg, under, `${name} boxFg`);
      atLeast(4.5, p.boxMuted, under, `${name} boxMuted`);
    }
    for (const under of surfaces) {
      for (const edge of ["edge", "edgeMet", "edgeActive"]) atLeast(3, p[edge], under, `${name} ${edge}`);
    }
    assert.deepEqual(Object.keys(p.results), RESULTS);
    for (const key of RESULTS) {
      for (const under of [...fills, ...surfaces]) atLeast(4.5, p.results[key], under, `${name} chip ${key}`);
    }
  });

  test(`${name}: diff colours and syntax read on every tint`, () => {
    assert.notEqual(tint("hunkBg"), blendOver(background, background));
    atLeast(4.5, p.hunkText, tint("hunkBg"), `${name} hunkText`);
    atLeast(4.5, p.addMark, code.addBg, `${name} addMark`);
    atLeast(4.5, p.delMark, code.delBg, `${name} delMark`);
    assert.ok(p.gutterNum);
    assert.deepEqual(Object.keys(p.syntax), SYNTAX);
    for (const [bg, under] of Object.entries(code)) {
      atLeast(4.5, p.contextText, under, `${name} contextText on ${bg}`);
      for (const key of SYNTAX) atLeast(4.5, p.syntax[key], under, `${name} ${key} on ${bg}`);
    }
  });

  test(`${name}: buttons, tabs, rows and the focus ring`, () => {
    const { primary, secondary, quiet, disabled } = p.button;
    for (const state of ["fill", "hover", "pressed"]) {
      atLeast(4.5, primary.text, primary[state], `${name} primary ${state}`);
      atLeast(4.5, secondary.text, secondary[state], `${name} secondary ${state}`);
    }
    assert.equal(new Set([primary.fill, primary.hover, primary.pressed]).size, 3);
    assert.equal(new Set([secondary.fill, secondary.hover, secondary.pressed]).size, 3);
    assert.ok(secondary.border && disabled.text && disabled.border);
    for (const under of [background, colors.surface, quiet.hover, quiet.pressed]) {
      atLeast(4.5, quiet.text, under, `${name} quiet`);
    }
    for (const key of ["active", "inactive"]) atLeast(4.5, p.tab[key].text, p.tab[key].fill, `${name} ${key} tab`);
    for (const row of [p.hover, p.pressed]) {
      atLeast(4.5, quiet.text, blendOver(row, colors.surface), `${name} row`);
    }
    for (const under of [...surfaces, colors.surface]) atLeast(3, p.focusRing, under, `${name} focus ring`);
  });
}

test("paper has no dark graph card", () => {
  const { colors } = themes.paper;
  const p = palette(colors, {});
  const fills = [
    ...LOOKS.map((k) => p.status[k].fill),
    blendOver(p.groupBg, colors.canvas),
    blendOver(p.pillBg, colors.canvas),
  ];
  for (const fill of fills) assert.ok(luminance(fill) > 0.5, fill);
});

test("both themes are in the fixture", () => {
  assert.deepEqual(Object.keys(themes).sort(), ["graphite", "paper"]);
});

test("the palette is worked out once per theme, since views ask for it while drawing", () => {
  const { colors } = themes.paper;
  const first = palette({ ...colors }, {});
  assert.equal(palette({ ...colors }, {}), first);
  assert.notEqual(palette({ ...colors, accent: "#000000" }, {}), first);
  assert.equal(palette(colors, { dark: true }).dark, true);
});
