// The review of a task's changes: patch rows, comment placement and what the room says about them.
// Pure: no herdr or gpui-kit, so node --test covers it.

const ASK_WAIT_MS = 120000;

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

// Comments are {id, path, side: "new"|"old", line, quote, text, head, from}; `from` is null or
// {review, finding, severity, label}.

/** The key one task's comments are kept under. */
export const commentKey = (machine, tasksFile, taskId) => JSON.stringify([machine ?? "", tasksFile, taskId]);

/** The line with `quote` nearest to `line`, the smaller on a tie, or null. */
function nearest(lines, line, quote) {
  let best = null;
  for (const [n, text] of lines) {
    if (text !== quote?.replace(/\r$/, "")) continue;
    const d = Math.abs(n - line);
    if (best === null || d < Math.abs(best - line) || (d === Math.abs(best - line) && n < best)) best = n;
  }
  return best;
}

/** {placed, unanchored}: copies of `comments` with `older` set and, when its text moved, a new `line`.
 *  `files` is {path: lineMaps()}; the unanchored ones go above the file list. */
export function placeComments(comments, files, currentHead) {
  const placed = [], unanchored = [];
  for (const c of comments) {
    if (c.path == null || c.line == null) {
      unanchored.push({ ...c, older: false });
      continue;
    }
    const lines = files[c.path]?.[c.side === "old" ? "oldLines" : "newLines"] ?? new Map();
    const same = c.head === currentHead;
    let line = null;
    if (same && lines.has(c.line)) line = c.line;
    // A finding's numbers are exact at its own head: a missing one is outside the diff, not moved.
    else if (!(same && c.from)) line = nearest(lines, c.line, c.quote);
    if (line === null) unanchored.push({ ...c, older: !same });
    else placed.push({ ...c, line, older: false });
  }
  return { placed, unanchored };
}

/** A review's findings as placed comments, without the dropped ones ([{review, finding}]). */
export function placeFindings(review, files, currentHead, dropped = []) {
  const comments = (review.findings ?? []).flatMap((f, i) => {
    if (dropped.some((d) => d.review === review.n && d.finding === i)) return [];
    const path = f.path ?? null;
    return [{
      id: `r${review.n}f${i}`, path, side: f.side ?? "new",
      // A line git could not read (no quote) counts as no line.
      line: path === null || f.quote == null ? null : f.line ?? null,
      quote: f.quote ?? null, text: f.text, head: review.head,
      from: { review: review.n, finding: i, severity: f.severity, label: review.label },
    }];
  });
  return placeComments(comments, files, currentHead);
}

// General last, a path's comment with no line first, and removed lines before new ones.
function order(a, b) {
  if (a.path !== b.path) {
    if (a.path == null) return 1;
    if (b.path == null) return -1;
    return a.path < b.path ? -1 : 1;
  }
  if (a.path == null || (a.line == null && b.line == null)) return 0;
  if (a.line == null) return -1;
  if (b.line == null) return 1;
  return a.line - b.line || (a.side === "old" ? 0 : 1) - (b.side === "old" ? 0 : 1);
}

function place(c) {
  if (c.path == null) return "General";
  if (c.line == null) return c.path;
  const removed = c.side === "old";
  const note = c.older && c.head
    ? ` (${removed ? "removed line" : "line"} at ${c.head.slice(0, 7)}, since changed)`
    : removed ? " (removed line)" : "";
  return `${c.path}:${c.line}${note}`;
}

/** The change request for the worker: one numbered item per comment, the text as written. `comments`
 *  are as placed, oldest first. */
export function formatRequest(prUrl, headSha, comments) {
  const items = [...comments].sort(order).map((c, i) => [
    `${i + 1}. ${place(c)}`,
    ...(c.quote == null ? [] : [`   > ${c.quote}`]),
    ...c.text.split("\n").map((line) => `   ${line}`),
  ].join("\n"));
  const head = (headSha || "").slice(0, 7);
  return [`Review comments on ${prUrl} at ${head}. Address each one.`, "", ...items].join("\n");
}

export const hasArtifact = (task) => task.status === "done" || task.status === "accepted" || Boolean(task.pr);

/** Why a task's review screen is read only, or null when it takes comments. */
export function commentableReason(task, foreignBranch = false) {
  if (task.merged) return "Merged";
  if (!task.pr) return "No PR";
  if (task.status === "accepted") return "Task accepted";
  if (foreignBranch) return "The PR is on another branch";
  if (!["waiting", "blocked", "done"].includes(task.status)) return "The worker is on it";
  return null;
}

export const isCommentable = (task, foreignBranch = false) => commentableReason(task, foreignBranch) === null;

/** The Review dropdown, from the report's `review_models`: {groups, defaultOnly, error}. `groups` is the
 *  Default entry {id: null, label, cli: null}, then one {cli, items: [{id, label}]} per CLI. */
export function modelOptions(reviewModels, reviewModelsError) {
  const groups = [{ id: null, label: "Default", cli: null }];
  if (!reviewModelsError && Array.isArray(reviewModels)) {
    for (const { id, label, cli } of reviewModels) {
      let group = groups.find((g) => g.cli === cli);
      if (!group) groups.push(group = { cli, items: [] });
      group.items.push({ id, label });
    }
  }
  return { groups, defaultOnly: groups.length === 1, error: reviewModelsError || null };
}

/** What Review types into the coordinator's terminal. */
export const reviewSentence = (taskId, modelId) =>
  modelId ? `Review ${taskId} with ${modelId}.` : `Review ${taskId}.`;

const elapsed = (from, now) => {
  const s = Math.max(0, Math.floor((now - Date.parse(from)) / 1000));
  return `${Math.floor(s / 60)}m${s % 60}s`;
};

/** The Review button: {label, disabled, tooltip}. `askedAt` and `now` are in ms. */
export function reviewButtonState({
  task, liveCoordinator, filesLoaded, hasFiles, askedAt, now, notRunningText,
}) {
  const { review } = task;
  const off = (label, tooltip = null) => ({ label, disabled: true, tooltip });
  if (review?.state === "running") return off(`Reviewing · ${review.label} · ${elapsed(review.started, now)}`);
  const asked = askedAt != null;
  if (asked && now - askedAt < ASK_WAIT_MS) return off("Asked");
  const label = asked ? "The coordinator has not started it" : "Review";
  if (!liveCoordinator) return off(label, notRunningText);
  if (!filesLoaded) return off(label, "Reading the changes…");
  if (!hasFiles) return off(label, "No code changes to review.");
  if (review?.state === "done" && !review.closed) return off(label, "Send or dismiss the last review first.");
  return { label, disabled: false, tooltip: null };
}

const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** The needs-you card for a task's review, or null. `terminals` is Herdr's list. */
export function reviewCard(task, terminals = []) {
  const { id, review } = task;
  if (!review) return null;
  if (review.state === "running") {
    const waits = review.term && terminals.some(
      (t) => t.address === review.term && t.status === "blocked" && t.state !== "finished");
    return waits ? {
      kind: "review-dialog", task: id, term: review.term,
      text: `${id} · the reviewer waits at a permission dialog`, buttons: ["Show agent"],
    } : null;
  }
  if (review.closed) return null;
  const by = `${id} · review by ${review.label}`;
  if (review.state === "done") {
    // No counts means the findings did not read: don't claim there are none.
    const counts = review.blockers == null ? ""
      : `: ${count(review.blockers, "blocker")}, ${count(review.suggestions, "suggestion")}`;
    return { kind: "review-done", task: id, n: review.n, text: by + counts, buttons: ["Open", "Dismiss"] };
  }
  if (review.state === "failed") {
    return {
      kind: "review-failed", task: id, n: review.n, text: `${by} failed: ${review.why}`, buttons: ["Dismiss"],
    };
  }
  return null;
}

/** "7 files · +120 −30", from `hsk diff --files`. */
export function diffTotals(files) {
  const sum = (key) => files.reduce((total, f) => total + f[key], 0);
  return `${count(files.length, "file")} · +${sum("added")} −${sum("removed")}`;
}

// ---- unsent comments and dropped findings, as kept under one shared key: {[commentKey()]: entry}

export const commentState = (store, key) =>
  ({ comments: store?.[key]?.comments ?? [], dropped: store?.[key]?.dropped ?? [] });

/** A copy of `store` with task `key` set to `state`, or without it once that is empty. */
export function withCommentState(store, key, state) {
  const { [key]: _old, ...rest } = store ?? {};
  return state.comments.length || state.dropped.length ? { ...rest, [key]: state } : rest;
}

/** What Send would send: the comments, and each finding of an unclosed done review that is neither
 *  dropped nor already among the comments as an edited one. */
export function unsentCount(task, { comments, dropped }) {
  const { review } = task;
  if (review?.state !== "done" || review.closed) return comments.length;
  const is = (i) => (x) => x?.review === review.n && x.finding === i;
  const kept = (review.findings ?? [])
    .filter((_, i) => !dropped.some(is(i)) && !comments.some((c) => is(i)(c.from)));
  return comments.length + kept.length;
}

/** `state` without anything of review `n`, edited findings too. */
export const withoutReview = ({ comments, dropped }, n) => ({
  comments: comments.filter((c) => c.from?.review !== n),
  dropped: dropped.filter((d) => d.review !== n),
});

/** When Review was asked for, or null once the report shows a review since. `asked` is {at, n}: the
 *  time, and the task's review number at the click. */
export const askedSince = (asked, review) => (asked && asked.n === (review?.n ?? null) ? asked.at : null);
