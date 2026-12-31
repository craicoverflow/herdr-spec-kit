// What the transcript shows for a conversation: its rows, their words and the small facts around it. Pure.

import { isPlanFile } from "./asks.js";
import { counts } from "./diff.js";

const FOLD_FROM = 3; // this many quiet steps in a row become one line

/** A change to the person's files, which always shows. */
export const isEdit = (item) => ["Edit", "MultiEdit", "Write", "NotebookEdit"].includes(item.name) && !isPlanFile(item.input?.file_path);

/** A finished step nobody needs to read unless they want to. */
const isQuiet = (item) => (item.kind === "think" ? item.done : item.kind === "tool" && item.state === "ok" && !isEdit(item));

const isEmpty = (item) => (item.kind === "think" && item.done && !item.text.trim()) || (item.kind === "text" && item.done && !item.text.trim());

/** "Read 4 files, searched 2 times, ran 1 command". */
export function foldTitle(items) {
  const n = { read: 0, search: 0, run: 0, web: 0, help: 0, other: 0 };
  for (const { kind, name } of items) {
    if (kind !== "tool") continue;
    if (name === "Read") n.read++;
    else if (name === "Glob" || name === "Grep") n.search++;
    else if (name === "Bash") n.run++;
    else if (name === "WebFetch" || name === "WebSearch") n.web++;
    else if (name === "Agent" || name === "Task") n.help++;
    else n.other++;
  }
  const many = (count, one, more) => `${count} ${count === 1 ? one : more}`;
  const parts = [
    n.read && `read ${many(n.read, "file", "files")}`,
    n.search && `searched ${many(n.search, "time", "times")}`,
    n.run && `ran ${many(n.run, "command", "commands")}`,
    n.web && `looked up ${many(n.web, "page", "pages")}`,
    n.help && `used ${many(n.help, "helper", "helpers")}`,
    n.other && `took ${many(n.other, "other step", "other steps")}`,
  ].filter(Boolean);
  const text = parts.join(", ") || "Thought about it";
  return text[0].toUpperCase() + text.slice(1);
}

/**
 * The rows for `items`, oldest first: {id, type, item} for one item, {id, type: "fold", items, open} for a run
 * of quiet steps. A run folds only once something follows it or the turn is over, so work in progress stays in
 * view. open: ids of the rows the person opened.
 */
export function rowsOf(items, { open = new Set(), busy = false } = {}) {
  const rows = [];
  let run = [];
  const close = (last) => {
    if (!run.length) return;
    const steps = run;
    run = [];
    if (steps.filter((s) => s.kind === "tool").length < FOLD_FROM || (last && busy)) {
      rows.push(...steps.map((item) => ({ id: item.id, type: item.kind, item })));
      return;
    }
    const id = `fold:${steps[0].id}`;
    rows.push({ id, type: "fold", items: steps, open: open.has(id) });
    if (open.has(id)) rows.push(...steps.map((item) => ({ id: item.id, type: item.kind, item, inside: true })));
  };
  for (const item of items) {
    if (isEmpty(item)) continue;
    if (isQuiet(item)) {
      run.push(item);
      continue;
    }
    close(false);
    rows.push({ id: item.id, type: item.kind, item });
  }
  close(true);
  return rows;
}

/** Markdown whose line breaks show, as they do in a terminal: Markdown alone joins lines. Code keeps its own. */
export function keepBreaks(text) {
  let fence = null;
  return text.split("\n").map((line) => {
    const mark = /^\s*(`{3,}|~{3,})/.exec(line)?.[1];
    if (mark && (!fence || (mark[0] === fence[0] && mark.length >= fence.length))) {
      fence = fence ? null : mark;
      return line;
    }
    return fence || !line.trim() ? line : `${line}  `;
  }).join("\n");
}

/** The small print beside a tool's title. */
export function toolMeta(item) {
  if (item.diff) {
    const { added, removed } = counts(item.diff);
    return `+${added} −${removed}`;
  }
  if (item.steps && item.state === "running") return `${item.steps} ${item.steps === 1 ? "step" : "steps"} · ${item.last}`;
  if (item.steps) return `${item.steps} ${item.steps === 1 ? "step" : "steps"}`;
  return { waiting: "Needs you", stopped: "Stopped", declined: "Declined", error: "Failed" }[item.state] ?? "";
}

/** What became of a message, when that is worth saying. agent: its name. */
export const sendState = (item, agent = "Claude") => ({
  held: "Sends when this turn ends", sending: "Sending…", queued: `${agent} reads this at its next step`, failed: item.error || "Not sent",
}[item.state] ?? "");

export function titleOf(conversation) {
  const first = conversation.items.find((i) => i.kind === "user" && i.text)?.text;
  const text = conversation.meta.title || first?.split("\n").find((l) => l.trim());
  return text ? (text.length > 80 ? `${text.slice(0, 79)}…` : text) : "New chat";
}

/** How the last turn went, in a line: the start of the agent's answer, or "Error: " and why. "" when it said nothing. */
export function lastWords({ items }) {
  for (let i = items.length - 1; i >= 0; i--) {
    const { kind, text, tone } = items[i];
    if (kind === "user") break;
    if (kind === "note" && tone === "error") return `Error: ${text.split("\n")[0]}`;
    const line = kind === "text" && text.split("\n").find((l) => /[\p{L}\p{N}]/u.test(l) && !/^\s*(```|~~~)/.test(l));
    if (line) return line.replace(/^(\s|#+ |> |[-*] )+/, "").replace(/\[([^\]]+)\]\([^)\s]*\)/g, "$1").replace(/\*\*|`/g, "").trim();
  }
  return "";
}

/** "36k of 1M (4%)" */
export function contextText({ context, window }) {
  if (!context) return "";
  const short = (n) => (n >= 1e6 ? `${+(n / 1e6).toFixed(1)}M` : n >= 1000 ? `${Math.round(n / 1000)}k` : String(n));
  return window ? `${short(context)} of ${short(window)} (${Math.round((100 * context) / window)}%)` : short(context);
}

/** "claude-opus-5-6-20261101" as "Opus 5.6". */
export function modelName(id) {
  if (!id) return "Default model";
  const m = /^claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?:-\d{8})?(\[1m\])?$/.exec(id);
  return m ? `${m[1][0].toUpperCase()}${m[1].slice(1)} ${m[2]}${m[3] ? `.${m[3]}` : ""}${m[4] ? " (1M)" : ""}` : id;
}

export const MODES = [
  { value: "default", name: "Ask first", about: "Asks before edits and commands" },
  { value: "acceptEdits", name: "Accept edits", about: "Edits files without asking" },
  { value: "auto", name: "Auto", about: "A safety check decides what needs you" },
  { value: "plan", name: "Plan", about: "Reads and plans, changes nothing" },
];
export const modeName = (mode, modes = MODES) => modes.find((m) => m.value === mode)?.name
  ?? { manual: "Ask first", bypassPermissions: "Never ask", dontAsk: "Deny unless allowed" }[mode] ?? "Default";

/**
 * What the word being typed could complete to: {kind: "command" | "file", query, start}, or null. A command
 * only starts a message; @ names a file anywhere. at: the cursor.
 */
export function completing(text, at) {
  const before = text.slice(0, at);
  const command = /^\/([\w:-]*)$/.exec(before);
  if (command) return { kind: "command", query: command[1], start: 0 };
  const file = /(?:^|\s)@([^\s@]*)$/.exec(before);
  return file ? { kind: "file", query: file[1], start: at - file[1].length - 1 } : null;
}

/** The best matches first: at the start of the name, at the start of a word in it, then anywhere. */
export function rank(options, query, name = (o) => o, limit = 8) {
  const q = query.toLowerCase();
  const word = new RegExp(`[/:_.-]${q.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`);
  const score = (o) => {
    const s = name(o).toLowerCase();
    const tail = s.slice(s.lastIndexOf("/", s.length - 2) + 1);
    if (!q) return 3;
    if (tail.startsWith(q) || s.startsWith(q)) return 0;
    if (!s.includes(q)) return null;
    return word.test(s) ? 1 : 2;
  };
  return options.map((o, i) => ({ o, i, s: score(o) })).filter((x) => x.s !== null)
    .sort((a, b) => a.s - b.s || name(a.o).length - name(b.o).length || a.i - b.i).slice(0, limit).map((x) => x.o);
}
