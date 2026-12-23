// What the review screen (changes.js) lists, saves and sends. Pure: no herdr or gpui-kit, so node --test
// covers it.

import { languageForPath, pairDiffRows, tokenizeLine, wordDiff } from "./highlight.js";
import { formatRequest, placeComments, placeFindings } from "./review.js";

/** The task's done review still waiting on the person, or null. `closed`: closed here, though the report
 *  may not say so yet. One whose findings did not read is left alone. */
export const openReviewOf = (task, closed = false) => {
  const r = task?.review;
  return r?.state === "done" && !r.closed && !closed && Array.isArray(r.findings) ? r : null;
};

/** The files whose patch is needed to place every comment and finding. */
export function pathsNeeded(files, state, review) {
  const named = new Set([...state.comments, ...(review?.findings ?? [])].map((x) => x.path));
  return files.filter((f) => !f.binary && named.has(f.path)).map((f) => f.path);
}

const age = (a, b) => (a.at ?? 0) - (b.at ?? 0);

/** {placed, unanchored}: the stored comments and the kept findings, oldest first. An edited finding is
 *  one of the comments, so its original is left out. */
export function screenItems(state, review, files, head) {
  const mine = placeComments(state.comments, files, head);
  if (!review) return mine;
  const edited = state.comments.filter((c) => c.from).map((c) => c.from);
  const found = placeFindings(review, files, head, [...state.dropped, ...edited]);
  const at = Date.parse(review.ended) || 0;
  const join = (a, b) => [...a, ...b.map((f) => ({ ...f, at }))].sort(age);
  return { placed: join(mine.placed, found.placed), unanchored: join(mine.unanchored, found.unanchored) };
}

export const requestBody = (prUrl, head, { placed, unanchored }) =>
  formatRequest(prUrl, head, [...placed, ...unanchored].sort(age));

/** The store after a send: what went is gone, anything added or changed since stays, and every finding
 *  of the sent review counts as dealt with. */
export function afterSend(state, sent, review) {
  const went = (c) => sent.some((s) => s.id === c.id && s.text === c.text);
  const dropped = [...state.dropped];
  (review?.findings ?? []).forEach((_, finding) => {
    if (!dropped.some((d) => d.review === review.n && d.finding === finding)) {
      dropped.push({ review: review.n, finding });
    }
  });
  return { comments: state.comments.filter((c) => !went(c)), dropped };
}

/** The store with `text` saved to `target`: {item} edits a shown comment or finding, else it is a new
 *  comment {path, side, line, quote, head}. A stored comment keeps its place; only its text changes. */
export function saveComment(state, target, text, review, now, id) {
  const { item } = target;
  if (!item) {
    const { path, side, line, quote, head } = target;
    const added = { id, path, side, line, quote, text, head, from: null, at: now };
    return { ...state, comments: [...state.comments, added] };
  }
  if (state.comments.some((c) => c.id === item.id)) {
    return { ...state, comments: state.comments.map((c) => (c.id === item.id ? { ...c, text } : c)) };
  }
  const found = review?.findings[item.from?.finding];
  if (!found) return state;
  const path = found.path ?? null;
  const edited = {
    id: item.id, path, side: found.side ?? "new",
    line: path === null || found.quote == null ? null : found.line ?? null,
    quote: found.quote ?? null, text, head: review.head, from: item.from, at: Date.parse(review.ended) || 0,
  };
  return { ...state, comments: [...state.comments, edited] };
}

/** Deletes a comment, or drops a finding (edited or not). */
export function removeComment(state, item) {
  const { from } = item;
  return {
    comments: state.comments.filter((c) => c.id !== item.id),
    dropped: from ? [...state.dropped, { review: from.review, finding: from.finding }] : state.dropped,
  };
}

// Geist's glyph widths against an ordinary one, rounded up so a line breaks early and is never cut off.
const NARROW = new Set(" iljtfr.,:;!|'`()[]");
const WIDE = new Set("mwMW@%—");

function units(char) {
  if (char === "\t") return 4;
  if (NARROW.has(char)) return 0.65;
  if (WIDE.has(char)) return 1.65;
  if (char.codePointAt(0) >= 0x2e80) return 1.8; // CJK and emoji
  return char >= "A" && char <= "Z" ? 1.25 : 1;
}

/** How much of `text` fits in `max` units, as an index; at least one whole character. */
function fits(text, max) {
  let at = 0, used = 0;
  for (const char of text) {
    used += units(char);
    if (used > max && at) return at;
    at += char.length;
  }
  return at;
}

/** `text` cut into lines of at most `max` ordinary characters' width, at a space where there is one. */
export function wrap(text, max) {
  return text.split("\n").flatMap((line) => {
    const out = [];
    let rest = line;
    for (let n = fits(rest, max); n < rest.length; n = fits(rest, max)) {
      const space = rest.lastIndexOf(" ", n);
      out.push(rest.slice(0, space > 0 ? space : n));
      rest = rest.slice(space > 0 ? space + 1 : n);
    }
    return [...out, rest];
  });
}

// ---- a patch's rows, as drawn

/** A file's rows with what drawing them needs: its language, the paired lines and the widest line (a tab
 *  counted as 4). Spans are worked out a row at a time, by rowSpans(). */
export function preparePatch(rows, path) {
  return {
    rows, lang: languageForPath(path), pairs: pairDiffRows(rows),
    longest: rows.reduce((n, r) => Math.max(n, r.text.replaceAll("\t", "    ").length), 0),
    spans: new Array(rows.length), words: new Map(),
  };
}

// Each span is an element to draw, and a space has no colour: it goes into its neighbour.
function join(out, span) {
  const last = out[out.length - 1];
  if (last?.changed === span.changed && (!span.text.trim() || !last.text.trim())) {
    if (!last.text.trim()) last.kind = span.kind;
    last.text += span.text;
  } else out.push(span);
}

/** `spans` cut again where `words` (one side of a wordDiff, or null) start and end. */
export function mergeSpans(spans, words) {
  const out = [];
  if (!words) {
    for (const s of spans) join(out, { ...s, changed: false });
    return out;
  }
  let w = 0, used = 0;
  for (const { kind, text } of spans) {
    for (let at = 0; at < text.length;) {
      const n = Math.min(text.length - at, words[w].text.length - used);
      join(out, { kind, text: text.slice(at, at + n), changed: words[w].changed });
      at += n;
      used += n;
      if (used === words[w].text.length) {
        w++;
        used = 0;
      }
    }
  }
  return out;
}

function changedWords(patch, i) {
  const j = patch.pairs.get(i);
  if (j === undefined) return null;
  const del = patch.rows[i].kind === "del" ? i : j;
  if (!patch.words.has(del)) {
    patch.words.set(del, wordDiff(patch.rows[del].text, patch.rows[del === i ? j : i].text));
  }
  return patch.words.get(del)?.[del === i ? "del" : "add"] ?? null;
}

/** Row `i` as [{kind, text, changed}], worked out the first time and kept on the patch. */
export function rowSpans(patch, i) {
  patch.spans[i] ??= mergeSpans(tokenizeLine(patch.rows[i].text, patch.lang), changedWords(patch, i));
  return patch.spans[i];
}

/** Whether `item` sits under patch row `row`. */
export const under = (item, row) =>
  row.kind !== "hunk" && item.line === (item.side === "old" ? row.oldLine : row.newLine);

export const CARD_PAD = 12; // a card's height beyond its lines: the padding and border

/** The diff list of one file, every row with its own key and height: the virtual list takes one click
 *  handler for all rows, so each button is a row of its own. `editor` is the open text box when it is on
 *  this file: {item} or {side, line}. */
export function listRows({ rows, items, editor, selected, canAct, cols, lineH }) {
  const action = (key, label) => ({ key, kind: "action", label, h: lineH + 10 });
  const box = () => [{ key: "ed", kind: "editor", h: lineH * 4 + 12 }, action("save", "Save"),
    action("cancel", "Cancel")];
  const card = (item) => {
    if (editor?.item?.id === item.id) return box();
    const text = wrap(item.text, cols);
    const out = [{ key: `c:${item.id}`, kind: "card", item, text, h: lineH * (text.length + 1) + CARD_PAD }];
    if (canAct && selected === item.id) {
      out.push(action(`edit:${item.id}`, "Edit"), action(`remove:${item.id}`, item.from ? "Drop" : "Delete"));
    }
    return out;
  };
  let boxed = false;
  const out = rows.flatMap((row, i) => {
    const line = { key: `l:${i}`, kind: row.kind === "hunk" ? "hunk" : "line", row, h: lineH };
    const here = items.filter((item) => under(item, row));
    const fresh = editor && !editor.item && under(editor, row);
    if (fresh || here.some((item) => item.id === editor?.item?.id)) boxed = true;
    return [line, ...here.flatMap(card), ...(fresh ? box() : [])];
  });
  // A draft whose line a reload took away stays in reach, at the top.
  return editor && !boxed ? [...box(), ...out] : out;
}
