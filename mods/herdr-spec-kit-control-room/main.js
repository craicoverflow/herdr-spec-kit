// The control room: one herdr-spec-kit run as a dependency graph, in a near full-screen dialog (or a
// Herdr tab), made to be the one place to work a run from. It reads through `hsk runs` and `hsk report` on every
// connected machine, and its buttons run the kit's commands on the run's machine. `hsk mod install` links this
// folder into Herdr. Opening it also starts the watcher (watcher.js), which toasts what needs you while it is
// closed.
//
// Around the graph: the rail (rail.js) with every run and the agents that belong to none; the inspector
// (inspector.js) with the selected task, its actions, criteria and files; the needs-you bar; a ticker of the
// run's last events; and a line that talks to the coordinator or starts new work (start.js). An agent's shell
// opens in a modal over it, so the selected tab never changes.
//
// It shows the focused space's run, or the one picked in the rail until focus moves to another space.
//
// Props: {bar}, {reader} and {changes} are the parts of its modals (modal.js, reader.js, changes.js). {watch: true} is the watcher.
// {changes_fixture} draws the review screen from a JSON file; with {fps: true} it keeps scrolling the diff.
// {tasks_file} starts on that run, as if picked in the rail. {fixture, fixture_prev?, select?} draws a report
// from a JSON file instead (screenshots), with that task selected. {fps: true} shows the frame monitor and
// keeps panning, to measure the frame budget.

import { View, div, PathBuilder } from "gpui-kit";
import { v_flex, Button, InputState, Input } from "gpui-base";
import { fps_monitor } from "gpui-fps";
import {
  hc, readTextFile, window as appWindow, checking, theme, settings, fonts, panes, focused,
  spaces, terminals, props, shared, setShared, openOverlay, closeOverlay, pickFolder, notify, run as command, exec,
} from "herdr";
import {
  MOD, graph, diff, matchRun, timeAgo, tabShown, hold, heldFlags, recount, costsAt, crossfade,
  FLAG_MS, needsRows, rowKey, pruneSent, sentence, deliver, perform, peekable, ticker, localReport, card,
  isLive, shellModal, taskContext, taskDocs, specDocs, readerModal, can, UNFOLLOWED,
  hasArtifactTab, shownTab, reviewCards, mergeWarning,
} from "./model.js";
import {
  commentKey, commentState, withCommentState, unsentCount, withoutReview, modelOptions, reviewSentence,
} from "./review.js";
import { layout, BOX, CHIP, fit, zoomAt, neighbour, reveal } from "./layout.js";
import { edgePath, strokePoints, dashPhase, DASH, PILL } from "./edges.js";
import { act, ask, listRuns } from "./kit.js";
import { startWatcher, watch, GOTO } from "./watcher.js";
import { shellBar, focusShell, openPr } from "./modal.js";
import { ICONS, button, colors, focusStyle, iconButton, tab } from "./controls.js";
import { openDoc, reader } from "./reader.js";
import { progress, coordinatorTerm } from "./work.js";
import { startCoordinator, startWork } from "./start.js";
import { rail, RAIL } from "./rail.js";
import { inspector, INSPECTOR } from "./inspector.js";
import {
  changesModal, initScreen, loadFixture, measureScroll, pollScreen, screenView,
} from "./changes.js";
import { RADIUS_MD, RADIUS_SM, UI_FONT, blendOver, codeFont, durations, parseReduceMotion } from "./style.js";

const EVERY = 2000;
const COMMENTS = `${MOD}.comments`; // the unsent comments and dropped findings, kept by Herdr
const NO_RUN = "No herdr-spec-kit run in this space. Pick one on the left, or start new work below.";
const WIDE = 1000; // the width from which the rail shows by itself
const CARD = 340; // a hover card's width
const FRAME = 33; // moving dashes and counts, about 30 fps
const SPIN = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];

// Herdr's zoom: event positions and sizes are window px, styles are px before the zoom.
const unzoom = (p) => {
  const z = Number(settings().zoom) || 1;
  return { x: p.x / z, y: p.y / z };
};

const block = (x, y, w, h) => div().absolute().left(x).top(y).w(w).h(h);

const line = (text, size, color, z) => div().w_full().truncate().text_size(size * z)
  .line_height(`${size * 1.4 * z}px`).text_color(color).child(text);

// One stroke through `points`, painted over the whole canvas.
function stroke(points, color, zoom, dashed) {
  let path = PathBuilder.stroke(Math.max(1, 2 * zoom));
  if (dashed) path = path.dash_array([DASH.on * zoom, DASH.off * zoom]);
  points.forEach((p, i) => { path = i ? path.line_to(p.x, p.y) : path.move_to(p.x, p.y); });
  return window.paint_path(path.build(), color).absolute().left(0).top(0).size_full();
}

// A pane that slides: a clip `width` wide around the pane at its full width, or around nothing once shut.
// It stays mounted, so GPUI has drawn it shut before it first opens.
function slot(id, width, ms, content) {
  return div().id(id).relative().flex().flex_none().h_full().overflow_hidden().w(width).transition("width", ms)
    .when(content, (el) => el.child(content));
}

// A running task's spinner, `ms` a frame; a still mark under Reduce Motion, where that is 0.
const spinner = (el, ms) => (ms ? el.frames(SPIN, ms) : el.child(SPIN[0]));

// The moving edges, a view of their own so a frame of dashes rebuilds nothing else. GPUI's `loop`
// swings there and back, so it cannot make dashes flow one way: the parent redraws this instead.
class Flow extends View {
  init() {
    this.scene = { view: null, edges: [] };
  }

  update(scene) {
    this.scene = scene;
  }

  render() {
    const { view, edges, still } = this.scene;
    const phase = still ? 0 : dashPhase(Date.now());
    const color = colors().edgeActive; // read here, so a change of theme shows
    return div().absolute().left(0).top(0).size_full().children(edges.map((edge) =>
      stroke(strokePoints(edge, view, phase), color, view.zoom, true)));
  }
}

export default class ControlRoom extends View {
  init(_props, cx) {
    // A tab's props come from props(), not from init's argument.
    const given = props() ?? {};
    this.installed = fonts(); // listed once: it is not free
    // Before the early returns: every copy of the mod draws with these.
    this.uiFont = UI_FONT;
    this.codeFont = codeFont(settings(), this.installed);
    this.shown = null; // what fades in, as last drawn: see fade()
    this.fading = false; // its body is drawn clear, to fade in
    this.initMotion(given.reduce_motion, cx);
    const review = given.changes || given.changes_fixture;
    this.part = given.bar || given.reader || review ? given : null; // a modal's part
    if (review) return this.initChanges(given, cx);
    if (this.part) {
      this.confirm = null; // the task action asking to be confirmed
      this.sent = null; // the one sent: {pending} | {at} | {error}
      if (checking()) return;
      if (given.bar) focusShell(given.bar, cx);
      if (given.reader) openDoc(this, given.reader.open, given.reader.machine, cx);
      return;
    }
    this.watcher = Boolean(given.watch);
    if (this.watcher) {
      if (!checking()) watch(cx);
      return;
    }
    this.overlay = given.overlay ?? null; // shown as a dialog
    this.forget();
    this.report = null;
    this.machine = null; // the machine of the run shown
    this.sent = {}; // needs-you rows sent or sending, by rowKey
    this.open = null; // {key, input?}: the row asking to confirm a merge, or for an answer
    this.scene = null; // what render draws, built by refresh()
    this.flowing = 0; // edges with moving dashes
    this.counting = false; // a cost is counting up
    this.ticking = false; // a running timer shows
    this.moving = null; // the frame timer
    this.message = null;
    this.manual = null; // the view after a pan or zoom; null follows fit
    this.size = null;
    this.drag = null;
    this.panned = false; // the press now down has moved the view, so it is no click
    this.runs = null; // `hsk runs`, once read
    this.space = undefined; // the focused space's id
    this.chosen = given.tasks_file ?? (this.overlay && shared(GOTO)) ?? null; // picked over the space's run
    this.file = undefined; // the id of the run shown; null for none
    this.reading = false;
    this.retargeting = false;
    this.flow = cx.new(Flow);
    this.keys = cx.focus_handle(); // the keyboard, while no field has it
    this.typing = false;
    this.width = 0; // the whole room's
    this.railOpen = null; // shown or hidden by the person; null: by the width
    this.railLeaving = null; // the timer that runs while the rail slides shut
    this.railSnap = false; // the first measurement shows the rail at once
    this.leaving = null; // the inspector sliding shut: {view, node, pane, timer}
    this.selected = null; // the id of the task in the inspector
    this.openTab = "overview"; // the inspector's tab, else a document's kind
    this.pane = this.emptyPane(); // the document it reads
    this.deed = null; // the task action: {action, asking?, input?, pending?, done?, error?, item?}
    this.runDeed = null; // the run's: {kind, label, asking?, pending?, error?}
    this.initReview(cx);
    this.saying = "coordinator"; // what the line at the bottom does: that, or "work"
    this.said = null; // how its last send went
    this.where = null; // {folder, machine} picked for new work
    this.fields = null; // its two inputs
    this.starting = false;
    if (checking()) return;
    this.fields = {
      coordinator: this.field("Tell the coordinator…", (cx) => this.say(cx)),
      work: this.field("Describe the new work…", (cx) => this.say(cx)),
    };
    if (this.overlay) {
      setShared(GOTO, null);
      cx.timer.after(100, () => { if (!this.typing) this.keys.focus(); });
    }
    if (!given.fixture) startWatcher();
    const tab = focused()?.tab;
    this.tab = panes().some((p) => p.mod === MOD && p.tab === tab) ? tab : null;
    cx.timer.every(1000, (cx) => this.tick(cx));
    if (given.fps) this.measure(cx);
    if (given.fixture) {
      cx.spawn((cx) => this.play(given.fixture, given.fixture_prev, cx));
      return;
    }
    this.follow();
    cx.timer.every(EVERY, (cx) => this.poll(cx));
    this.poll(cx);
  }

  // Nothing animates until macOS has said whether Reduce Motion is on. `given` is the {reduce_motion} prop.
  initMotion(given, cx) {
    this.reduceMotion = typeof given === "boolean" ? given : true;
    if (typeof given === "boolean" || checking()) return;
    cx.spawn(async (cx) => {
      try {
        const r = await exec("defaults", ["read", "com.apple.universalaccess", "reduceMotion"]);
        this.reduceMotion = r.code === 0 && parseReduceMotion(r.stdout);
      } catch {
        this.reduceMotion = false;
      }
      // The room starts what moves only now.
      if (this.flow) this.refresh(cx);
      else cx.notify();
    });
  }

  // What a task's artifact and its review need, in the room and on the review screen.
  initReview(cx) {
    this.artifacts = {}; // {taskKey: {stamp, pending, result, error}}: `hsk diff --files`
    this.asked = {}; // {taskKey: {at, n}}: Review asked for
    this.askError = null; // {key, error}: an ask that did not go
    this.closing = {}; // {`${taskKey}|${n}`: {pending} | {done} | {error}}: review cards dismissed
    // The Review dropdown; `pick` null is Default.
    this.menu = { open: false, pick: null, hi: 0, trigger: cx.focus_handle(), list: cx.focus_handle() };
  }

  // The review screen's copy (changes.js).
  initChanges({ changes, changes_fixture: fixture = null, fps }, cx) {
    this.report = null;
    this.typing = false;
    this.reading = false;
    this.keys = cx.focus_handle();
    this.initReview(cx);
    initScreen(this, fixture ? {} : changes, fixture);
    if (checking()) return;
    cx.timer.after(100, () => { if (!this.typing) this.keys.focus(); });
    if (fps) measureScroll(this, cx);
    if (fixture) return loadFixture(this, cx);
    cx.timer.every(5000, (cx) => pollScreen(this, cx));
    // The Review button counts its review's time, and gives up on an ask after two minutes.
    cx.timer.every(1000, (cx) => {
      const task = this.selectedTask();
      if (task && (task.review?.state === "running" || this.asked[this.taskKey(task.id)])) cx.notify();
    });
    pollScreen(this, cx);
  }

  // ---- reading

  // ---- which run

  // A move to another space drops the run picked in the last one.
  follow() {
    const space = focused()?.space;
    if (space === this.space) return;
    if (this.space !== undefined) this.chosen = null;
    this.space = space;
  }

  // The id of the run to show, or null.
  target() {
    if (this.chosen) return this.chosen;
    const space = spaces().find((s) => s.id === this.space);
    return (space && matchRun(space, this.runs ?? [], terminals(), panes())?.id) ?? null;
  }

  // Drops the last run's report, so it never shows as this one's.
  switchTo(file) {
    this.closeRow();
    this.unselect();
    this.runDeed = null;
    this.said = null;
    this.file = file;
    this.report = null;
    this.message = file ? null : NO_RUN;
  }

  retarget(cx) {
    const file = this.target();
    if (file === this.file) return;
    this.switchTo(file);
    this.refresh(cx);
    this.poll(cx);
  }

  choose(file, cx) {
    this.chosen = file;
    this.retarget(cx);
  }

  // ---- reading

  onScreen() {
    if (!appWindow()?.visible) return false;
    return Boolean(this.overlay) || tabShown(panes(), focused()?.tab, this.tab);
  }

  poll(cx) {
    if (this.screen) return pollScreen(this, cx);
    if (this.reading || !this.onScreen()) return;
    this.reading = true;
    cx.spawn(async (cx) => {
      let stale = false;
      try {
        stale = await this.read();
      } catch (e) {
        this.message = String(e?.message ?? e);
      }
      this.reading = false;
      this.refresh(cx);
      if (stale) this.poll(cx);
    });
  }

  // True when the run to show changed while its report was being read.
  async read() {
    const { runs, failed } = await listRuns();
    this.runs = runs;
    this.follow();
    const file = this.target();
    if (file !== this.file) this.switchTo(file);
    // Why the focused space's machine gave no runs.
    const space = spaces().find((s) => s.id === this.space);
    const why = failed[space?.machine ?? ""];
    if (!file) {
      if (why?.old) this.show(why.old); // draws as "Update herdr-spec-kit"
      else this.message = why?.error ?? NO_RUN;
      return false;
    }
    const found = runs.find((r) => r.id === file);
    if (!found) {
      this.message = why?.error ?? NO_RUN;
      return false;
    }
    const report = await ask(found.machine, "report", found.tasks_file);
    if (this.file !== file) return true;
    this.machine = found.machine;
    this.show(localReport(report, found.machine));
    return false;
  }

  async play(fixture, prev, cx) {
    const load = async (path) => {
      const text = await readTextFile(path);
      if (text == null) throw new Error(`No such fixture: ${path}`);
      return JSON.parse(text);
    };
    try {
      if (prev) {
        this.show(await load(prev));
        this.refresh(cx);
        await cx.sleep(600);
      }
      this.show(await load(fixture));
    } catch (e) {
      this.message = String(e?.message ?? e);
    }
    this.refresh(cx);
    const { select } = props() ?? {};
    if (select) this.select(select, cx);
  }

  forget() {
    this.hover = null; // the id of the task under the pointer
    this.held = undefined; // unlocked! and lit edges, until when
    this.counts = {}; // cost count-ups
    this.tints = {}; // each box's two colour layers
    this.expire = false; // flags were just held: redraw when they end
    this.events = []; // the ticker's rows
    this.entering = new Set(); // keys of rows drawn clear, to fade in
    this.slide = false; // rows are entering: show them after their first draw
  }

  show(report) {
    const same = this.report?.run?.key === report.run?.key;
    const was = this.selectedTask()?.review?.n;
    if (!same) {
      this.manual = null;
      this.forget();
    } else {
      const now = Date.now();
      const flags = diff(this.report, report);
      this.held = hold(this.held, flags, now);
      this.counts = this.reduceMotion ? {} : recount(this.counts, this.report, report, now);
      this.expire = flags.unlocked.length + flags.lit.length > 0;
    }
    // While the last report is still here: the inspector slides shut showing it.
    if (this.selected && report.v === 1 && !report.tasks.some((t) => t.id === this.selected)) this.unselect();
    this.report = report;
    this.message = null;
    if (report.v !== 1) return;
    const had = new Set(this.events.map((row) => row.key));
    this.events = ticker(report.events);
    // A run's first report is all old news: only later lines fade in.
    const later = same && !this.reduceMotion;
    this.entering = new Set(later ? this.events.filter((row) => !had.has(row.key)).map((row) => row.key) : []);
    this.slide = this.entering.size > 0;
    this.sent = pruneSent(this.sent, this.file, report.needs_you);
    const listed = report.needs_you.map((item) => rowKey(this.file, item));
    if (this.open && !listed.includes(this.open.key)) this.closeRow();
    const task = this.selectedTask();
    if (!task) return;
    const tab = shownTab(report, task, this.openTab);
    if (tab !== this.openTab) this.closeMenu();
    this.openTab = tab;
    if (task.review?.n !== was) this.resetMenu();
  }

  // ---- needs you

  needs() {
    return needsRows(this.report, { terminals: terminals(), sent: this.sent, file: this.file });
  }

  closeRow() {
    this.release(this.open?.input);
    this.open = null;
  }

  // While `state` has the keyboard, it is not for the shortcuts.
  heed(state) {
    state.on("focus", (_e, cx) => {
      this.typing = state;
      cx?.notify(); // its ring
    });
    state.on("blur", (_e, cx) => {
      if (this.typing === state) this.typing = false;
      cx?.notify();
    });
  }

  // A one-line field.
  field(placeholder, onSubmit, value = "") {
    const input = InputState.new({ placeholder, value });
    this.heed(input);
    input.on("submit", (_e, cx) => onSubmit(cx));
    return input;
  }

  release(input) {
    if (!input) return;
    if (this.typing === input) {
      this.typing = false;
      this.keys.focus();
    }
    input.release();
  }

  // Herdr's cleanup call: fields and code views hold memory until released.
  close() {
    for (const held of [this.open?.input, this.deed?.input, this.fields?.coordinator, this.fields?.work,
      this.pane?.code, this.leaving?.pane.code, this.code, this.menu?.trigger, this.menu?.list, this.screen?.editor?.input,
      this.screen?.pane.code, this.screen?.scroll]) held?.release();
  }

  // A button's press: Merge, Answer and a gate's check ask first.
  press(row, cx) {
    if (row.kind === "show") {
      const task = this.report.tasks.find((t) => t.id === row.task);
      return openOverlay(shellModal(row.term, row.text, true, task && this.around(task)));
    }
    if (!["merge", "answer", "gate"].includes(row.kind)) return this.send(row.key, cx);
    this.closeRow();
    this.open = { key: row.key };
    if (row.kind === "answer") {
      // A failed send's words come back to try again.
      const input = this.field(`Answer for ${row.task}`, (cx) => this.send(row.key, cx), row.sent?.draft);
      input.focus();
      this.open.input = input;
    }
    cx.notify();
  }

  // Does what the row's button says, if the row still allows it: its command, else (an older kit) its
  // sentence typed into the coordinator's terminal. `kind` is "passed" or "failed" for a gate.
  send(key, cx, kind) {
    const { live, rows } = this.needs();
    const row = rows.find((r) => r.key === key);
    if (!row || row.disabled) return;
    const term = this.report.run.coordinator?.term;
    const tell = live ? (text) => deliver(hc, term, text) : null;
    const draft = this.open?.key === key ? this.open.input?.value() : undefined;
    if (row.direct) {
      if (row.kind === "answer" && !draft?.trim()) return;
      const doing = this.doer();
      this.closeRow();
      this.sent[key] = { pending: true };
      cx.notify();
      cx.spawn(async (cx) => {
        const result = await doing({ kind: kind ?? row.kind, task: row.task, words: draft });
        this.sent[key] = result.error ? { ...result, draft } : result;
        cx.notify();
        this.poll(cx);
      });
      return;
    }
    const text = sentence(row, draft);
    if (text == null) return;
    this.closeRow();
    this.sent[key] = { pending: true };
    cx.notify();
    cx.spawn(async (cx) => {
      const result = await tell(text);
      this.sent[key] = result.error ? { ...result, draft } : result;
      cx.notify();
    });
  }

  // Runs actions on the run shown now, even if another is by the time they end.
  doer() {
    const { machine } = this;
    const { tasks_file: tasksFile } = this.report.run;
    const { live } = this.needs();
    const { term } = this.report.run.coordinator ?? {};
    return (item) => perform((args, input) => act(machine, args, input), item,
      { tasksFile, tell: live ? (text) => deliver(hc, term, text) : null });
  }

  // ---- the selected task

  emptyPane() {
    return { code: null, doc: null, error: null, opened: (code) => this.heed(code) };
  }

  // `closing`: the inspector slides shut, rather than going to another task.
  unselect(closing = true) {
    if (closing) this.keepInspector();
    this.release(this.deed?.input);
    this.deed = null;
    this.selected = null;
    this.openTab = "overview";
    this.askError = null;
    this.resetMenu();
    this.release(this.pane.code);
    this.pane = this.emptyPane();
  }

  // Holds what the inspector shows until it has slid shut, apart from the room, which has moved on by then.
  keepInspector() {
    const node = this.selected && this.scene?.g?.nodes.find((n) => n.id === this.selected);
    if (!node || !this.motion().pane) return;
    this.dropInspector();
    const { selected, openTab, pane, report, machine, menu } = this;
    const view = Object.assign(Object.create(this), {
      selected, openTab, pane, report, machine, deed: null, askError: null, fading: false,
      menu: { ...menu, open: false },
    });
    if (pane.code && this.typing === pane.code) {
      this.typing = false;
      this.keys.focus();
    }
    this.leaving = { view, node, pane, timer: null };
    this.pane = this.emptyPane(); // so that the kept one's code is not released yet
  }

  expireInspector(cx) {
    const { leaving } = this;
    if (!leaving || leaving.timer) return;
    leaving.timer = cx.timer.after(this.motion().pane, (cx) => {
      this.dropInspector();
      cx.notify();
    });
  }

  dropInspector() {
    if (!this.leaving) return;
    this.leaving.timer?.cancel();
    this.leaving.pane.code?.release();
    this.leaving = null;
  }

  // Shows task `id` (null: none) in the inspector, on the same tab as the last one where it has it.
  select(id, cx) {
    if (id === this.selected) return;
    const kind = this.openTab;
    this.unselect(!id);
    if (id) this.dropInspector();
    this.selected = id;
    const task = id && this.report.tasks.find((t) => t.id === id);
    const doc = task && kind !== "overview" && taskDocs(this.report, task).find((d) => d.kind === kind);
    // A task with something to show opens on it; others keep the last tab, where they have it.
    if (task && hasArtifactTab(this.report, task)) this.showTab({ kind: "artifact" }, cx);
    else if (doc) this.showTab(doc, cx);
    const box = id && this.scene?.placed?.boxes[id];
    if (box && this.manual) this.manual = reveal(this.manual, box, this.size);
    this.fade(cx);
    this.redraw(cx);
  }

  // Draws a body clear once when what it shows, `now`, has changed: a transition eases later changes only.
  // Safe to call at any time. `now` is the inspector's task and tab, or the review screen's file (changes.js).
  fade(cx, now = this.selected ? `${this.selected}|${this.openTab}` : null) {
    if (now === this.shown) return;
    this.shown = now;
    const token = (this.faded ?? 0) + 1;
    this.faded = token;
    this.fading = Boolean(now) && !this.reduceMotion;
    if (!this.fading) return;
    cx.spawn(async (cx) => {
      await cx.sleep(50);
      if (this.faded !== token) return; // another is fading in by now
      this.fading = false;
      cx.notify();
    });
  }

  showTab(doc, cx) {
    this.closeMenu();
    this.openTab = doc?.kind ?? "overview";
    if (doc?.kind === "artifact") {
      const entry = this.artifacts[this.taskKey(this.selected)];
      if (entry?.error) entry.stamp = null; // opening the tab again reads again
      this.loadArtifact(cx);
    } else if (doc) openDoc(this.pane, doc, this.machine, cx);
    this.fade(cx);
    cx.notify();
  }

  // ---- what a task produced, and its review

  selectedTask() {
    return this.selected ? this.report?.tasks?.find((t) => t.id === this.selected) ?? null : null;
  }

  // Task `id` of the run shown, across runs and machines.
  taskKey(id) {
    return commentKey(this.machine, this.report?.run?.tasks_file, id);
  }

  // Reads the changed files of the task whose Artifact tab shows, again once the run has moved on. The
  // last answer stays up meanwhile.
  loadArtifact(cx) {
    const task = this.selectedTask();
    if (!task || this.openTab !== "artifact") return;
    const key = this.taskKey(task.id);
    const entry = this.artifacts[key] ??= { stamp: null, pending: false, result: null, error: null };
    const stamp = `${this.report.run.changed_at}|${task.status}|${task.pr}`;
    if (entry.pending || entry.stamp === stamp) return this.showHandoff(cx);
    entry.pending = true;
    entry.stamp = stamp;
    const { machine } = this;
    const { tasks_file: tasksFile } = this.report.run;
    cx.spawn(async (cx) => {
      try {
        const result = await ask(machine, "diff", tasksFile, task.id, "--files");
        if (!result) throw new Error("herdr-spec-kit is not installed on that machine.");
        entry.result = result;
        entry.error = null;
      } catch (e) {
        entry.error = String(e?.message ?? e);
      }
      entry.pending = false;
      this.showHandoff(cx);
      cx.notify();
    });
  }

  // With no changed files, the Artifact tab reads the handoff; once, so it keeps its place.
  showHandoff(cx) {
    const task = this.selectedTask();
    if (!task?.handoff || this.openTab !== "artifact" || this.pane.doc?.path === task.handoff) return;
    const { result } = this.artifacts[this.taskKey(task.id)] ?? {};
    if (result && !result.files.length) openDoc(this.pane, { kind: "handoff", path: task.handoff }, this.machine, cx);
  }

  // The review screen over the room, on `path` where given.
  openReview(task, path) {
    openOverlay(changesModal(this.report.run.tasks_file, task.id, this.machine, path));
  }

  // A list no longer drawn must not keep the keyboard.
  closeMenu() {
    if (!this.menu?.open) return;
    this.menu.open = false;
    this.keys.focus();
  }

  resetMenu() {
    if (this.menu) Object.assign(this.menu, { open: false, pick: null, hi: 0 });
  }

  openMenu(open, cx) {
    this.menu.open = open;
    this.menu.hi = 0;
    cx.notify();
  }

  pickModel(id, cx) {
    this.menu.pick = id;
    this.menu.open = false;
    this.keys.focus();
    cx.notify();
  }

  // Types the Review sentence to the coordinator: it starts the reviewer, never this mod.
  askReview(task, cx) {
    if (this.screen?.fixture) return;
    const term = this.around(task).coordinator;
    if (!term) return;
    const key = this.taskKey(task.id);
    const words = reviewSentence(task.id, this.menu.pick);
    const asked = { at: Date.now(), n: task.review?.n ?? null };
    this.asked[key] = asked;
    this.askError = null;
    this.resetMenu();
    cx.notify();
    cx.spawn(async (cx) => {
      const { error } = await deliver(hc, term, words);
      if (error && this.asked[key] === asked) {
        delete this.asked[key];
        this.askError = { key, error };
      }
      cx.notify();
    });
  }

  commentState(key) {
    return commentState(shared(COMMENTS), key);
  }

  setCommentState(key, next) {
    setShared(COMMENTS, withCommentState(shared(COMMENTS), key, next));
  }

  unsentCount(task) {
    const key = this.taskKey(task.id);
    // Dismissed, though the report may not say so yet: its findings no longer count.
    const closed = this.closing[`${key}|${task.review?.n}`]?.done;
    return unsentCount(closed ? { ...task, review: null } : task, this.commentState(key));
  }

  // Closes a review on the run's machine; only then are its findings forgotten.
  dismiss({ task: id, n }, cx) {
    const key = this.taskKey(id);
    const card = `${key}|${n}`;
    if (this.closing[card]?.pending || this.closing[card]?.done) return;
    const done = this.report.tasks.find((t) => t.id === id)?.review?.state === "done";
    const { machine } = this;
    const { tasks_file: tasksFile } = this.report.run;
    this.closing[card] = { pending: true };
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const out = await act(machine, ["review", "close", tasksFile, id, String(n)]);
        if (!out) throw new Error("herdr-spec-kit is not installed on that machine.");
        if (done) this.setCommentState(key, withoutReview(this.commentState(key), n));
        this.closing[card] = { done: true };
      } catch (e) {
        this.closing[card] = { error: String(e?.message ?? e) };
      }
      cx.notify();
      this.poll(cx);
    });
  }

  startDeed(action, cx) {
    const last = this.deed?.error && this.deed.action.kind === action.kind ? this.deed.item.words : "";
    this.release(this.deed?.input);
    this.deed = { action, asking: Boolean(action.confirm || action.ask) };
    if (action.ask) { // a failed one's words come back to try again
      this.deed.input = this.field(action.ask, (cx) => this.doDeed({}, cx), last);
      this.deed.input.focus();
    }
    if (!this.deed.asking) this.doDeed({}, cx);
    cx.notify();
  }

  endDeed(cx) {
    this.release(this.deed?.input);
    this.deed = null;
    cx.notify();
  }

  // Runs the action: with the words typed, or again with the person's yes (`more`).
  doDeed(more, cx) {
    const { action, input, item: last } = this.deed ?? {};
    if (!action || this.deed.pending) return;
    const words = input ? input.value() : last?.words;
    if (action.ask && !words?.trim()) return;
    const item = { kind: action.kind, task: action.task, anchor: action.anchor, words, ...more };
    this.release(input);
    const deed = { action, item, pending: true };
    this.deed = deed;
    cx.notify();
    const doing = this.doer();
    cx.spawn(async (cx) => {
      const { error, unfollowed } = await doing(item);
      deed.pending = false;
      deed.error = error;
      if (!error) deed.done = `${action.label}: done${unfollowed ? `, ${UNFOLLOWED}` : ""}`;
      // Another task is in the inspector by now.
      else if (this.deed !== deed) notify({ title: `${action.label} ${action.task} failed`, body: error, level: "error" });
      cx.notify();
      this.poll(cx);
    });
  }

  // ---- the run

  runAction(kind, label, confirm, cx) {
    if (this.runDeed?.pending) return;
    if (confirm && !this.runDeed?.asking) {
      this.runDeed = { kind, label, asking: true };
      return cx.notify();
    }
    const deed = { kind, label, pending: true };
    this.runDeed = deed;
    cx.notify();
    const doing = this.doer();
    cx.spawn(async (cx) => {
      const { error } = await doing({ kind });
      if (this.runDeed === deed) this.runDeed = error ? { ...deed, pending: false, error } : null;
      cx.notify();
      this.poll(cx);
    });
  }

  startCoordinator(cx) {
    if (this.starting) return;
    this.starting = true;
    cx.notify();
    const { run } = this.report;
    const { machine } = this;
    cx.spawn(async (cx) => {
      await startCoordinator(run, machine);
      this.starting = false;
      cx.notify();
    });
  }

  // The coordinator's terminal on this run, or null.
  coordinator() {
    return this.report?.v === 1 ? coordinatorTerm(this.report, terminals(), this.machine) : null;
  }

  // Where new work starts: the folder picked, else the focused pane's or its space's.
  place() {
    if (this.where) return this.where;
    const space = spaces().find((s) => s.id === this.space);
    const folder = focused()?.cwd || space?.folder || null;
    return folder ? { folder, machine: space?.machine ?? null } : null;
  }

  // The line at the bottom: words to the coordinator, or new work.
  say(cx) {
    const { saying } = this;
    const input = this.fields[saying];
    const words = input.value().trim();
    const to = saying === "work" ? this.place() : this.coordinator();
    if (!words || !to || this.said?.pending) return;
    this.said = { pending: true };
    cx.notify();
    cx.spawn(async (cx) => {
      const result = saying === "work"
        ? await startWork(words, to.folder, to.machine) : await deliver(hc, to, words);
      this.said = result.error ? { error: result.error } : { ok: saying === "work" ? "started" : "sent" };
      if (!result.error && input.value().trim() === words) input.set_value("");
      cx.notify();
    });
  }

  // ---- keys: arrows walk the graph, Enter opens the agent, Esc closes the inspector

  key(e, cx) {
    if (this.typing) {
      if (e.key !== "escape") return;
      this.typing.blur(); // Esc leaves the field, not the room
      this.keys.focus();
      return cx.stop_propagation();
    }
    const { control, platform, alt } = e.modifiers;
    if (control || platform || alt) return;
    if (this.menu?.open && this.openTab === "artifact" && this.menuKey(e.key, cx)) return cx.stop_propagation();
    const boxes = this.scene?.placed?.boxes;
    const done = () => cx.stop_propagation();
    if (["left", "right", "up", "down"].includes(e.key) && boxes) {
      const next = this.selected ? neighbour(boxes, this.selected, e.key) : Object.keys(boxes)[0];
      if (next) this.select(next, cx);
      return done();
    }
    const task = this.selected && this.report?.tasks.find((t) => t.id === this.selected);
    if (e.key === "enter" && task) {
      this.openShell(task);
      return done();
    }
    if (e.key === "escape" && this.selected) {
      if (this.deed?.asking) this.endDeed(cx);
      else this.select(null, cx);
      return done();
    }
    if (e.key === "f") {
      this.manual = null;
      this.redraw(cx);
      return done();
    }
    if (e.key === "/" || e.key === "n") {
      this.saying = e.key === "n" ? "work" : "coordinator";
      this.fields?.[this.saying].focus();
      cx.notify();
      return done();
    }
  }

  // The open dropdown's keys: the graph behind it takes none of these.
  menuKey(key, cx) {
    const { run } = this.report;
    const items = modelOptions(run.review_models, run.review_models_error).groups.flatMap((g) => g.items ?? [g]);
    if (key === "up" || key === "down") {
      this.menu.hi = (this.menu.hi + (key === "up" ? items.length - 1 : 1)) % items.length;
      cx.notify();
    } else if (key === "enter") this.pickModel(items[this.menu.hi].id, cx);
    else if (key === "escape") {
      this.openMenu(false, cx);
      this.keys.focus();
    } else return false;
    return true;
  }

  // ---- jumps: agents open in a modal over the control room, never by changing tab

  openShell(task) {
    if (!isLive(task.term, terminals())) return;
    openOverlay(shellModal(task.term, card(task).heading, true, this.around(task)));
  }

  // What can be done to a task, and read of it.
  around(task) {
    return taskContext(this.report, task, { terminals: terminals(), machine: this.machine });
  }

  // ---- motion

  // Every animation's length in ms, each 0 while Reduce Motion is on.
  motion() {
    return durations(this.reduceMotion);
  }

  // Rebuilds what is drawn, after a report or the passing of time.
  refresh(cx) {
    const now = Date.now();
    const finished = this.report?.run?.finished_at ?? null;
    const costs = finished || this.reduceMotion ? {} : costsAt(this.counts, now);
    const flags = finished ? {} : heldFlags(this.held, now);
    const g = this.report ? graph(this.report, { now, costs, ...flags }) : null;
    const placed = g?.nodes.length ? layout(g) : null;
    this.bounds = placed?.bounds ?? null;
    const paths = placed ? g.edges.map((edge) =>
      [edge, edgePath(placed.boxes[edge.from], placed.boxes[edge.to])]) : [];
    for (const node of placed ? g.nodes : []) {
      const verified = node.color === "teal" && node.task.merged && node.task.verified;
      const color = finished ? "slate" : verified ? "verified" : node.color;
      this.tints[node.id] = crossfade(this.tints[node.id], color);
    }
    this.scene = { g, placed, paths, finished };
    this.counting = Object.keys(costs).length > 0;
    this.ticking = Boolean(placed) && g.nodes.some((n) => n.task.status === "running");
    this.loadArtifact(cx);
    this.fade(cx); // a new report can move the tab
    if (this.expire) {
      this.expire = false;
      cx.timer.after(FLAG_MS, (cx) => this.refresh(cx));
    }
    if (this.slide) {
      this.slide = false;
      // A transition eases later changes only, so a new row is drawn clear once before it shows.
      cx.spawn(async (cx) => {
        await cx.sleep(50);
        this.entering = new Set();
        cx.notify();
      });
    }
    this.redraw(cx);
  }

  // The same drawing in a new view, after a pan, zoom or resize: the graph and layout stay.
  redraw(cx) {
    const view = this.view();
    const moving = view ? this.scene?.paths.filter(([edge]) => edge.animated) ?? [] : [];
    this.flow.set_props({
      view,
      edges: moving.map(([, { points, length }]) => ({ points, length })),
      still: this.reduceMotion,
    });
    this.flowing = this.reduceMotion ? 0 : moving.length;
    this.animate(cx);
    this.expireInspector(cx);
    cx.notify();
  }

  // Each second: the space, the running timers, and dashes that stopped while the tab was hidden.
  tick(cx) {
    if (this.watcher || this.part) return;
    this.follow(); // also while hidden, so a visit to another space drops the chosen run
    if (!this.onScreen()) return;
    if (this.ticking) return this.refresh(cx);
    // The Review button counts its review's time, and gives up on an ask after two minutes.
    const task = this.openTab === "artifact" ? this.selectedTask() : null;
    if (task && (task.review?.state === "running" || this.asked[this.taskKey(task.id)])) cx.notify();
    this.animate(cx);
  }

  animate(cx) {
    if (this.reduceMotion) {
      this.moving?.cancel();
      this.moving = null;
      return;
    }
    if (this.moving || !(this.flowing || this.counting) || !this.onScreen()) return;
    this.moving = cx.timer.every(FRAME, (cx) => this.step(cx));
  }

  // A count changes box text, so it rebuilds everything; dashes alone only their own view.
  step(cx) {
    if (this.onScreen()) {
      if (this.counting) return this.refresh(cx);
      if (this.flowing) return cx.notify(this.flow);
    }
    this.moving.cancel();
    this.moving = null;
  }

  // {fps: true}: the frame monitor on the canvas, and a sweep for ever that pans left and right while
  // zooming in and out, the way a drag or a pinch does. show_fps_monitor() fails in Herdr's window.
  measure(cx) {
    this.fps = true;
    let n = 0;
    cx.timer.every(16, (cx) => {
      if (!this.onScreen()) return;
      const out = Math.floor(n++ / 60) % 2; // a second or so each way
      const middle = { x: this.size.width / 2, y: this.size.height / 2 };
      this.move((view) => zoomAt({ ...view, x: view.x + (out ? -4 : 4) }, middle,
        out ? 1 / 1.02 : 1.02), cx);
    });
  }

  // ---- pan, zoom, fit

  view() {
    if (this.manual) return this.manual;
    return this.bounds && this.size ? fit(this.bounds, this.size) : null;
  }

  move(change, cx) {
    const view = this.view();
    if (!view) return;
    this.manual = change(view);
    this.redraw(cx);
  }

  // The point of a pointer event in the canvas's own px, else its middle.
  local(event) {
    if (event.local_position) return unzoom(event.local_position);
    return { x: (this.size?.width ?? 0) / 2, y: (this.size?.height ?? 0) / 2 };
  }

  wheel(e, cx) {
    if (e.modifiers.control || e.modifiers.platform) {
      const factor = Math.exp(Math.max(-60, Math.min(60, e.delta.y)) * 0.004);
      this.move((view) => zoomAt(view, this.local(e), factor), cx);
    } else {
      const d = unzoom(e.delta);
      this.move((view) => ({ ...view, x: view.x + d.x, y: view.y + d.y }), cx);
    }
  }

  dragged(e, cx) {
    if (!this.drag) return;
    if (e.pressed_button !== "left") { // released outside the window
      this.drag = null;
      return;
    }
    const at = unzoom(e.position);
    const { from, view } = this.drag;
    if (Math.hypot(at.x - from.x, at.y - from.y) > 3) this.panned = true;
    this.manual = { ...view, x: view.x + at.x - from.x, y: view.y + at.y - from.y };
    this.redraw(cx);
  }

  // ---- drawing: every length is a world length times the zoom, as a mod has no transform.

  frame(group, view, p) {
    const z = view.zoom;
    return block(view.x + group.x * z, view.y + group.y * z, group.w * z, group.h * z)
      .rounded(12 * z).border(1).border_dashed().border_color(p.groupBorder).bg(p.groupBg)
      .child(block(12 * z, 6 * z, (group.w - 24) * z, 15 * z)
        .child(line(group.label, 10.5, p.boxMuted, z)));
  }

  // An edge that is not moving.
  edge(edge, path, view, p) {
    const color = edge.dashed && edge.met && !this.scene.finished ? p.edgeMet : p.edge;
    return stroke(strokePoints(path, view), color, view.zoom, edge.dashed);
  }

  pill(edge, path, view, p) {
    const z = view.zoom;
    const { x, y } = path.pill;
    return block(view.x + (x - PILL.w / 2) * z, view.y + (y - PILL.h / 2) * z, PILL.w * z, PILL.h * z)
      .flex().items_center().justify_center().rounded(5 * z).bg(p.pillBg).border(1).border_color(p.pillBorder)
      .text_size(10.5 * z).line_height(`${14 * z}px`)
      .text_color(this.scene.finished ? p.boxMuted : p.pillText).child(edge.label);
  }

  // A task's attempts, one row each, under the box's three lines.
  trail(node, id, p, z) {
    const { spin } = this.motion();
    const color = (chip) => (this.scene.finished ? p.boxMuted : p.results[chip.result] ?? p.boxMuted);
    return v_flex().absolute().top(BOX.h * z).left(12 * z).right(12 * z)
      .children(node.chips.map((chip, i) => div().id(`${id}-chip-${i}`).flex().items_center()
        .gap(4 * z).h(CHIP.h * z).tooltip(chip.tip)
        .text_color(color(chip))
        .child(div().min_w(0).truncate().text_size(10 * z).line_height(`${CHIP.h * z}px`)
          .child(chip.text))
        .when(chip.running && !this.scene.finished, (el) => el.child(spinner(div().flex_none()
          .text_size(10 * z).line_height(`${CHIP.h * z}px`), spin)))));
  }

  // The PR's pill, beside the box's last line. Its press stays here: no pan, and no modal. Its border is the
  // Button's, so the focus ring takes no room.
  prPill({ label, url }, id, p, z) {
    const face = div().id(`${id}-pr-face`).px(5 * z).rounded(4 * z).text_size(10.5 * z).line_height(`${14 * z}px`)
      .text_color(this.scene.finished || !url ? p.boxMuted : p.pillText).child(label);
    const at = div().absolute().top((BOX.h - 22) * z).right(8 * z);
    const shape = (el) => el.flex().rounded(5 * z).bg(p.pillBg).border(1).border_color(p.pillBorder);
    if (!url) return at.child(shape(div()).child(face));
    const open = (_e, cx) => {
      cx.stop_propagation();
      openPr(url, cx);
    };
    const stay = (_e, cx) => cx.stop_propagation();
    return at.on_mouse_down("left", stay)
      .on_key_down((e, cx) => { if (e.key === "enter") cx.stop_propagation(); })
      .child(focusStyle(shape(Button.new(`${id}-pr`)), p).on_click(open)
        .child(face.cursor_pointer()
          .hover((s) => s.bg(blendOver(p.hover, p.pillBg)))
          .active((s) => s.bg(blendOver(p.pressed, p.pillBg)))
          .on_mouse_down("left", stay)
          .on_click(open)));
  }

  box(node, at, view, p) {
    const z = view.zoom;
    const fg = this.scene.finished ? p.boxMuted : p.boxFg;
    const dim = p.boxMuted;
    const id = `${this.report.run?.key}-${node.id}`;
    const tint = this.tints[node.id];
    const { status, spin } = this.motion();
    const whole = () => block(0, 0, at.w * z, at.h * z).rounded(10 * z);
    const base = p.status[tint.base];
    const over = p.status[tint.over];
    const inset = over.width * z;
    // The worker's own results, once it gave any, in place of the cost, which the attempts show too: a PR's
    // pill needs the rest of the line.
    const last = node.tally?.recorded ? `worker: ${node.tally.short}` : node.cost;
    const fading = (el, part) =>
      el.id(`${id}-${part}`).opacity(tint.top ? 1 : 0).transition("opacity", status);
    return block(view.x + at.x * z, view.y + at.y * z, at.w * z, at.h * z).id(id)
      .cursor_pointer().on_click((_e, cx) => {
        if (this.panned) return;
        if (this.selected === node.id) this.openShell(node.task); // a second click
        else this.select(node.id, cx);
      })
      .on_hover((over, cx) => {
        if (over) this.hover = node.id;
        else if (this.hover === node.id) this.hover = null;
        cx.notify();
      })
      .child(whole().border(base.width * z).border_color(base.border).bg(base.fill))
      // The new fill stops inside its border: GPUI paints a faded fill under the border too, which
      // darkens it half-way.
      .child(fading(block(inset, inset, at.w * z - 2 * inset, at.h * z - 2 * inset)
        .rounded(10 * z - inset).bg(over.fill), "fill"))
      .child(fading(whole().border(inset).border_color(over.border), "border"))
      .child(v_flex().relative().w_full().h(BOX.h * z).justify_center().px(12 * z)
        .child(line(node.heading, 12.5, fg, z).font_weight(600))
        .child(line(node.status, 11, dim, z))
        .when(last, (el) => el.child(line(last, 11, dim, z))))
      .when(this.selected === node.id, (el) => el.child(block(-4 * z, -4 * z, (at.w + 8) * z, (at.h + 8) * z)
        .rounded(13 * z).border(Math.max(1, 2 * z)).border_color(p.focusRing)))
      .when(node.task.status === "running", (el) => el.child(spinner(div().absolute()
        .top(8 * z).right(10 * z).text_size(12 * z).line_height(`${16 * z}px`)
        .text_color(p.status.cyan.text), spin)))
      .when(node.chips.length, (el) => el.child(this.trail(node, id, p, z)))
      .when(node.pill, (el) => el.child(this.prPill(node.pill, id, p, z)));
  }

  // The hovered task's title and purpose, under its box in the canvas's top half and over it in the
  // bottom half. Drawn at one size, so it reads at any zoom.
  hoverCard(g, placed, view, live) {
    const node = g.nodes.find((n) => n.id === this.hover);
    if (!node) return null;
    const t = theme();
    const at = placed.boxes[node.id];
    const z = view.zoom;
    const height = this.size?.height ?? 0;
    const top = view.y + at.y * z;
    const bottom = view.y + (at.y + at.h) * z;
    const below = (top + bottom) / 2 < height / 2;
    const left = Math.max(8, Math.min(view.x + at.x * z, (this.size?.width ?? CARD) - CARD - 8));
    const { heading, summary, note, criteria } = card(node.task, peekable(node.task, live).tip);
    const text = (size, color, value) => div().w_full().whitespace_normal().text_size(size)
      .line_height(`${size * 1.45}px`).text_color(color).child(value);
    return v_flex().absolute().left(left).w(CARD).gap(6).px(12).py(10).rounded(8)
      .bg(t.popover).border(1).border_color(t.border)
      .when(below, (el) => el.top(bottom + 8))
      .when(!below, (el) => el.bottom(height - top + 8))
      .child(text(13, t.foreground, heading).font_weight(600))
      .when(summary, (el) => el.child(text(12, t.foreground, summary)))
      .when(criteria, (el) => el.child(text(11, t.muted, criteria)))
      .when(note, (el) => el.child(text(11, t.muted, note)));
  }

  notice(g) {
    if (g?.unsupported) return "Update herdr-spec-kit";
    if (g && !g.nodes.length) return "No tasks yet";
    return this.message ?? (g ? null : "Loading…");
  }

  // A one-line field as drawn, its border the focus ring.
  inputBox(input) {
    const t = theme();
    const p = colors();
    return focusStyle(Input.new(input), p).flex_1().min_w(0).px(8).py(3).rounded(RADIUS_MD).border(1)
      .border_color(this.typing === input ? p.focusRing : t.input).bg(t.background).text_color(t.foreground);
  }

  // The run's title and progress, and what can be done to the whole of it.
  header() {
    const t = theme();
    const p = colors();
    const report = this.report?.v === 1 ? this.report : null;
    const run = report?.run;
    const finished = run?.finished_at;
    const term = this.coordinator();
    const spec = specDocs(report);
    const deed = this.runDeed;
    const docked = panes().some((p) => p.terminal === term);
    const ask = (kind, label, tooltip, confirm, variant) =>
      button(kind, label, tooltip, (_e, cx) => this.runAction(kind, label, confirm, cx), Boolean(deed?.pending),
        variant);
    const controls = () => {
      if (deed?.asking) {
        return [
          div().text_color(t.muted).child("End every agent of this run?"),
          ask(deed.kind, `Confirm ${deed.label.toLowerCase()}`, null, true, "primary"),
          button("run-cancel", "Cancel", null, (_e, cx) => { this.runDeed = null; cx.notify(); }, false, "quiet"),
        ];
      }
      if (finished || !can(report, "pause")) return [];
      return [
        ...(run.paused ? [] : [ask("pause", "Pause", "Start nothing new; live agents go on", false)]),
        ask("stoprun", "Stop run", "Pause, and end every agent of this run", true),
      ];
    };
    return div().flex().flex_none().flex_wrap().items_center().gap(8).w_full().px(12).py(6)
      .border_b(1).border_color(t.border).text_size(12)
      .child(iconButton("rail-toggle", ICONS.menu, "Show or hide the runs",
        (_e, cx) => this.moveRail(() => { this.railOpen = !this.railShown(); }, cx)))
      .when(run, (el) => el
        .child(div().font_weight(600).text_color(t.foreground).child(run.title || run.key))
        .child(div().text_color(t.muted).child(progress(report)))
        .when(run.paused, (x) => x.child(div().text_color(p.status.amber.text).child("paused"))))
      .when(finished, (el) => el.child(div().text_color(t.muted)
        .child(`finished ${timeAgo(finished, Date.now())}`)))
      .when(term, (el) => el.child(button("coordinator", "Coordinator shell", "Talk to the run's coordinator",
        () => openOverlay(shellModal(term, "Coordinator", !docked)))))
      .when(run && !term && !finished && can(report, "coordinator"), (el) => el.child(button("start",
        this.starting ? "Starting…" : "Start coordinator", "No coordinator is running: nothing moves this run on",
        (_e, cx) => this.startCoordinator(cx), this.starting, deed?.asking ? "secondary" : "primary")))
      .when(spec.length, (el) => el.child(button("spec", "Spec", "Read the run's spec",
        () => openOverlay(readerModal("Spec", spec, spec[0], this.machine)))))
      .children(run ? controls() : [])
      .when(deed?.pending, (el) => el.child(div().text_color(t.muted).child("working…")))
      .when(deed?.error, (el) => el.child(div().text_color(p.status.red.text).child(`Failed: ${deed.error}`)))
      .child(div().flex_1())
      .when(this.overlay, (el) => el
        .child(button("as-tab", "Open as tab", "Keep the control room in a tab of its own", () => {
          closeOverlay(this.overlay);
          command("tab.new", { name: "Control room", mod: MOD, props: this.chosen ? { tasks_file: this.chosen } : {} });
        }))
        .child(iconButton("close", ICONS.close, "Close (Esc)", () => closeOverlay(this.overlay))));
  }

  railShown() {
    return this.railOpen ?? this.width >= WIDE;
  }

  // Makes `change`, to railOpen or the width, and keeps the rail drawn while it slides shut.
  moveRail(change, cx) {
    const was = this.railShown();
    this.railSnap = !this.width;
    change();
    const shown = this.railShown();
    if (was !== shown) {
      this.railLeaving?.cancel();
      this.railLeaving = null;
      const ms = this.motion().pane;
      if (!shown && ms) {
        this.railLeaving = cx.timer.after(ms, (cx) => {
          this.railLeaving = null;
          cx.notify();
        });
      }
    }
    cx.notify();
  }

  // The inspector's clip: open on `node`, else shutting on the one kept.
  inspectorSlot(node, ms) {
    const { leaving } = this;
    const content = node ? inspector(this, node, terminals())
      : leaving ? inspector(leaving.view, leaving.node, terminals()) : null;
    return slot("inspector-slot", node ? INSPECTOR : 0, ms, content)
      // Presses on a closing inspector go nowhere: it is no longer the room's.
      .when(!node && leaving, (el) => el.child(div().absolute().top(0).left(0).size_full()
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())));
  }

  // The line that talks to the coordinator, or starts new work.
  sayBar() {
    if (!this.fields) return null;
    const t = theme();
    const { saying, said } = this;
    const work = saying === "work";
    const to = work ? this.place() : this.coordinator();
    const mode = (kind, label, tooltip) => tab(`say-${kind}`, label, saying === kind, (_e, cx) => {
      this.saying = kind;
      this.said = null;
      this.fields[kind].focus();
      cx.notify();
    }, { tooltip });
    return div().flex().flex_none().items_center().gap(8).w_full().px(12).py(6).text_size(12)
      .border_t(1).border_color(t.border)
      .child(mode("coordinator", "Coordinator", "Talk to the run's coordinator ( / )"))
      .child(mode("work", "New work", "Start an interview, then a spec, for something new ( n )"))
      .child(this.inputBox(this.fields[saying]))
      .when(work, (el) => el.child(button("where", to ? to.folder.split("/").at(-1) || "/" : "Pick a folder",
        to ? `Starts in ${to.machine ? `${to.machine}: ` : ""}${to.folder}. Click for another folder.` : null,
        (_e, cx) => this.pick(cx))))
      .when(!work && !to, (el) => el.child(div().flex_none().text_color(t.muted).child("no coordinator running")))
      .when(said?.pending, (el) => el.child(div().flex_none().text_color(t.muted).child("sending…")))
      .when(said?.ok, (el) => el.child(div().flex_none().text_color(t.muted).child(said.ok)))
      .when(said?.error, (el) => el.child(div().max_w(360).truncate().text_color(colors().status.red.text)
        .child(said.error)))
      .child(button("say", work ? "Start" : "Send", null, (_e, cx) => this.say(cx), !to || Boolean(said?.pending),
        "primary"));
  }

  pick(cx) {
    cx.spawn(async (cx) => {
      const folder = await pickFolder({ prompt: "Start here" });
      if (folder) this.where = { folder, machine: null };
      cx.notify();
    });
  }

  // A row's text that selects its task: a Button, for the focus ring and the keys, around a face that
  // takes the mouse.
  link(id, value, color, onClick, p) {
    const stay = (_e, cx) => cx.stop_propagation();
    const face = div().id(`${id}-face`).w_full().min_w(0).truncate().rounded(RADIUS_SM - 1).text_color(color)
      .cursor_pointer().tooltip(value).child(value)
      .hover((s) => s.bg(p.hover)).active((s) => s.bg(p.pressed))
      .on_mouse_down("left", stay)
      .on_click((e, cx) => {
        cx.stop_propagation();
        onClick(e, cx);
      });
    // Enter follows the link, and must not reach the room, where it opens the shell.
    return div().flex_1().min_w(0)
      .on_key_down((e, cx) => { if (e.key === "enter") cx.stop_propagation(); })
      .child(focusStyle(Button.new(id), p).flex().w_full().rounded(RADIUS_SM).border(1)
        .border_color(`${p.focusRing.slice(0, 7)}00`).on_click(onClick).child(face));
  }

  // One row of the needs-you bar, with its confirm or answer line under it when open. Its one primary button
  // is its own, or the confirming one while it asks.
  needRow(row) {
    const t = theme();
    const p = colors();
    const { sent, key } = row;
    const open = this.open?.key === key && !row.disabled ? this.open : null;
    const note = sent?.pending ? (row.direct ? "working…" : "sending…")
      : sent?.at ? `${row.direct ? "done" : "sent"} ${new Date(sent.at).toTimeString().slice(0, 5)}`
        + (sent.unfollowed ? `: ${UNFOLLOWED}` : "") : null;
    const line = () => div().flex().items_center().gap(8).w_full();
    const cancel = () => button(`cancel-${key}`, "Cancel", null,
      (_e, cx) => { this.closeRow(); cx.notify(); }, false, "quiet");
    const go = (label, kind, variant = "primary") => button(`go-${key}-${kind}`, label, null,
      (_e, cx) => this.send(key, cx, kind), false, variant);
    const asks = row.direct ? (row.kind === "gate" ? "Did it pass?" : `Merge PR #${row.pr_number}?`)
      : `Send "${sentence(row)}"?`;
    const task = row.kind === "merge" ? this.report.tasks.find((x) => x.id === row.task) : null;
    const warning = task ? mergeWarning(task, this.unsentCount(task)) : null;
    return v_flex().w_full().gap(4).py(3)
      .child(line()
        .child(row.task
          ? this.link(`text-${key}`, row.text, sent?.at ? t.muted : t.foreground,
            (_e, cx) => this.select(row.task, cx), p)
          : div().flex_1().min_w(0).truncate().text_color(sent?.at ? t.muted : t.foreground).child(row.text))
        .when(note, (el) => el.child(div().flex_none().text_color(t.muted).child(note)))
        .child(button(`need-${key}`, row.button, row.tooltip, (_e, cx) => this.press(row, cx), row.disabled,
          open ? "secondary" : "primary")))
      .when(sent?.error, (el) => el.child(div().w_full().text_color(p.status.red.text)
        .child(`${row.direct ? "Failed" : "Not sent"}: ${sent.error}`)))
      .when(open && warning, (el) => el.child(div().w_full().whitespace_normal().text_color(t.blocked)
        .child(warning)))
      .when(open && !open.input, (el) => el.child(line().justify_end()
        .child(div().min_w(0).truncate().text_color(t.muted).child([row.note, asks].filter(Boolean).join(" · ")))
        .child(cancel())
        .children(row.kind === "gate" ? [go("Failed", "failed", "secondary"), go("Passed", "passed")]
          : [go("Confirm merge")])))
      .when(open?.input, (el) => el.child(line()
        .on_key_down((e, cx) => {
          if (e.key !== "escape") return;
          this.closeRow();
          cx.notify();
          cx.stop_propagation();
        })
        .child(this.inputBox(open.input))
        .child(cancel())
        .child(go("Send"))));
  }

  // A review's card in the needs-you bar.
  cardRow(card) {
    const t = theme();
    const p = colors();
    const key = this.taskKey(card.task);
    const state = this.closing[`${key}|${card.n}`];
    const busy = Boolean(state?.pending || state?.done);
    const press = {
      Open: (cx) => this.openReview(this.report.tasks.find((x) => x.id === card.task), null, cx),
      Dismiss: (cx) => this.dismiss(card, cx),
      "Show agent": () => {
        const task = this.report.tasks.find((x) => x.id === card.task);
        openOverlay(shellModal(card.term, card.text, true, task && this.around(task)));
      },
    };
    return v_flex().w_full().gap(4).py(3)
      .child(div().flex().items_center().gap(8).w_full()
        .child(this.link(`${card.kind}-${card.task}`, card.text, t.foreground,
          (_e, cx) => this.select(card.task, cx), p))
        // Dismiss is never the primary one; a failed review has no other, so no primary.
        .children(card.buttons.map((label) => button(`${card.kind}-${card.task}-${label}`, label, null,
          (_e, cx) => press[label](cx), label === "Dismiss" && busy,
          label === "Dismiss" ? "secondary" : "primary"))))
      .when(state?.error, (el) => el.child(div().w_full().text_color(p.status.red.text)
        .child(`Failed: ${state.error}`)));
  }

  needsBar(rows, cards) {
    if (!rows.length && !cards.length) return null;
    const t = theme();
    return v_flex().id("needs-you").w_full().flex_none().max_h(220).overflow_y_scroll()
      .px(12).py(3).border_b(1).border_color(t.border).text_size(12)
      .children(rows.map((row) => this.needRow(row)))
      .children(cards.map((card) => this.cardRow(card)));
  }

  // The run's events, newest first, under the graph.
  tickerBar() {
    if (this.report?.v !== 1 || !this.events.length) return null;
    const t = theme();
    const { ticker: ms } = this.motion();
    return v_flex().id("ticker").w_full().flex_none().max_h(96).overflow_y_scroll()
      .px(12).py(3).border_t(1).border_color(t.border).text_size(11)
      .children(this.events.map((row) => div().id(`event-${row.key}`).flex().flex_none().items_center()
        .gap(8).w_full().h(18)
        .opacity(this.entering.has(row.key) ? 0 : 1).transition("opacity", ms)
        .child(div().flex_none().w(52).text_color(t.muted).child(row.time)) // Geist's digits differ in width
        .child(div().flex_none().w(36).font_family(this.codeFont).text_color(t.muted).child(row.task))
        .child(div().flex_1().min_w(0).truncate().text_color(t.foreground).child(row.text))));
  }

  // A toast clicked while the dialog is open.
  takeGoto(cx) {
    const id = this.overlay && !checking() ? shared(GOTO) : null;
    if (!id) return;
    cx.spawn(async (cx) => {
      await cx.sleep(0); // not while drawing
      if (shared(GOTO) !== id) return;
      setShared(GOTO, null);
      this.choose(id, cx);
    });
  }

  // Herdr's live data redraws the tab, so a change of space or of its terminals shows here.
  watchSpace(cx) {
    if (this.runs == null || this.retargeting) return;
    this.follow();
    if (this.target() === this.file) return;
    this.retargeting = true;
    cx.spawn(async (cx) => {
      await cx.sleep(0); // not while drawing
      this.retargeting = false;
      this.retarget(cx);
    });
  }

  render(cx) {
    this.codeFont = codeFont(settings(), this.installed); // Herdr's font may have changed
    this.fadeMs = this.motion().fade;
    if (this.part?.bar) return shellBar(this);
    if (this.screen) return screenView(this, cx);
    if (this.part) return reader(this);
    if (this.watcher) return div();
    this.takeGoto(cx);
    this.watchSpace(cx);
    const { rows } = this.needs();
    const bar = this.needsBar(rows, reviewCards(this.report, terminals()));
    const events = this.tickerBar();
    const say = this.sayBar();
    const node = this.selected && this.scene?.g?.nodes.find((n) => n.id === this.selected);
    const ms = this.motion().pane;
    const railShown = this.railShown();
    return v_flex().id("room").size_full().bg(theme().background).font_family(UI_FONT)
      .track_focus(this.keys).on_key_down((e, cx) => this.key(e, cx))
      .on_size_change((size, cx) => this.moveRail(() => { this.width = unzoom({ x: size.width, y: 0 }).x; }, cx))
      .child(this.header())
      .child(div().flex().flex_1().w_full().min_h(0)
        // Held to its right edge, so that it slides rather than wipes.
        .child(slot("rail-slot", railShown ? RAIL : 0, this.railSnap ? 0 : ms,
          railShown || this.railLeaving ? rail(this) : null).justify_end())
        .child(v_flex().flex_1().h_full().min_w(0).min_h(0)
          .when(bar, (el) => el.child(bar))
          .child(div().flex_1().w_full().min_h(0).child(this.canvas()))
          .when(events, (el) => el.child(events)))
        .child(this.inspectorSlot(node, ms)))
      .when(say, (el) => el.child(say));
  }

  canvas() {
    const t = theme();
    const p = colors(); // once for the whole drawing: each call keys the theme again
    const { g = null, placed = null, paths = [] } = this.scene ?? {};
    const view = this.view();
    const notice = this.notice(g);
    const live = terminals();
    return div().id("canvas").relative().size_full().overflow_hidden()
      .on_size_change((size, cx) => {
        const s = unzoom({ x: size.width, y: size.height });
        this.size = { width: s.x, height: s.y };
        this.redraw(cx);
      })
      .on_mouse_down("left", (e) => {
        this.panned = false;
        if (!this.typing) this.keys.focus();
        else this.typing.blur();
        const from = unzoom(e.position);
        const start = this.view();
        if (start) this.drag = { from, view: start };
      })
      .on_window_mouse_move((e, cx) => this.dragged(e, cx))
      .on_window_mouse_up("left", () => { this.drag = null; })
      .on_scroll_wheel((e, cx) => this.wheel(e, cx))
      .on_pinch((e, cx) => this.move((view) => zoomAt(view, this.local(e), 1 + e.delta), cx))
      // Edges first, so a box hides any edge that passes behind it.
      .when(placed && view, (el) => el
        .children(placed.groups.map((group) => this.frame(group, view, p)))
        .children(paths.filter(([edge]) => !edge.animated)
          .map(([edge, path]) => this.edge(edge, path, view, p)))
        .child(div().absolute().left(0).top(0).size_full().child(this.flow))
        .children(g.nodes.map((node) => this.box(node, placed.boxes[node.id], view, p)))
        .children(paths.filter(([edge]) => edge.dashed)
          .map(([edge, path]) => this.pill(edge, path, view, p))))
      .when(placed && view && this.hover, (el) => el.child(this.hoverCard(g, placed, view, live)))
      // Over the graph when there is one (a failed read keeps the last drawing), else in the middle.
      .when(notice, (el) => el.child(div().absolute().left(12).bottom(12).right(12)
        .when(!placed, (x) => x.top(12).flex().items_center().justify_center())
        .text_size(13).text_color(t.muted).child(notice)))
      .when(this.fps, (el) => el.child(fps_monitor().frame_budget(16.7).anchor("top_left")))
      // The wrapper stops the press too: a button's border is outside its face.
      .when(placed, (el) => el.child(div().absolute().top(12).right(12).text_size(12)
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .child(button("fit", "Fit", null, (_e, cx) => { this.manual = null; this.redraw(cx); }))));
  }
}
