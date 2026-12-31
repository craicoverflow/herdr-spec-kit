// Line diffs for edits. Rows are {kind: "ctx" | "add" | "del" | "gap", text, old, new} with 1-based line
// numbers. Pure.

const MAX_CELLS = 4_000_000; // past this the middle is shown as all removed, then all added

/** Every line of `before` and `after`, matched up. */
export function diffLines(before, after) {
  const a = lines(before), b = lines(after);
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const rows = [];
  let i = 0, j = 0;
  const ctx = () => rows.push({ kind: "ctx", text: a[i], old: ++i, new: ++j });
  const del = () => rows.push({ kind: "del", text: a[i], old: ++i });
  const add = () => rows.push({ kind: "add", text: b[j], new: ++j });
  while (i < head) ctx();
  const endA = a.length - tail, endB = b.length - tail;
  const h = endA - head, w = endB - head;
  if (h * w <= MAX_CELLS && h && w) {
    const best = new Uint32Array((h + 1) * (w + 1));
    const at = (y, x) => y * (w + 1) + x;
    for (let y = h - 1; y >= 0; y--) {
      for (let x = w - 1; x >= 0; x--) {
        best[at(y, x)] = a[head + y] === b[head + x]
          ? best[at(y + 1, x + 1)] + 1 : Math.max(best[at(y + 1, x)], best[at(y, x + 1)]);
      }
    }
    while (i < endA && j < endB) {
      if (a[i] === b[j]) ctx();
      else if (best[at(i - head + 1, j - head)] >= best[at(i - head, j - head + 1)]) del();
      else add();
    }
  }
  while (i < endA) del();
  while (j < endB) add();
  while (i < a.length) ctx();
  return rows;
}

function lines(text) {
  if (!text) return [];
  const all = text.split("\n");
  if (all[all.length - 1] === "") all.pop();
  return all;
}

/** Only the changed lines and `around` lines of context; a "gap" row stands for what was left out between. */
export function hunks(rows, around = 3) {
  const keep = new Uint8Array(rows.length);
  rows.forEach((row, i) => {
    if (row.kind !== "ctx") keep.fill(1, Math.max(0, i - around), i + around + 1);
  });
  const out = [];
  rows.forEach((row, i) => {
    if (!keep[i]) return;
    if (i && !keep[i - 1] && out.length) out.push({ kind: "gap", text: "" });
    out.push(row);
  });
  return out;
}

/** Rows of the `structuredPatch` Claude Code reports once an edit is made. */
export function fromPatch(patch) {
  const rows = [];
  for (const hunk of patch ?? []) {
    if (rows.length) rows.push({ kind: "gap", text: "" });
    let o = hunk.oldStart, n = hunk.newStart;
    for (const line of hunk.lines) {
      const text = line.slice(1);
      if (line[0] === "+") rows.push({ kind: "add", text, new: n++ });
      else if (line[0] === "-") rows.push({ kind: "del", text, old: o++ });
      else if (line[0] === " ") rows.push({ kind: "ctx", text, old: o++, new: n++ });
    }
  }
  return rows;
}

export function counts(rows) {
  let added = 0, removed = 0;
  for (const { kind } of rows ?? []) {
    if (kind === "add") added++;
    else if (kind === "del") removed++;
  }
  return { added, removed };
}
