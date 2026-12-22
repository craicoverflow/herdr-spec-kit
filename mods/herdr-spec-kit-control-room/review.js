// The review of a task's changes: patch rows, comment placement and what the room says about them.
// Pure: no herdr or gpui-kit, so node --test covers it.

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

/** One file's unified git patch as rows: hunk headers, then context, add and del lines with their numbers. */
export function parsePatch(text) {
  const rows = [];
  let oldLine = 0, newLine = 0, oldLeft = 0, newLeft = 0;
  for (const line of (text ?? "").split("\n")) {
    // The hunk's own counts say where it ends: a removed "-- x" reads "--- x", like a header.
    if (oldLeft <= 0 && newLeft <= 0) {
      const m = HUNK.exec(line);
      if (!m) continue;
      [oldLine, newLine] = [Number(m[1]), Number(m[3])];
      [oldLeft, newLeft] = [Number(m[2] ?? 1), Number(m[4] ?? 1)];
      rows.push({ kind: "hunk", text: line, oldStart: oldLine, newStart: newLine });
      continue;
    }
    if (line.startsWith("\\")) continue; // \ No newline at end of file
    const body = line.slice(1).replace(/\r$/, "");
    if (line.startsWith("+")) {
      rows.push({ kind: "add", oldLine: null, newLine: newLine++, text: body });
      newLeft--;
    } else if (line.startsWith("-")) {
      rows.push({ kind: "del", oldLine: oldLine++, newLine: null, text: body });
      oldLeft--;
    } else {
      rows.push({ kind: "context", oldLine: oldLine++, newLine: newLine++, text: body });
      oldLeft--;
      newLeft--;
    }
  }
  return rows;
}

/** parsePatch's rows as {oldLines, newLines}, each a Map of line number to text. */
export function lineMaps(rows) {
  const oldLines = new Map(), newLines = new Map();
  for (const r of rows) {
    if (r.kind === "hunk") continue;
    if (r.oldLine !== null) oldLines.set(r.oldLine, r.text);
    if (r.newLine !== null) newLines.set(r.newLine, r.text);
  }
  return { oldLines, newLines };
}
