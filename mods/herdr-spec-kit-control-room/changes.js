// The review screen: a dialog over the control room with the changed files on the left and one file's diff on
// the right, the person's comments and the reviewer's findings under their lines, and Send. It is another copy
// of the mod, so it reads the report and the diff itself; comments live in Herdr's shared state. What it shows
// only changes on Reload. `view` is its ControlRoom; `view.screen` its state.
//
// With a fixture (screenshots, frame times) it draws a JSON file instead: no `hsk`, comments stay in memory,
// and Send, Dismiss, Review and PR do nothing.

import { div } from "gpui-kit";
import {
  v_flex, Scrollbar, TextareaState, Textarea, v_virtual_list, VirtualListScrollHandle,
} from "gpui-base";
import { fps_monitor } from "gpui-fps";
import {
  hc, readTextFile, window as appWindow, theme, settings, fonts, terminals, closeOverlay,
} from "herdr";
import {
  MOD, localReport, command, wantsYes, deliver, can, GO_ON, UNFOLLOWED,
} from "./model.js";
import { commentableReason, diffTotals, parsePatch, reviewCard } from "./review.js";
import {
  openReviewOf, pathsNeeded, screenItems, requestBody, afterSend, saveComment, removeComment, listRows,
  preparePatch, rowSpans, CARD_PAD,
} from "./screen.js";
import { act, ask } from "./kit.js";
import { ICONS, button, colors, iconButton } from "./controls.js";
import { openPr } from "./modal.js";
import { docBody, openDoc } from "./reader.js";
import { reviewControl } from "./inspector.js";
import { RADIUS_SM, RADIUS_MD, UI_FONT, codeFont } from "./style.js";

const EVERY = 5000;
const SIDE = 260; // the file list's width
const SWEEP = 2; // rows each {fps: true} step scrolls

/** The openOverlay() spec of the screen for one task, on `path` where given. */
export const changesModal = (tasksFile, taskId, machine, path = null) => ({
  mod: MOD, kind: "dialog", width: 0.94, height: 0.9,
  props: { changes: { tasksFile, taskId, machine, initialPath: path } },
});

/** Sets up `view` for the screen; the caller starts the reading. */
export function initScreen(view, { tasksFile, taskId, machine, initialPath }, fixture = null) {
  view.machine = machine ?? null;
  view.selected = taskId;
  view.openTab = "artifact"; // what the Review button's ticking and keys expect
  // Asked for once: listing this machine's fonts is not free, and rows draw often.
  view.codeFont = codeFont(settings(), fonts());
  view.screen = {
    tasksFile, taskId, initialPath,
    fixture, // the JSON file drawn instead of a run
    scroll: null, lines: 0, lineH: 0, // {fps: true}'s handle, and the diff list it scrolls
    files: null, latest: null, // the diff on screen, and the last one read
    path: null, patches: {}, // {path: {pending, rows, truncated, why, error}}
    editor: null, // {path, input, item} or {path, input, side, line, quote, head}
    picked: null, // the card showing its buttons
    sending: false, error: null, retry: null, note: null, hint: null, problem: null,
    width: 0, pane: view.emptyPane(),
  };
}

const state = (view) => (view.screen.fixture ? view.fixtureComments
  : view.commentState(view.taskKey(view.screen.taskId)));
function setState(view, next) {
  if (view.screen.fixture) view.fixtureComments = next;
  else view.setCommentState(view.taskKey(view.screen.taskId), next);
}
const taskOf = (view) => view.report?.tasks.find((t) => t.id === view.screen.taskId) ?? null;

function reviewOf(view, task) {
  return openReviewOf(task, view.closing[`${view.taskKey(task.id)}|${task.review?.n}`]?.done);
}

// ---- reading

/** The report and the list of files, again. The first list shows at once; a later one waits for Reload. */
export async function readScreen(view) {
  const s = view.screen;
  const { machine } = view;
  const report = await ask(machine, "report", s.tasksFile);
  if (!report) throw new Error("herdr-spec-kit is not installed on that machine.");
  if (report.v !== 1) throw new Error("Update herdr-spec-kit");
  const was = view.report && taskOf(view)?.review?.n;
  view.report = localReport(report, machine);
  if (taskOf(view)?.review?.n !== was) view.resetMenu();
  const latest = await ask(machine, "diff", s.tasksFile, s.taskId, "--files");
  s.latest = latest;
  // With nothing on screen there is nothing to swap under the reader.
  if (!s.files?.files.length) show(view, latest);
  view.artifacts[view.taskKey(s.taskId)] = { result: latest };
}

function show(view, files) {
  const s = view.screen;
  s.files = files;
  s.patches = {};
  const paths = files.files.map((f) => f.path);
  if (!paths.includes(s.path)) s.path = paths.includes(s.initialPath) ? s.initialPath : paths[0] ?? null;
}

export function pollScreen(view, cx) {
  const s = view.screen;
  if (s.fixture || view.reading) return;
  view.reading = true;
  cx.spawn(async (cx) => {
    try {
      await readScreen(view);
      s.problem = null;
    } catch (e) {
      s.problem = String(e?.message ?? e);
    }
    view.reading = false;
    for (const [path, patch] of Object.entries(s.patches)) if (patch.error) delete s.patches[path];
    loadPatches(view, cx);
    showHandoff(view, cx);
    cx.notify();
  });
}

// ---- the fixture

const rowsOf = (out, path) =>
  ({ ...preparePatch(parsePatch(out.text), path), truncated: out.truncated, why: out.why });

/** Fills the screen from its fixture file, once. */
export function loadFixture(view, cx) {
  const s = view.screen;
  cx.spawn(async (cx) => {
    try {
      const raw = await readTextFile(s.fixture);
      if (raw == null) throw new Error(`No such fixture: ${s.fixture}`);
      const { task, report, files, patches, comments } = JSON.parse(raw);
      view.report = localReport(report, null);
      view.fixtureComments = comments ?? { comments: [], dropped: [] };
      s.taskId = view.selected = task;
      s.latest = files;
      show(view, files);
      for (const { path, binary } of files.files) {
        if (binary) continue;
        s.patches[path] = patches[path] ? rowsOf(patches[path], path) : { error: "Not in the fixture" };
      }
      view.artifacts[view.taskKey(task)] = { result: files };
    } catch (e) {
      s.problem = String(e?.message ?? e);
    }
    cx.notify();
  });
}

// ---- {fps: true}

/** Scrolls the diff down and up for ever, to measure its frame times. */
export function measureScroll(view, cx) {
  const s = view.screen;
  s.scroll = VirtualListScrollHandle.new();
  let at = 0;
  let step = SWEEP;
  cx.timer.every(16, (cx) => {
    if (!appWindow()?.visible || !s.lines) return;
    // The last row that can be at the top, so the sweep turns as soon as the end shows.
    const last = Math.max(0, s.lines - Math.floor(s.scroll.viewport_size().height / s.lineH));
    if (at >= last) step = -SWEEP;
    else if (at <= 0) step = SWEEP;
    at = Math.max(0, Math.min(last, at + step));
    s.scroll.scroll_to_item(at, "top");
    cx.notify(); // a scroll alone does not ask for a frame
  });
}

// The patches to have: the file shown, and every file a comment or finding has to be placed in.
function needed(view) {
  const s = view.screen;
  const task = view.report && taskOf(view);
  if (!task || !s.files) return [];
  return pathsNeeded(s.files.files, state(view), reviewOf(view, task));
}

/** Shows the diff read last, and places the comments on it. */
export function reload(view, cx) {
  view.keys.focus();
  forgetRefusal(view);
  show(view, view.screen.latest);
  loadPatches(view, cx);
  showHandoff(view, cx);
  cx.notify();
}

export function loadPatches(view, cx) {
  const s = view.screen;
  if (s.fixture || !s.files?.head) return;
  const { patches, files: { base, head, files } } = s;
  const shown = files.find((f) => f.path === s.path);
  for (const path of new Set([...(shown && !shown.binary ? [s.path] : []), ...needed(view)])) {
    if (patches[path]) continue;
    const patch = { pending: true };
    patches[path] = patch;
    cx.spawn(async (cx) => {
      try {
        const out = await ask(view.machine, "diff", s.tasksFile, s.taskId, "--path", path, "--base", base,
          "--head", head);
        if (!out) throw new Error("herdr-spec-kit is not installed on that machine.");
        // An empty patch with a reason was not read, unless nothing changed.
        if (!out.text && out.why && out.why !== "no changes") throw new Error(out.why);
        Object.assign(patch, rowsOf(out, path));
      } catch (e) {
        patch.error = String(e?.message ?? e);
      }
      patch.pending = false;
      cx.notify();
    });
  }
}

function showHandoff(view, cx) {
  const s = view.screen;
  const task = view.report && taskOf(view);
  if (s.fixture || !task?.handoff || !s.files || s.files.files.length || s.pane.doc?.path === task.handoff) return;
  openDoc(s.pane, { kind: "handoff", path: task.handoff }, view.machine, cx);
}

/** Everything on screen: the task, its items as placed, and whether they can be sent. */
export function model(view) {
  const s = view.screen;
  const task = view.report && taskOf(view);
  if (!task || !s.files) return null;
  const review = reviewOf(view, task);
  const need = needed(view);
  const waiting = new Set(need.filter((path) => !s.patches[path]?.rows));
  const maps = Object.fromEntries(Object.entries(s.patches)
    .filter(([, p]) => p.rows).map(([path, p]) => [path, p.maps]));
  const all = screenItems(state(view), review, maps, s.files.head);
  // One whose patch is not read yet is not "on an older version": it waits.
  const read = (list) => list.filter((i) => !waiting.has(i.path));
  const items = { placed: read(all.placed), unanchored: read(all.unanchored) };
  const reason = commentableReason(task, Boolean(s.latest?.foreign_branch));
  return {
    task, review, items, reason,
    canAct: reason === null && !s.sending,
    ready: waiting.size === 0,
    failed: need.map((path) => s.patches[path]?.error).find(Boolean) ?? null,
    count: all.placed.length + all.unanchored.length,
    newer: Boolean(s.latest && s.latest.head !== s.files.head),
  };
}

// ---- comments

export function closeEditor(view) {
  const { editor } = view.screen;
  if (!editor) return;
  view.release(editor.input);
  view.screen.editor = null;
  view.screen.hint = null;
  view.keys.focus(); // the button that closed it may be gone
}

const draft = (editor) => editor.input.value();

// Opens the text box, unless another holds words: a draft is never dropped by a click elsewhere.
export function openEditor(view, target, text, cx) {
  const s = view.screen;
  const open = s.editor;
  if (open && draft(open).trim() && draft(open) !== (open.item?.text ?? "")) {
    s.hint = `Save or cancel the comment on ${open.path ?? "the task"} first.`;
    return cx.notify();
  }
  closeEditor(view);
  const input = TextareaState.new({ placeholder: "Comment…", value: text, rows: 4 });
  view.heed(input);
  s.editor = { ...target, input };
  s.picked = null;
  input.focus();
  cx.notify();
}

export function save(view, cx) {
  const { editor } = view.screen;
  const m = model(view);
  const text = editor && draft(editor);
  if (!m?.canAct || !text?.trim()) return;
  const id = `c${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`;
  setState(view, saveComment(state(view), editor, text, m.review, Date.now(), id));
  closeEditor(view);
  forgetRefusal(view);
  loadPatches(view, cx);
  cx.notify();
}

const forgetRefusal = (view) => Object.assign(view.screen, { error: null, retry: null, note: null });

const itemById = (m, id) => [...m.items.placed, ...m.items.unanchored].find((i) => i.id === id);

export function edit(view, id, cx) {
  const m = model(view);
  const item = m?.canAct && itemById(m, id);
  if (item) openEditor(view, { path: item.path, item }, item.text, cx);
}

export function remove(view, id, cx) {
  const m = model(view);
  const item = m?.canAct && itemById(m, id);
  if (!item) return;
  if (view.screen.editor?.item?.id === id) closeEditor(view);
  setState(view, removeComment(state(view), item));
  view.screen.picked = null;
  forgetRefusal(view);
  view.keys.focus();
  cx.notify();
}

/** A click on a row of the diff list, by its key. */
export function clickRow(view, key, cx) {
  const s = view.screen;
  const at = key.indexOf(":");
  const [kind, id] = at < 0 ? [key, null] : [key.slice(0, at), key.slice(at + 1)];
  if (kind === "save") return save(view, cx);
  if (kind === "cancel") {
    closeEditor(view);
    return cx.notify();
  }
  if (kind === "edit") return edit(view, id, cx);
  if (kind === "remove") return remove(view, id, cx);
  const m = model(view);
  if (!m?.canAct) return;
  if (kind === "c") {
    s.picked = s.picked === id ? null : id;
    return cx.notify();
  }
  const row = kind === "l" ? s.patches[s.path]?.rows?.[Number(id)] : null;
  if (!row || row.kind === "hunk") return;
  const old = row.kind === "del";
  openEditor(view, {
    path: s.path, side: old ? "old" : "new", line: old ? row.oldLine : row.newLine, quote: row.text,
    head: s.files.head,
  }, "", cx);
}

// ---- sending

export function dismiss(view, n, cx) {
  if (view.screen.fixture) return;
  view.keys.focus();
  forgetRefusal(view);
  view.dismiss({ task: view.screen.taskId, n }, cx);
}

/** Sends every comment and kept finding as one change request. `force` is the person's yes, and sends what
 *  the refused send would have. */
export function send(view, cx, force = false) {
  const s = view.screen;
  const m = model(view);
  if (s.fixture || s.sending || !m || m.reason !== null) return;
  let what = force ? s.retry : null;
  if (!what) {
    if (!m.ready || !m.count || s.editor) return;
    what = {
      body: requestBody(m.task.pr, s.files.head, m.items), sent: state(view).comments, review: m.review,
    };
  }
  const { tasksFile, taskId } = s;
  const { machine } = view;
  const key = view.taskKey(taskId);
  const term = view.around(m.task).coordinator;
  Object.assign(s, { sending: true, error: null, retry: null, note: null, hint: null });
  s.picked = null;
  view.keys.focus(); // so that Esc comes here, and not past the screen
  cx.notify();
  cx.spawn(async (cx) => {
    const item = { kind: "request", task: taskId, words: what.body, force };
    let error = null;
    try {
      const out = await act(machine, command(item, tasksFile));
      if (!out) throw new Error("herdr-spec-kit is not installed on that machine.");
      if (out.event === "repo_busy") error = "Another task is using this repo. Try again when it is done.";
      else if (!["started", "dialog"].includes(out.event)) {
        error = String(out.say ?? out.why ?? out.msg ?? out.event).split("\n")[0];
      }
    } catch (e) {
      error = String(e?.message ?? e);
    }
    if (error) {
      s.error = error;
      s.retry = wantsYes(item, error) ? what : null;
    } else {
      s.note = await sent(view, what, { key, tasksFile, taskId, machine, term });
    }
    s.sending = false;
    cx.notify();
    pollScreen(view, cx);
  });
}

// The fix round has started: forget what went, close its review and have the coordinator go on. Nothing
// here brings the comments back, or a second Send would start a second round.
async function sent(view, { sent: comments, review }, { key, tasksFile, taskId, machine, term }) {
  const notes = ["Sent to the worker"];
  view.setCommentState(key, afterSend(view.commentState(key), comments, review));
  if (review) {
    try {
      const out = await act(machine, ["review", "close", tasksFile, taskId, String(review.n)]);
      if (!out) throw new Error("herdr-spec-kit is not installed on that machine.");
      view.closing[`${key}|${review.n}`] = { done: true };
    } catch (e) {
      notes.push(`the review was not closed: ${String(e?.message ?? e)}`);
    }
  }
  if (!term) notes.push(UNFOLLOWED);
  else {
    const { error } = await deliver(hc, term, GO_ON);
    if (error) notes.push(`the coordinator was not told to go on: ${error}`);
  }
  return notes.join("; ");
}

// ---- keys

export function screenKey(view, e, cx) {
  const { control, platform, alt } = e.modifiers;
  // Closing mid-send would leave what went looking unsent.
  if (view.screen.sending && e.key === "escape") return cx.stop_propagation();
  if (view.typing) {
    if (e.key !== "escape") return;
    view.typing.blur(); // Esc leaves the text box, not the screen
    view.keys.focus();
    return cx.stop_propagation();
  }
  if (control || platform || alt) return;
  if (view.menu.open && view.menuKey(e.key, cx)) cx.stop_propagation();
}

// ---- drawing

const text = (size, color, value) => div().w_full().whitespace_normal().text_size(size)
  .line_height(`${size * 1.45}px`).text_color(color).child(value);

const where = (item) => (item.path == null ? "General"
  : item.line == null ? item.path : `${item.path}:${item.line}`);

const author = (item) => (item.from ? `${item.from.label} · ${item.from.severity}` : "Comment");

// The open text box's element, in the list or in the left pane.
function textBox(view, p) {
  const t = theme();
  const { input } = view.screen.editor;
  return Textarea.new(input).w_full().p(6).rounded(RADIUS_MD).border(1)
    .border_color(view.typing === input ? p.focusRing : t.border).bg(t.background).text_color(t.foreground);
}

/** One row of the diff list, in the colours of `p`. No handlers: the list's on_item_click takes every
 *  press. */
export function diffRow(view, r, size, p, patch) {
  const t = theme();
  if (r.kind === "editor") return div().w_full().h(r.h).px(12).py(4).child(textBox(view, p).h(r.h - 8));
  if (r.kind === "action") {
    const look = p.button.secondary;
    return div().flex().items_center().w_full().h(r.h).px(12).cursor_pointer()
      .child(div().id(r.key).px(10).rounded(RADIUS_MD).bg(look.fill).border(1).border_color(look.border)
        .hover((s) => s.bg(look.hover)).active((s) => s.bg(look.pressed))
        .text_size(size - 1).text_color(look.text).child(r.label));
  }
  if (r.kind === "card") {
    const older = r.item.older ? " · on an older version" : "";
    // listRows gives the card CARD_PAD beyond its lines.
    const each = (r.h - CARD_PAD) / (r.text.length + 1);
    const cardLine = (color, value) => div().flex_none().h(each).line_height(`${each}px`).truncate()
      .text_color(color).child(value);
    return div().w_full().h(r.h).px(12).py(4).cursor_pointer()
      .child(v_flex().w_full().h_full().px(8).rounded(RADIUS_MD).border(1).border_color(t.border).bg(t.surface)
        .child(cardLine(t.muted, `${author(r.item)}${older}`).text_size(size - 2))
        .children(r.text.map((line) => cardLine(t.foreground, line || " ").text_size(size))));
  }
  const number = (n) => div().flex_none().w(size * 3.2).text_color(p.gutterNum).child(n == null ? "" : String(n));
  const { row } = r;
  if (r.kind === "hunk") {
    return div().flex().w_full().h(r.h).px(6).items_center().bg(p.hunkBg).text_color(p.hunkText)
      .font_family(view.codeFont).text_size(size).child(div().truncate().child(row.text));
  }
  const [mark, markColor, tint, wordTint] = row.kind === "add" ? ["+", p.addMark, p.addBg, p.addWordBg]
    : row.kind === "del" ? ["−", p.delMark, p.delBg, p.delWordBg] : [" ", p.contextText];
  const plain = row.kind === "context" ? p.contextText : p.syntax.plain;
  const span = ({ kind, text: value, changed }) => div().flex_none().whitespace_nowrap()
    .text_color(kind === "plain" ? plain : p.syntax[kind])
    .when(changed, (el) => el.bg(wordTint))
    .child(value);
  return div().flex().w_full().h(r.h).px(6).items_center().font_family(view.codeFont).text_size(size)
    .cursor_pointer()
    .when(tint, (el) => el.bg(tint))
    .child(number(row.oldLine))
    .child(number(row.newLine))
    .child(div().flex_none().w(size).text_color(markColor).child(mark))
    .child(div().flex().flex_none().children(rowSpans(patch, Number(r.key.slice(2))).map(span)));
}

const notice = (value) => div().p(16).text_size(12).text_color(theme().muted).child(value);

/** `+added −removed`, in the code font and the diff's colours. */
const counts = (view, p, added, removed) => div().flex().flex_none().gap(6).font_family(view.codeFont)
  .child(div().text_color(p.addMark).child(`+${added}`))
  .child(div().text_color(p.delMark).child(`−${removed}`));

// The shown file, above its diff: its path, what happened to it and how much.
function fileHeader(view, p, file) {
  const t = theme();
  return div().flex().flex_none().items_center().gap(8).w_full().px(12).py(5).text_size(12)
    .border_b(1).border_color(t.border)
    .child(div().min_w(0).truncate().font_family(view.codeFont).text_color(t.foreground)
      .child(file.old_path ? `${file.old_path} → ${file.path}` : file.path))
    .child(div().flex_none().text_color(t.muted).child(file.status))
    .child(file.binary ? div().flex_none().text_color(t.muted).child("binary")
      : counts(view, p, file.added, file.removed));
}

function diffPane(view, m, p) {
  const s = view.screen;
  const t = theme();
  if (!s.files.files.length) {
    const { why } = s.files;
    return v_flex().size_full().min_h(0)
      .when(why && why !== "no changes", (el) => el.child(notice(why)))
      .child(m.task.handoff ? docBody(s.pane) : notice("Nothing recorded for this task."));
  }
  const file = s.files.files.find((f) => f.path === s.path);
  const framed = (body) => v_flex().size_full().min_h(0)
    .when(file, (el) => el.child(fileHeader(view, p, file)))
    .child(body);
  if (file?.binary) return framed(notice("Binary file, not shown"));
  const patch = s.patches[s.path];
  if (patch?.error) return framed(notice(`Could not read the diff: ${patch.error}`));
  if (!patch?.rows) return framed(notice("Reading…"));
  const size = Number(settings().font_size) || 13;
  const lineH = Math.round(size * 1.5);
  const advance = size * 0.62; // a monospace character's width, near enough
  const room = s.width || 700;
  const rows = listRows({
    rows: patch.rows, items: m.items.placed.filter((i) => i.path === s.path),
    editor: s.editor?.path === s.path && !unanchored(m, s.editor) ? s.editor : null,
    // Cards are in Geist: an ordinary letter is about 0.6 of the size.
    selected: s.picked, canAct: m.canAct, lineH, cols: Math.max(20, Math.floor((room - 48) / (size * 0.6))),
  });
  const gutter = size * 7.4 + 12;
  Object.assign(s, { lines: rows.length, lineH });
  return framed(v_flex().flex_1().w_full().min_h(0)
    .when(patch.truncated, (el) => el.child(div().flex_none().px(12).py(4).bg(t.surface).text_size(12)
      .text_color(t.blocked).child("File diff truncated at 5,000 lines.")))
    .when(!rows.length, (el) => el.child(notice("No lines changed.")))
    .child(div().relative().flex_1().min_h(0).w_full()
      .child(div().id("diff-x").size_full().overflow_x_scrollbar()
        .child(div().h_full().w_full().min_w(patch.longest * advance + gutter)
          .child(v_virtual_list("review-diff", rows.length, rows.map((r) => r.h), (i) => rows[i].key,
            (range) => rows.slice(range.start, range.end).map((r) => diffRow(view, r, size, p, patch)))
            .size_full().when(s.scroll, (el) => el.track_scroll(s.scroll))
            .on_item_click((key, cx) => clickRow(view, key, cx)))))
      .child(Scrollbar.vertical("review-diff").viewport_from_layout().absolute().inset_0())
      .when(s.scroll, (el) => el.child(fps_monitor().frame_budget(16.7).anchor("top_left")))));
}

// Whether the text box is on an item listed above the files, so it shows there.
const unanchored = (m, editor) => Boolean(editor?.item)
  && m.items.unanchored.some((i) => i.id === editor.item.id);

function above(view, m, item, p) {
  const t = theme();
  const editing = view.screen.editor?.item?.id === item.id;
  const small = (label, value) => button(`${label}-${item.id}`, value, null,
    (_e, cx) => (label === "edit" ? edit(view, item.id, cx) : remove(view, item.id, cx)));
  return v_flex().id(`above-${item.id}`).flex_none().w_full().gap(4).p(6).rounded(RADIUS_MD).border(1)
    .border_color(t.border).text_size(12)
    .when(item.path != null, (el) => el.child(text(11, t.muted, where(item)).font_family(view.codeFont)))
    .child(text(11, t.muted, [item.path == null ? where(item) : null, author(item),
      item.older ? "on an older version" : null].filter(Boolean).join(" · ")))
    .when(!editing, (el) => el.child(text(12, t.foreground, item.text)))
    .when(editing, (el) => el.child(textBox(view, p).h(90)).child(div().flex().gap(6)
      .child(button(`save-${item.id}`, "Save", null, (_e, cx) => save(view, cx)))
      .child(button(`cancel-${item.id}`, "Cancel", null, (_e, cx) => { closeEditor(view); cx.notify(); }))))
    .when(!editing && m.canAct, (el) => el.child(div().flex().gap(6)
      .child(small("edit", "Edit"))
      .child(small("remove", item.from ? "Drop" : "Delete"))));
}

function sidebar(view, m, p) {
  const s = view.screen;
  const t = theme();
  const all = [...m.items.placed, ...m.items.unanchored];
  const file = (f, i) => {
    const count = all.filter((x) => x.path === f.path).length;
    const shown = f.path === s.path;
    return v_flex().id(`changed-${i}`).flex_none().w_full().px(8).py(3).rounded(RADIUS_SM).cursor_pointer()
      .when(shown, (el) => el.bg(p.tab.active.fill))
      .when(!shown, (el) => el.hover((x) => x.bg(p.hover)))
      .active((x) => x.bg(p.pressed))
      .tooltip(f.old_path ? `${f.old_path} → ${f.path}` : f.path)
      .on_click((_e, cx) => {
        s.path = f.path;
        loadPatches(view, cx);
        cx.notify();
      })
      .child(div().w_full().truncate().font_family(view.codeFont).text_size(12).text_color(t.foreground)
        .when(shown, (el) => el.font_weight(600)).child(f.path))
      .child(div().flex().items_center().gap(8).text_size(11).text_color(t.muted)
        .child(f.status)
        .child(f.binary ? "binary" : counts(view, p, f.added, f.removed))
        .when(count, (el) => el.child(div().flex_1()).child(div().flex_none().px(6).rounded(RADIUS_MD)
          .bg(p.pressed).text_color(t.foreground).child(String(count)))));
  };
  return v_flex().id("review-files").flex_none().w(SIDE).h_full().min_h(0).overflow_y_scroll().gap(6).p(6)
    .border_r(1).border_color(t.border)
    .when(m.items.unanchored.length, (el) => el
      .child(div().text_size(11).font_weight(600).text_color(t.foreground).child("Unanchored / General"))
      .children(m.items.unanchored.map((item) => above(view, m, item, p))))
    .children(s.files.files.map(file));
}

// diffTotals' line, its counts in the code font.
function totals(view, p, files) {
  const [count] = diffTotals(files).split(" · ");
  const sum = (key) => files.reduce((total, f) => total + f[key], 0);
  return div().flex().flex_none().gap(6).text_color(theme().muted).child(`${count} ·`)
    .child(counts(view, p, sum("added"), sum("removed")));
}

function header(view, m, p) {
  const s = view.screen;
  const t = theme();
  const { task } = m;
  const reviewing = reviewCard(task, terminals());
  const line = () => div().flex().flex_wrap().items_center().gap(8).w_full();
  const note = (color, value) => div().min_w(0).whitespace_normal().text_color(color).child(value);
  const blocked = !m.canAct || !m.ready || !m.count || Boolean(s.editor);
  return v_flex().flex_none().w_full().gap(4).px(12).py(6).border_b(1).border_color(t.border).text_size(12)
    .child(line()
      .child(div().font_weight(600).text_color(t.foreground).child([task.id, task.title].filter(Boolean).join(" · ")))
      .when(task.pr, (el) => el.child(button("screen-pr",
        task.pr_number == null ? "PR" : `PR #${task.pr_number}`, task.pr,
        (_e, cx) => { if (!s.fixture) openPr(task.pr, cx); }, !/^https?:\/\//.test(task.pr))))
      .when(s.files.files.length, (el) => el.child(totals(view, p, s.files.files)))
      .child(div().flex_1())
      .when(m.reason === null, (el) => el.child(button("send",
        s.sending ? "Sending…" : `Send to worker (${m.count})`, s.editor ? "Save or cancel the comment first" : null,
        (_e, cx) => send(view, cx), blocked, "primary")))
      .when(m.reason !== null, (el) => el.child(note(t.muted, m.reason)))
      .when(m.review, (el) => el.child(button("screen-dismiss", "Dismiss",
        s.editor ? "Save or cancel the comment first" : "Drop this review's findings",
        (_e, cx) => dismiss(view, m.review.n, cx), s.sending || Boolean(s.editor))))
      // Closing now would leave what was sent looking unsent.
      .child(iconButton("screen-close", ICONS.close, "Close (Esc)", () => closeOverlay(view.part.overlay),
        { off: s.sending })))
    .when(can(view.report, "review"), (el) => el.child(reviewControl(view, task)))
    .when(reviewing?.kind === "review-dialog" || reviewing?.kind === "review-failed",
      (el) => el.child(note(t.blocked, reviewing.text)))
    .when(view.askError, (el) => el.child(note(t.blocked, `Not sent: ${view.askError?.error}`)))
    .when(view.closing[`${view.taskKey(task.id)}|${task.review?.n}`]?.error,
      (el) => el.child(note(t.blocked, `Failed: ${view.closing[`${view.taskKey(task.id)}|${task.review?.n}`].error}`)))
    .when(!m.ready, (el) => el.child(note(m.failed ? t.blocked : t.muted,
      m.failed ? `Could not read the diff: ${m.failed}` : "Reading the comments' files…")))
    .when(s.error, (el) => el.child(line()
      .child(note(t.blocked, `Not sent: ${s.error}`))
      .when(s.retry, (x) => x.child(button("send-force", "Yes, do it anyway", "The push may clear the PR's approval",
        (_e, cx) => send(view, cx, true), s.sending)))))
    .when(s.note, (el) => el.child(note(t.muted, s.note)))
    .when(s.hint, (el) => el.child(note(t.blocked, s.hint)))
    .when(s.problem, (el) => el.child(note(t.blocked, `Could not refresh: ${s.problem}`)))
    .when(m.newer, (el) => el.child(line()
      .child(note(t.foreground, "New changes"))
      .child(button("reload", "Reload", s.editor ? "Save or cancel the comment first" : "Show the new commits",
        (_e, cx) => reload(view, cx), s.sending || Boolean(s.editor)))));
}

export function screenView(view, cx) {
  const s = view.screen;
  const t = theme();
  const p = colors();
  const m = model(view);
  const root = v_flex().id("review-screen").size_full().min_h(0).bg(t.background).font_family(UI_FONT)
    .track_focus(view.keys).on_key_down((e, cx) => screenKey(view, e, cx));
  if (!m) {
    return root
      .child(div().flex().justify_end().p(8).child(iconButton("screen-close", ICONS.close, "Close (Esc)",
        () => closeOverlay(view.part.overlay))))
      .child(notice(s.problem ?? (view.report && s.files ? "That task is no longer in the run." : "Reading…")));
  }
  // Another file fades in, and again when its lines arrive.
  const shown = `${s.path}|${Boolean(s.patches[s.path]?.rows)}`;
  view.fade(cx, shown);
  return root
    .child(header(view, m, p))
    .child(div().flex().flex_1().w_full().min_h(0)
      .child(sidebar(view, m, p))
      .child(div().flex_1().h_full().min_w(0).min_h(0)
        .on_size_change((size, cx) => {
          s.width = size.width / (Number(settings().zoom) || 1);
          cx.notify();
        })
        // Keyed by what it shows, so that it starts clear instead of easing out of the last.
        .child(v_flex().id(`diff-${shown}`).size_full().min_h(0)
          .opacity(view.fading ? 0 : 1).transition("opacity", view.fadeMs)
          .child(diffPane(view, m, p)))));
}
