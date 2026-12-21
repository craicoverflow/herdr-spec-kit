// The control room: one herdr-spec-kit run as a dependency graph, in a near full-screen dialog (or a
// Herdr tab). It reads through `hsk runs` and `hsk report` on every connected machine. Retry, Stop, Escalate and
// Resume run `hsk` on the run's machine; Merge, Fix and Answer, which need judgment, type one fixed sentence into
// the coordinator's terminal. A click on a task opens its agent's shell in a modal (else
// what is known of the task), and the header opens the coordinator's, so the selected tab never
// changes. `hsk mod install` links this folder into Herdr. Opening it also starts
// the watcher (watcher.js), which toasts what needs you while it is closed.
//
// Along the bottom, a ticker lists the run's last events.
//
// It shows the focused space's run. The header switches to another live run, until focus moves to
// another space.
//
// Props: {bar}, {detail} and {reader} are the parts of its modals (modal.js, reader.js). {watch: true} is the watcher.
// {tasks_file} starts on that run, as if chosen in the header. {fixture, fixture_prev?} draws a
// report from a JSON file instead (screenshots). {fps: true} shows the frame monitor and keeps
// panning, to measure the frame budget.

import { View, div, PathBuilder } from "gpui-kit";
import { v_flex, InputState, Input } from "gpui-base";
import { fps_monitor } from "gpui-fps";
import {
  hc, readTextFile, window as appWindow, checking, theme, settings, fonts, panes, focused,
  spaces, terminals, props, shared, setShared, openOverlay, closeOverlay,
} from "herdr";
import {
  MOD, graph, diff, matchRun, others, timeAgo, tabShown, hold, heldFlags, recount, costsAt, crossfade,
  FLAG_MS, needsRows, rowKey, pruneSent, sentence, deliver, perform, peekable, ticker, localReport, card,
  isLive, shellModal, taskModal, taskContext, specDocs, readerModal, UNFOLLOWED,
} from "./model.js";
import { layout, BOX, CHIP, fit, zoomAt } from "./layout.js";
import { edgePath, strokePoints, dashPhase, DASH, PILL } from "./edges.js";
import { act, ask, listRuns } from "./kit.js";
import { startWatcher, watch, GOTO } from "./watcher.js";
import { shellBar, taskDetail, focusShell, openPr } from "./modal.js";
import { openDoc, reader } from "./reader.js";

const EVERY = 2000;
const NO_RUN = "No herdr-spec-kit run here.";
const CARD = 340; // a hover card's width
const FRAME = 33; // moving dashes and counts, about 30 fps
const EASE = 300; // a box's change of colour
const SPIN = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];

// The graph in site/index.html. Boxes are dark cards in any theme.
const SITE = {
  box: "#070a11", panel: "#0f1624", line: "#25344f", edge: "#374d73", fg: "#f4f7fb", dim: "#94a7c2",
  teal: "#2dd4bf", sky: "#7dd3fc", group: "#fbbf240a",
};
// A box's [border, fill, border width]: the site's status tints, already blended onto SITE.box.
const STATUS = {
  teal: [SITE.teal, "#0a1c21", 1.6],
  verified: [SITE.teal, "#0d282b", 2.2],
  cyan: [SITE.sky, "#121c26", 1.6],
  dim: [SITE.dim, "#11151d", 1.6],
  amber: ["#fbbf24", "#1f1c13", 1.6],
  red: ["#fb7185", "#22151e", 1.6],
  slate: [SITE.edge, SITE.box, 1.6],
};
// An attempt chip's text, by its result; any other is dim.
const RESULT = { pass: SITE.teal, fail: "#fb7185", timeout: "#fb7185", exit: "#fb7185", running: SITE.sky };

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
    const { view, edges } = this.scene;
    const phase = dashPhase(Date.now());
    return div().absolute().left(0).top(0).size_full().children(edges.map((edge) =>
      stroke(strokePoints(edge, view, phase), edge.color, view.zoom, true)));
  }
}

export default class ControlRoom extends View {
  init(_props, cx) {
    // A tab's props come from props(), not from init's argument.
    const given = props() ?? {};
    this.part = given.bar || given.detail || given.reader ? given : null; // a modal's part
    if (this.part) {
      this.confirm = null; // the task action asking to be confirmed
      this.sent = null; // the one sent: {pending} | {at} | {error}
      if (checking()) return;
      if (given.bar) focusShell(given.bar, cx);
      if (given.reader) openDoc(this, given.reader.open, cx);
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
    this.font = fonts().includes("IBM Plex Mono") ? "IBM Plex Mono" : settings().font_family;
    this.runs = null; // `hsk runs`, once read
    this.space = undefined; // the focused space's id
    this.chosen = given.tasks_file ?? (this.overlay && shared(GOTO)) ?? null; // picked over the space's run
    this.file = undefined; // the id of the run shown; null for none
    this.reading = false;
    this.retargeting = false;
    this.flow = cx.new(Flow);
    if (checking()) return;
    if (this.overlay) setShared(GOTO, null);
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
    this.close();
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
    if (!same) {
      this.manual = null;
      this.forget();
    } else {
      const now = Date.now();
      const flags = diff(this.report, report);
      this.held = hold(this.held, flags, now);
      this.counts = recount(this.counts, this.report, report, now);
      this.expire = flags.unlocked.length + flags.lit.length > 0;
    }
    this.report = report;
    this.message = null;
    if (report.v !== 1) return;
    const had = new Set(this.events.map((row) => row.key));
    this.events = ticker(report.events);
    // A run's first report is all old news: only later lines fade in.
    this.entering = new Set(same ? this.events.filter((row) => !had.has(row.key)).map((row) => row.key) : []);
    this.slide = this.entering.size > 0;
    this.sent = pruneSent(this.sent, this.file, report.needs_you);
    const listed = report.needs_you.map((item) => rowKey(this.file, item));
    if (this.open && !listed.includes(this.open.key)) this.close();
  }

  // ---- needs you

  needs() {
    return needsRows(this.report, { terminals: terminals(), sent: this.sent, file: this.file });
  }

  // Also Herdr's cleanup call when a modal goes: the reader's code view holds memory until released.
  close() {
    this.open?.input?.release();
    this.open = null;
    this.code?.release();
    this.code = null;
  }

  // A button's press: Merge and Answer ask first.
  press(row, cx) {
    if (row.kind === "show") {
      const task = this.report.tasks.find((t) => t.id === row.task);
      return openOverlay(shellModal(row.term, row.text, true, task && this.around(task)));
    }
    if (row.kind !== "merge" && row.kind !== "answer") return this.send(row.key, cx);
    this.close();
    this.open = { key: row.key };
    if (row.kind === "answer") {
      // A failed send's words come back to try again.
      const input = InputState.new(
        { placeholder: `Answer for ${row.task}`, value: row.sent?.draft ?? "" });
      input.on("submit", (_e, cx) => this.send(row.key, cx));
      input.focus();
      this.open.input = input;
    }
    cx.notify();
  }

  // Does what the row's button says, if the row still allows it: its hsk command, else its sentence typed
  // into the coordinator's terminal.
  send(key, cx) {
    const { live, rows } = this.needs();
    const row = rows.find((r) => r.key === key);
    if (!row || row.disabled) return;
    const term = this.report.run.coordinator?.term;
    const tell = live ? (text) => deliver(hc, term, text) : null;
    if (row.direct) {
      const { machine } = this;
      const tasksFile = this.report.run.tasks_file;
      this.close();
      this.sent[key] = { pending: true };
      cx.notify();
      cx.spawn(async (cx) => {
        this.sent[key] = await perform((args) => act(machine, args), row, { tasksFile, tell });
        cx.notify();
      });
      return;
    }
    const draft = this.open?.key === key ? this.open.input?.value() : undefined;
    const text = sentence(row, draft);
    if (text == null) return;
    this.close();
    this.sent[key] = { pending: true };
    cx.notify();
    cx.spawn(async (cx) => {
      const result = await tell(text);
      this.sent[key] = result.error ? { ...result, draft } : result;
      cx.notify();
    });
  }

  // ---- jumps: agents open in a modal over the control room, never by changing tab

  // What a task's modal can do and read.
  around(task) {
    return taskContext(this.report, task, { terminals: terminals(), machine: this.machine });
  }

  // ---- motion

  // Rebuilds what is drawn, after a report or the passing of time.
  refresh(cx) {
    const now = Date.now();
    const finished = this.report?.run?.finished_at ?? null;
    const costs = finished ? {} : costsAt(this.counts, now);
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
      edges: moving.map(([, { points, length }]) => ({ points, length, color: SITE.teal })),
    });
    this.flowing = moving.length;
    this.animate(cx);
    cx.notify();
  }

  // Each second: the space, the running timers, and dashes that stopped while the tab was hidden.
  tick(cx) {
    if (this.watcher || this.part) return;
    this.follow(); // also while hidden, so a visit to another space drops the chosen run
    if (!this.onScreen()) return;
    if (this.ticking) this.refresh(cx);
    else this.animate(cx);
  }

  animate(cx) {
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

  frame(group, view) {
    const z = view.zoom;
    return block(view.x + group.x * z, view.y + group.y * z, group.w * z, group.h * z)
      .rounded(12 * z).border(1).border_dashed().border_color(SITE.line).bg(SITE.group)
      .child(block(12 * z, 6 * z, (group.w - 24) * z, 15 * z)
        .child(line(group.label, 10.5, theme().muted, z)));
  }

  // An edge that is not moving.
  edge(edge, path, view) {
    const color = edge.dashed && edge.met && !this.scene.finished ? SITE.sky : SITE.edge;
    return stroke(strokePoints(path, view), color, view.zoom, edge.dashed);
  }

  pill(edge, path, view) {
    const z = view.zoom;
    const { x, y } = path.pill;
    return block(view.x + (x - PILL.w / 2) * z, view.y + (y - PILL.h / 2) * z, PILL.w * z, PILL.h * z)
      .flex().items_center().justify_center().rounded(5 * z).bg(SITE.panel).border(1).border_color(SITE.line)
      .text_size(10.5 * z).line_height(`${14 * z}px`)
      .text_color(this.scene.finished ? SITE.dim : SITE.sky).child(edge.label);
  }

  // A task's attempts, one row each, under the box's three lines.
  trail(node, id, dim, z) {
    return v_flex().absolute().top(BOX.h * z).left(12 * z).right(12 * z)
      .children(node.chips.map((chip, i) => div().id(`${id}-chip-${i}`).flex().items_center()
        .gap(4 * z).h(CHIP.h * z).tooltip(chip.tip)
        .text_color(this.scene.finished ? dim : RESULT[chip.result] ?? dim)
        .child(div().min_w(0).truncate().text_size(10 * z).line_height(`${CHIP.h * z}px`)
          .child(chip.text))
        .when(chip.running && !this.scene.finished, (el) => el.child(div().flex_none()
          .text_size(10 * z).line_height(`${CHIP.h * z}px`).frames(SPIN, 90)))));
  }

  // The PR's pill, beside the box's last line. Its press stays here: no pan, and no modal.
  prPill({ label, url }, z) {
    return div().id("pr").absolute().top((BOX.h - 22) * z).right(8 * z).px(5 * z).rounded(5 * z)
      .bg(SITE.panel).border(1).border_color(SITE.line).text_size(10.5 * z).line_height(`${14 * z}px`)
      .text_color(this.scene.finished ? SITE.dim : SITE.sky).child(label)
      .when(url, (el) => el.cursor_pointer()
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { cx.stop_propagation(); openPr(url, cx); }));
  }

  box(node, at, view, live) {
    const z = view.zoom;
    const t = theme();
    const dark = settings().dark !== false;
    const fg = this.scene.finished ? SITE.dim : dark ? t.foreground : SITE.fg;
    const dim = dark ? t.muted : SITE.dim;
    const id = `${this.report.run?.key}-${node.id}`;
    const tint = this.tints[node.id];
    const whole = () => block(0, 0, at.w * z, at.h * z).rounded(10 * z);
    const [border, fill, width] = STATUS[tint.base];
    const [overBorder, overFill, overWidth] = STATUS[tint.over];
    const inset = overWidth * z;
    const fading = (el, part) =>
      el.id(`${id}-${part}`).opacity(tint.top ? 1 : 0).transition("opacity", EASE);
    return block(view.x + at.x * z, view.y + at.y * z, at.w * z, at.h * z).id(id)
      .cursor_pointer().on_click(() => { if (!this.panned) openOverlay(taskModal(node, live, this.around(node.task))); })
      .on_hover((over, cx) => {
        if (over) this.hover = node.id;
        else if (this.hover === node.id) this.hover = null;
        cx.notify();
      })
      .child(whole().border(width * z).border_color(border).bg(fill))
      // The new fill stops inside its border: GPUI paints a faded fill under the border too, which
      // darkens it half-way.
      .child(fading(block(inset, inset, at.w * z - 2 * inset, at.h * z - 2 * inset)
        .rounded(10 * z - inset).bg(overFill), "fill"))
      .child(fading(whole().border(inset).border_color(overBorder), "border"))
      .child(v_flex().relative().w_full().h(BOX.h * z).justify_center().px(12 * z)
        .child(line(node.heading, 12.5, fg, z).font_weight(600))
        .child(line(node.status, 11, dim, z))
        .when(node.cost, (el) => el.child(line(node.cost, 11, dim, z))))
      .when(node.task.status === "running", (el) => el.child(div().absolute()
        .top(8 * z).right(10 * z).text_size(12 * z).line_height(`${16 * z}px`)
        .text_color(SITE.sky).frames(SPIN, 90)))
      .when(node.chips.length, (el) => el.child(this.trail(node, id, dim, z)))
      .when(node.pill, (el) => el.child(this.prPill(node.pill, z)));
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
    const { heading, summary, note } = card(node.task, peekable(node.task, live).tip);
    const text = (size, color, value) => div().w_full().whitespace_normal().text_size(size)
      .line_height(`${size * 1.45}px`).text_color(color).child(value);
    return v_flex().absolute().left(left).w(CARD).gap(6).px(12).py(10).rounded(8)
      .bg(t.popover).border(1).border_color(t.border)
      .when(below, (el) => el.top(bottom + 8))
      .when(!below, (el) => el.bottom(height - top + 8))
      .child(text(13, t.foreground, heading).font_weight(600))
      .when(summary, (el) => el.child(text(12, t.foreground, summary)))
      .when(note, (el) => el.child(text(11, t.muted, note)));
  }

  notice(g) {
    if (g?.unsupported) return "Update herdr-spec-kit";
    if (g && !g.nodes.length) return "No tasks yet";
    return this.message ?? (g ? null : "Loading…");
  }

  // The run's title, whether its coordinator listens, and the other live runs, each a chip to show
  // it, with what it needs of the person.
  header(live) {
    const t = theme();
    const { finished } = this.scene ?? {};
    const rest = others(this.runs ?? [], this.file);
    const deaf = this.report?.v === 1 && !live;
    const term = this.report?.run?.coordinator?.term;
    const coordinator = isLive(term, terminals()) ? term : null;
    const spec = specDocs(this.report);
    if (!finished && !rest.length && !deaf && !coordinator && !spec.length && !this.overlay) return null;
    return div().flex().flex_wrap().items_center().gap(8).w_full().px(12).py(6)
      .border_b(1).border_color(t.border).text_size(12)
      .when(this.report?.run, (el) => el.child(div().font_weight(600).text_color(t.foreground)
        .child(this.report.run.title || this.report.run.key)))
      .when(finished, (el) => el.child(div().text_color(t.muted)
        .child(`finished ${timeAgo(finished, Date.now())}`)))
      .when(deaf, (el) => el.child(div().px(8).py(2).rounded(6).bg(STATUS.amber[0])
        .text_color(SITE.box).font_weight(600).child("coordinator not running")))
      .when(coordinator, (el) => el.child(this.button("coordinator", "Coordinator shell", false,
        "Talk to the run's coordinator", () => openOverlay(shellModal(coordinator, "Coordinator")))))
      .when(spec.length, (el) => el.child(this.button("spec", "Spec", false, "Read the run's spec",
        () => openOverlay(readerModal("Spec", spec, spec[0], this.machine)))))
      .child(div().ml_auto().text_color(t.muted).child(rest.length ? "Other runs" : ""))
      .children(rest.map((run) => div().id(`run-${run.id}`).flex().items_center().gap(6)
        .px(8).py(2).rounded(6).bg(t.surface).border(1).border_color(t.border).cursor_pointer()
        .text_color(t.foreground).child(run.label)
        .when(run.needs_you > 0, (el) => el.child(div().px(5).rounded(8).bg(STATUS.amber[0])
          .text_color(SITE.box).font_weight(600).child(String(run.needs_you))))
        .on_click((_e, cx) => this.choose(run.id, cx))))
      .when(this.overlay, (el) => el.child(this.button("close", "✕", false, "Close (Esc)",
        () => closeOverlay(this.overlay))));
  }

  button(id, label, off, tooltip, onClick) {
    const t = theme();
    const button = div().id(id).px(10).py(3).rounded(6).bg(t.surface).border(1)
      .border_color(t.border).text_color(off ? t.dim : t.foreground).disabled(off).child(label)
      .when(!off, (el) => el.cursor_pointer().on_click(onClick));
    // The tooltip sits on a wrapper, so a disabled button cannot swallow the hover.
    return div().flex_none().when(tooltip, (el) => el.tooltip(tooltip)).child(button);
  }

  // One row of the needs-you bar, with its confirm or answer line under it when open.
  needRow(row) {
    const t = theme();
    const { sent, key } = row;
    const open = this.open?.key === key && !row.disabled ? this.open : null;
    const note = sent?.pending ? (row.direct ? "working…" : "sending…")
      : sent?.at ? `${row.direct ? "done" : "sent"} ${new Date(sent.at).toTimeString().slice(0, 5)}`
        + (sent.unfollowed ? `: ${UNFOLLOWED}` : "") : null;
    const line = () => div().flex().items_center().gap(8).w_full();
    const cancel = () => this.button(`cancel-${key}`, "Cancel", false, null,
      (_e, cx) => { this.close(); cx.notify(); });
    const go = (label) => this.button(`go-${key}`, label, false, null,
      (_e, cx) => this.send(key, cx));
    return v_flex().w_full().gap(4).py(3)
      .child(line()
        .child(div().flex_1().min_w(0).truncate()
          .text_color(sent?.at ? t.dim : t.foreground).child(row.text))
        .when(note, (el) => el.child(div().flex_none().text_color(t.dim).child(note)))
        .child(this.button(`need-${key}`, row.button, row.disabled, row.tooltip,
          (_e, cx) => this.press(row, cx))))
      .when(sent?.error, (el) => el.child(div().w_full().text_color(STATUS.red[0])
        .child(`${row.direct ? "Failed" : "Not sent"}: ${sent.error}`)))
      .when(open && !open.input, (el) => el.child(line().justify_end()
        .child(div().text_color(t.muted).child(`Send "${sentence(row)}"?`))
        .child(cancel())
        .child(go("Confirm merge"))))
      .when(open?.input, (el) => el.child(line()
        .on_key_down((e, cx) => {
          if (e.key !== "escape") return;
          this.close();
          cx.notify();
          cx.stop_propagation();
        })
        .child(Input.new(open.input).flex_1().min_w(0).px(8).py(3).rounded(6).border(1)
          .border_color(t.border).bg(t.background).text_color(t.foreground))
        .child(cancel())
        .child(go("Send"))));
  }

  needsBar(rows) {
    if (!rows.length) return null;
    const t = theme();
    return v_flex().id("needs-you").w_full().flex_none().max_h(220).overflow_y_scroll()
      .px(12).py(3).border_b(1).border_color(t.border).text_size(12)
      .children(rows.map((row) => this.needRow(row)));
  }

  // The run's events, newest first, under the graph.
  tickerBar() {
    if (this.report?.v !== 1 || !this.events.length) return null;
    const t = theme();
    return v_flex().id("ticker").w_full().flex_none().max_h(96).overflow_y_scroll()
      .px(12).py(3).border_t(1).border_color(t.border).text_size(11)
      .children(this.events.map((row) => div().id(`event-${row.key}`).flex().flex_none().items_center()
        .gap(8).w_full().h(18)
        .opacity(this.entering.has(row.key) ? 0 : 1).transition("opacity", EASE)
        .child(div().flex_none().text_color(t.dim).child(row.time))
        .child(div().flex_none().w(36).text_color(t.muted).child(row.task))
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
    if (this.part?.bar) return shellBar(this);
    if (this.part?.detail) return taskDetail(this, this.font);
    if (this.part) return reader(this, this.font);
    if (this.watcher) return div();
    this.takeGoto(cx);
    this.watchSpace(cx);
    const { live, rows } = this.needs();
    const header = this.header(live);
    const bar = this.needsBar(rows);
    const events = this.tickerBar();
    return v_flex().size_full().bg(theme().background).font_family(this.font)
      .when(header, (el) => el.child(header))
      .when(bar, (el) => el.child(bar))
      .child(div().flex_1().w_full().min_h(0).child(this.canvas()))
      .when(events, (el) => el.child(events));
  }

  canvas() {
    const t = theme();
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
        .children(placed.groups.map((group) => this.frame(group, view)))
        .children(paths.filter(([edge]) => !edge.animated)
          .map(([edge, path]) => this.edge(edge, path, view)))
        .child(div().absolute().left(0).top(0).size_full().child(this.flow))
        .children(g.nodes.map((node) => this.box(node, placed.boxes[node.id], view, live)))
        .children(paths.filter(([edge]) => edge.dashed)
          .map(([edge, path]) => this.pill(edge, path, view))))
      .when(placed && view && this.hover, (el) => el.child(this.hoverCard(g, placed, view, live)))
      // Over the graph when there is one (a failed read keeps the last drawing), else in the middle.
      .when(notice, (el) => el.child(div().absolute().left(12).bottom(12).right(12)
        .when(!placed, (x) => x.top(12).flex().items_center().justify_center())
        .text_size(13).text_color(t.muted).child(notice)))
      .when(this.fps, (el) => el.child(fps_monitor().frame_budget(16.7).anchor("top_left")))
      .when(placed, (el) => el.child(div().id("fit").absolute().top(12).right(12).px(10).py(4)
        .rounded(6).bg(t.surface).border(1).border_color(t.border).cursor_pointer()
        .text_size(12).text_color(t.foreground).child("Fit")
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { this.manual = null; this.redraw(cx); })));
  }
}
