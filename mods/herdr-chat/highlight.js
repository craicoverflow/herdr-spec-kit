// Syntax colouring and changed words for the diff view, one line at a time.
// Pure: no herdr or gpui-kit, so node --test covers it. A span's kind names a colour in style.js.

const MAX_LINE = 1000; // longer lines stay plain, so a minified file can't stall a frame
const MAX_CELLS = 40000; // wordDiff's table: about 30 ms in the app's engine

const EXTENSIONS = new Map(Object.entries({
  js: "js mjs cjs jsx ts tsx mts cts", py: "py pyi pyw", go: "go", sh: "sh bash zsh ksh",
  json: "json jsonc", yaml: "yaml yml", toml: "toml", css: "css scss", html: "html htm xhtml",
  md: "md markdown",
}).flatMap(([lang, list]) => list.split(" ").map((ext) => [ext, lang])));
const SHELL_FILES = new Set([".bashrc", ".zshrc", ".profile"]);

/** The language of a file by its name, or null. */
export function languageForPath(path) {
  const name = String(path ?? "").split("/").pop().toLowerCase();
  if (SHELL_FILES.has(name)) return "sh";
  const dot = name.lastIndexOf(".");
  return dot < 0 ? null : EXTENSIONS.get(name.slice(dot + 1)) ?? null;
}

// A rule is [sticky pattern, kind, next state]; the first that matches where the line is at wins.
// What no rule matches is plain.
const DOUBLE = /"(?:\\.|[^"\\])*"/y;
const SINGLE = /'(?:\\.|[^'\\])*'/y;
const TEMPLATE = /`(?:\\.|[^`\\])*(?:`|$)/y;
const SLASH_COMMENTS = [[/\/\/.*/y, "comment"], [/\/\*.*?(?:\*\/|$)/y, "comment"]];
const HASH_COMMENT = [/(?<=^|\s)#.*/y, "comment"];
const NUMBER = /(?:0[xXbBoO][\da-fA-F_]+|(?:\d[\d_]*(?:\.[\d_]*)?|\.\d+)(?:[eE][+-]?\d+)?)n?/y;

/** Whole identifiers, so a keyword inside a longer name is left alone. */
const words = (list, kind = "keyword", pattern = /[\p{L}_$][\p{L}\p{N}_$]*/uy) => {
  const set = new Set(list.split(" "));
  return [pattern, (word) => (set.has(word) ? kind : "plain")];
};

const LANGUAGES = {
  js: {
    start: [
      ...SLASH_COMMENTS, [DOUBLE, "string"], [SINGLE, "string"], [TEMPLATE, "string"],
      words("const let var function return if else for while do switch case break continue try catch finally "
        + "throw new class extends import export from default async await of in typeof instanceof true false "
        + "null undefined type interface enum as implements readonly this super yield delete void"),
      [NUMBER, "number"],
    ],
  },
  py: {
    start: [
      [/#.*/y, "comment"],
      [/(?:[rfbu]{0,2})(?:"""(?:\\.|[^\\])*?(?:"""|$)|'''(?:\\.|[^\\])*?(?:'''|$)|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')/iy, "string"],
      words("def class return if elif else for while break continue try except finally raise with as import "
        + "from pass yield lambda and or not in is None True False async await global nonlocal assert del"),
      [NUMBER, "number"],
    ],
  },
  go: {
    start: [
      ...SLASH_COMMENTS, [DOUBLE, "string"], [SINGLE, "string"], [TEMPLATE, "string"],
      words("package import func return if else for range switch case default break continue fallthrough go "
        + "defer chan select type struct interface map const var true false nil iota"),
      [NUMBER, "number"],
    ],
  },
  sh: {
    start: [
      [/\\./y, "plain"],
      [/\$(?:\{[^}]*\}|[A-Za-z_]\w*|[\d@?#*!$-])/y, "variable"],
      HASH_COMMENT, [DOUBLE, "string"], [/'[^']*'/y, "string"],
      words("if then elif else fi for while until do done case esac in function return exit export local "
        + "readonly unset set source echo true false", "keyword", /[\w-]+/y),
    ],
  },
  json: {
    start: [
      ...SLASH_COMMENTS,
      [/"(?:\\.|[^"\\])*"(?=\s*:)/y, "key"], [DOUBLE, "string"],
      words("true false null", "literal", /[A-Za-z_]\w*/y),
      [/-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?/y, "number"],
    ],
  },
  yaml: {
    start: [
      HASH_COMMENT,
      [/(?<=^\s*(?:-\s+)*)(?:"(?:\\.|[^"\\])*"|'[^']*'|(?!-\s)[^\s#'"[\]{}][^#]*?)(?=\s*:(?:\s|$))/y, "key"],
      // A quote or a number counts only where a value can start.
      [/(?<=^|[\s[{,])(?:"(?:\\.|[^"\\])*"|'[^']*')/y, "string"],
      [/(?<=^|[\s[{,])[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?=$|[\s,\]}])/y, "number"],
      [/[^\s"'[\]{},#]+/y, "plain"],
    ],
  },
  toml: {
    start: [
      [/#.*/y, "comment"],
      [/(?<=^\s*)\[\[?[\w."' -]+\]\]?(?=\s*(?:#|$))/y, "key"],
      [/(?:[\w-]+|"[^"]*"|'[^']*')(?:\s*\.\s*(?:[\w-]+|"[^"]*"|'[^']*'))*(?=\s*=)/y, "key"],
      [/"""(?:\\.|[^\\])*?(?:"""|$)|'''.*?(?:'''|$)/y, "string"], [DOUBLE, "string"], [/'[^']*'/y, "string"],
      [/[+-]?(?:0x[\da-fA-F_]+|0o[0-7_]+|0b[01_]+|\d[\d_]*(?:\.\d[\d_]*)?(?:[eE][+-]?\d+)?|inf\b|nan\b)/y, "number"],
      [/[A-Za-z_][\w-]*/y, "plain"],
    ],
  },
  css: {
    start: [
      [/\/\*.*?(?:\*\/|$)/y, "comment"], [DOUBLE, "string"], [SINGLE, "string"],
      // Not a selector like a:hover, which opens a block before any ";".
      [/(?<=(?:^|[{;])\s*)-{0,2}[A-Za-z_][\w-]*(?=\s*:(?!:)(?![^;{}]*\{))/y, "property"],
      [/#[\w-]+|-{0,2}[A-Za-z_][\w-]*/y, "plain"],
      [/[+-]?(?:\d*\.)?\d+(?:%|[A-Za-z]+)?/y, "number"],
    ],
  },
  html: {
    start: [
      [/<!--.*?(?:-->|$)/y, "comment"],
      [/(?<=<\/?)[A-Za-z][\w:.-]*/y, "tag", "tag"],
    ],
    tag: [
      [/\/?>/y, "plain", "start"],
      [/(?<==\s*)(?:"[^"]*"|'[^']*')/y, "attrValue"],
      [/(?<==\s*)[^\s>"']+/y, "plain"],
      [/[^\s=<>"'/]+/y, "attr"],
    ],
  },
  md: {
    start: [
      [/(?<=^ {0,3})#{1,6}(?:\s.*|$)/y, "heading"],
      // The lookahead takes the whole run of backticks, closed by a run of the same length.
      [/(?=(`+))\1.*?(?<!`)\1(?!`)/y, "code"],
      [/`+/y, "plain"],
      [/!?\[[^[\]]*\]\([^()\s]*(?:\s+"[^"]*")?\)/y, "link"],
    ],
  },
};

/** One line as [{kind, text}] spans, which always join back to `text`. */
export function tokenizeLine(text, lang) {
  if (!lang || !LANGUAGES[lang] || !text || text.length > MAX_LINE) return [{ kind: "plain", text }];
  const spans = [];
  const push = (kind, piece) => {
    const last = spans[spans.length - 1];
    if (last?.kind === kind) last.text += piece;
    else spans.push({ kind, text: piece });
  };
  let state = "start";
  for (let at = 0; at < text.length;) {
    let found = null;
    for (const [pattern, kind, next] of LANGUAGES[lang][state]) {
      pattern.lastIndex = at;
      const m = pattern.exec(text);
      if (!m?.[0]) continue;
      found = m[0];
      push(typeof kind === "function" ? kind(found) : kind, found);
      state = next ?? state;
      break;
    }
    if (!found) {
      found = String.fromCodePoint(text.codePointAt(at));
      push("plain", found);
    }
    at += found.length;
  }
  return spans;
}

/** Words, runs of space, and single other characters. */
const pieces = (text) => text.match(/[\p{L}\p{N}_]+|\s+|./gsu) ?? [];

/** Appends to the last segment when it changed (or not) the same way. */
function add(segments, text, changed) {
  const last = segments[segments.length - 1];
  if (last?.changed === changed) last.text += text;
  else segments.push({ text, changed });
}

/** How many pieces from the start (step 1) or the end (step -1) are the same, up to `limit`. */
function same(a, b, step, limit) {
  let n = 0;
  while (n < limit && a.at(step > 0 ? n : -1 - n) === b.at(step > 0 ? n : -1 - n)) n++;
  return n;
}

/**
 * The changed words between a removed line and the added line paired with it:
 * {del: [{text, changed}], add: [{text, changed}]}, or null when under 30% of the longer
 * line is common to both, or either line is very long, or too much differs to compare.
 */
export function wordDiff(delText, addText) {
  if (delText.length > MAX_LINE || addText.length > MAX_LINE) return null;
  const longest = Math.max(delText.length, addText.length);
  if (!longest) return null;
  const from = pieces(delText), to = pieces(addText);
  // The same start and end need no table, so a small edit in a long line stays cheap.
  const head = same(from, to, 1, Math.min(from.length, to.length));
  const tail = same(from, to, -1, Math.min(from.length, to.length) - head);
  const a = from.slice(head, from.length - tail), b = to.slice(head, to.length - tail);
  if (a.length * b.length > MAX_CELLS) return null;
  const start = from.slice(0, head).join(""), end = from.slice(from.length - tail).join("");
  // Longest common subsequence by characters: best[i][j] is for a from i and b from j.
  const width = b.length + 1;
  const best = new Uint16Array((a.length + 1) * width);
  for (let i = a.length - 1; i >= 0; i--) {
    for (let j = b.length - 1; j >= 0; j--) {
      const at = i * width + j;
      best[at] = a[i] === b[j]
        ? best[at + width + 1] + a[i].length
        : Math.max(best[at + width], best[at + 1]);
    }
  }
  if ((start.length + best[0] + end.length) / longest < 0.3) return null;
  const out = { del: [], add: [] };
  const both = (text) => {
    if (!text) return;
    add(out.del, text, false);
    add(out.add, text, false);
  };
  both(start);
  let i = 0, j = 0;
  while (i < a.length || j < b.length) {
    if (a[i] === b[j]) {
      both(a[i++]);
      j++;
    } else if (j >= b.length || (i < a.length && best[(i + 1) * width + j] >= best[i * width + j + 1])) {
      add(out.del, a[i++], true);
    } else {
      add(out.add, b[j++], true);
    }
  }
  both(end);
  return out;
}

/**
 * Pairs parsePatch rows for wordDiff: in each run of del rows followed directly by add rows,
 * the first with the first and so on. A Map from a row's index to its partner's, both ways.
 */
export function pairDiffRows(rows) {
  const pairs = new Map();
  for (let i = 0; i < rows.length;) {
    if (rows[i].kind !== "del") {
      i++;
      continue;
    }
    const dels = i;
    while (rows[i]?.kind === "del") i++;
    const adds = i;
    while (rows[i]?.kind === "add") i++;
    for (let n = 0; n < Math.min(adds - dels, i - adds); n++) {
      pairs.set(dels + n, adds + n);
      pairs.set(adds + n, dels + n);
    }
  }
  return pairs;
}
