// The control room's design tokens: fonts, colours, sizes and durations.
// Pure: no herdr or gpui-kit, so node --test covers it. Views pass in theme() and settings().

export const UI_FONT = "Geist";
export const FALLBACK_CODE_FONT = "JetBrains Mono";

export const RADIUS_SM = 4;
export const RADIUS_MD = 8;
export const ICON_SIZE = 14;

/** The terminal's font when this machine has it, else the fallback. */
export function codeFont(settingsObj, installedFonts) {
  const family = settingsObj?.font_family;
  return family && installedFonts?.includes(family) ? family : FALLBACK_CODE_FONT;
}

/** [r, g, b, a] of #rgb, #rrggbb or #rrggbbaa: channels 0-255, alpha 0-1. Throws on anything else. */
function parse(hex) {
  const m = /^#([0-9a-f]{3}|[0-9a-f]{6}|[0-9a-f]{8})$/i.exec(hex);
  if (!m) throw new Error(`not a hex colour: ${hex}`);
  const s = m[1].length === 3 ? [...m[1]].map((c) => c + c).join("") : m[1];
  const [r, g, b, a = 255] = s.match(/../g).map((pair) => parseInt(pair, 16));
  return [r, g, b, a / 255];
}

/** `fgHex` painted over the opaque `bgHex`, as #rrggbb. */
export function blendOver(fgHex, bgHex) {
  const [r, g, b, a] = parse(fgHex);
  const under = parse(bgHex);
  const mixed = [r, g, b].map((c, i) => Math.round(c * a + under[i] * (1 - a)));
  return `#${mixed.map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}

/** WCAG 2.x relative luminance of an opaque colour. */
export function luminance(hex) {
  const [r, g, b] = parse(hex).slice(0, 3).map((c) => {
    const s = c / 255;
    return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

/** WCAG 2.x contrast of `fgHex` (blended when translucent) on the opaque `bgHex`: 1 to 21. */
export function contrastRatio(fgHex, bgHex) {
  const [a, b] = [luminance(blendOver(fgHex, bgHex)), luminance(bgHex)];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}

/** The first of `candidates` with at least `min` contrast on `bg`; if none has, the best of them. */
export function strongerText(candidates, bg, min = 4.5) {
  return candidates.find((c) => contrastRatio(c, bg) >= min)
    ?? candidates.reduce((best, c) => (contrastRatio(c, bg) > contrastRatio(best, bg) ? c : best));
}

export function isDark(themeColors, settingsObj) {
  return settingsObj?.dark !== undefined ? settingsObj.dark !== false : luminance(themeColors.background) < 0.5;
}

// Contrast is verified for graphite (DARK) and paper (LIGHT) by test/style.test.js.
// A changed word's tint may sit on its line's tint: the text colours read on both.
const DARK = {
  // The graph
  groupBg: "#fbbf240a", groupBorder: "#fbbf2455",
  edge: "#6b7894", edgeMet: "#3cc9b4", edgeActive: "#6cc4ee",
  pillBg: "#202227", pillBorder: "#ffffff24", pillText: "#c3c5ca",
  boxMuted: "#aeb0b5",
  // Diffs
  addBg: "#3fb9501c", delBg: "#f852491c", addWordBg: "#3fb95033", delWordBg: "#f8524933",
  hunkBg: "#96b2d724", hunkText: "#b4c6e0",
  gutterNum: "#6f7278", addMark: "#7ee08f", delMark: "#ffa29c", contextText: "#c9cbcf",
};
const LIGHT = {
  groupBg: "#8a5a000a", groupBorder: "#8a5a0055",
  edge: "#7a808c", edgeMet: "#0b6e63", edgeActive: "#0a6a9e",
  pillBg: "#ffffff", pillBorder: "#00000026", pillText: "#45464b",
  boxMuted: "#55565b",
  addBg: "#1f883d17", delBg: "#c93c2c14", addWordBg: "#1f883d2e", delWordBg: "#c93c2c26",
  hunkBg: "#1f62d014", hunkText: "#3d4f70",
  gutterNum: "#9a9ca1", addMark: "#0a5c2b", delMark: "#9f1d28", contextText: "#3a3b40",
};

// A box's look, by model.js's color() and "verified": [border (and mark), fill, text, border width].
const LOOKS = {
  dark: {
    slate: ["#6b7894", "#181a1f", "#b4bdd0", 1.6],
    dim: ["#909196", "#1d1f23", "#c0c1c5", 1.6],
    cyan: ["#6cc4ee", "#142029", "#93d5f8", 1.6],
    teal: ["#3cc9b4", "#122220", "#6fdecb", 1.6],
    verified: ["#3cc9b4", "#132b27", "#6fdecb", 2.4],
    amber: ["#e5b454", "#262117", "#f0c97c", 1.6],
    red: ["#f08088", "#281a1e", "#ffadb3", 1.6],
  },
  light: {
    slate: ["#6f7a8c", "#f5f6f8", "#414a59", 1.6],
    dim: ["#66676c", "#ededef", "#47484d", 1.6],
    cyan: ["#0a6a9e", "#e8f4fb", "#07527c", 1.6],
    teal: ["#0b6e63", "#e6f5f2", "#08544b", 1.6],
    verified: ["#0b6e63", "#d5efe9", "#08544b", 2.4],
    amber: ["#8a5a00", "#fcf2dc", "#6b4500", 1.6],
    red: ["#b4232f", "#fceaea", "#951b26", 1.6],
  },
};

// Token colours; `plain` is the theme's foreground.
const SYNTAX = {
  dark: {
    comment: "#aab2bd", string: "#b5dc9b", number: "#ebca8a", keyword: "#d2bcf5", variable: "#f5b5bc",
    key: "#a9ccf7", literal: "#eeb58e", property: "#a9ccf7", tag: "#8fd6c9", attr: "#ebca8a",
    attrValue: "#b5dc9b", heading: "#a9ccf7", code: "#eeb58e", link: "#93c0ff",
  },
  light: {
    comment: "#4d5764", string: "#0a5328", number: "#763e00", keyword: "#642aa8", variable: "#8c2f39",
    key: "#0a478f", literal: "#763e00", property: "#0a478f", tag: "#08544b", attr: "#763e00",
    attrValue: "#0a5328", heading: "#0a478f", code: "#84285f", link: "#0e4aa6",
  },
};

/** `ink` at an alpha (two hex digits) over the opaque `bg`. */
const shade = (ink, alpha, bg) => blendOver(`${blendOver(ink, bg)}${alpha}`, bg);

function buttons(t, quietText) {
  return {
    primary: {
      fill: t.solid,
      text: t.solid_foreground,
      hover: shade(t.solid_foreground, "1f", t.solid),
      pressed: shade(t.solid_foreground, "38", t.solid),
    },
    secondary: {
      fill: t.raised,
      text: t.foreground,
      border: t.input,
      hover: shade(t.foreground, "12", t.raised),
      pressed: shade(t.foreground, "24", t.raised),
    },
    quiet: {
      text: quietText,
      hover: shade(t.foreground, "0f", t.background),
      pressed: shade(t.foreground, "1c", t.background),
    },
    disabled: { text: t.dim, border: t.border },
  };
}

let last = null; // {key, value}: views ask for every control, and building it costs ~1.5 ms in the app

/**
 * Every colour a view draws, for the theme's colour map (theme()) and settings(). Flat keys for the
 * graph's surfaces and diffs; `status[look]` is {border, fill, width, text, mark}; `results`, `syntax`,
 * `button` and `tab` are by name. `hover` and `pressed` are a row's translucent fills.
 */
export function palette(themeColors, settingsObj) {
  const dark = isDark(themeColors, settingsObj);
  const key = `${dark} ${Object.entries(themeColors).join()}`;
  if (last?.key !== key) last = { key, value: build(themeColors, dark) };
  return last.value;
}

function build(themeColors, dark) {
  const mode = dark ? "dark" : "light";
  const base = dark ? DARK : LIGHT;
  const status = Object.fromEntries(Object.entries(LOOKS[mode]).map(([key, [border, fill, text, width]]) =>
    [key, { border, fill, width, text, mark: border }]));
  const fail = status.red.text;
  return {
    ...base,
    dark,
    boxFg: themeColors.foreground,
    status,
    results: { pass: status.teal.text, fail, timeout: fail, exit: fail, running: status.cyan.text },
    syntax: { ...SYNTAX[mode], plain: themeColors.foreground },
    button: buttons(themeColors, base.boxMuted),
    tab: {
      active: { text: themeColors.foreground, fill: blendOver(themeColors.selected, themeColors.surface) },
      inactive: { text: base.boxMuted, fill: themeColors.surface },
    },
    hover: themeColors.hover,
    pressed: themeColors.selected,
    focusRing: themeColors.accent,
  };
}

/** Milliseconds: `pane` and `fade` are slides and fades, `status` a box's change of colour, `ticker` a
 *  new line, `count` a number counting up, `spin` one spinner frame. */
export const MOTION = { pane: 160, fade: 160, status: 300, ticker: 300, count: 600, spin: 90 };

export function duration(ms, reduceMotion) {
  return reduceMotion ? 0 : ms;
}

export function durations(reduceMotion) {
  return Object.fromEntries(Object.entries(MOTION).map(([key, ms]) => [key, duration(ms, reduceMotion)]));
}

/** `defaults read com.apple.universalaccess reduceMotion` prints 1 when it is on. */
export function parseReduceMotion(stdout) {
  return String(stdout ?? "").trim() === "1";
}
