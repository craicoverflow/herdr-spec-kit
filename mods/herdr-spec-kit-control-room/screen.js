// What the review screen (changes.js) lists, saves and sends. Pure: no herdr or gpui-kit, so node --test
// covers it.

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

/** `text` cut into lines of at most `cols` characters, at a space where there is one. */
export function wrap(text, cols) {
  return text.split("\n").flatMap((line) => {
    const out = [];
    let rest = line;
    while (rest.length > cols) {
      const space = rest.lastIndexOf(" ", cols);
      const cut = space > 0 ? space : cols;
      out.push(rest.slice(0, cut));
      rest = rest.slice(space > 0 ? cut + 1 : cut);
    }
    return [...out, rest];
  });
}

/** Whether `item` sits under patch row `row`. */
export const under = (item, row) =>
  row.kind !== "hunk" && item.line === (item.side === "old" ? row.oldLine : row.newLine);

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
    const out = [{ key: `c:${item.id}`, kind: "card", item, text, h: lineH * (text.length + 1) + 12 }];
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
