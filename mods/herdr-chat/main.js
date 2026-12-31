// The chat window. It draws; each conversation lives in its own process (bridge/bridge.js), so closing or
// reloading this changes nothing about the work.

import { View, div } from "gpui-kit";
import { Popup, ScrollHandle, Textarea, TextareaState, h_flex, v_flex } from "gpui-base";
import { randomUUID } from "crypto";
import { WebSocket } from "websocket";
import { checking, closeOverlay, exec, focused, home, nextCommand, pickFiles, pickFolder, props, run, setShared, shared, spaces } from "herdr";
import { AGENTS, agentOf } from "./agents.js";
import { button, colors, iconButton, menu } from "./parts.js";
import { Row, spinner } from "./row.js";
import { answeredAll, askCard, needsSend, trustCard } from "./dock.js";
import { Bell, hangBell, takeWanted, windowClosed, windowOpened } from "./bell.js";
import { clipboardImage, failureOf, filesIn, findBridge, isTrusted, liveChats, optionsOf, savedChats, startChat, trust } from "./chats.js";
import { MODES, completing, contextText, modeName, modelName, rank, rowsOf, titleOf } from "./transcript.js";
import { shortPath } from "./asks.js";
import { Wire } from "./wire.js";
import { RADIUS_MD, UI_FONT, parseReduceMotion } from "./style.js";

const COLUMN = 780; // the widest a line of the conversation gets
const RAIL = 230;
const WIDE = 860; // the width from which the list of chats shows
const PAGE = 50; // rows drawn at first, and added by each "Show earlier"
const TOO_SOON = 700; // ms: a key pressed this soon after a card appears was not meant for it
const IMAGE = /\.(png|jpe?g|gif|webp)$/i;
const CURRENT = "current"; // localStorage: the chat last shown
const AGENT = "herdr-chat.agent"; // shared: the agent last picked

let bound = false;
// Kept from one window to the next, so that the start screen shows at once and does not move under the pointer.
const installed = new Set(["claude"]); // the agents found on this machine
const lists = {}; // an agent's saved conversations, by its key; none until they are read

/** Lets a row go. The window frees some by itself once they are off screen, and a second time throws. */
function free(entity) {
  try {
    entity.release();
  } catch { /* already gone */ }
}

const folderName = (path) => (path === home() ? "~" : path?.split("/").filter(Boolean).pop() ?? "");
const tilde = (path) => (path?.startsWith(home()) ? `~${path.slice(home().length)}` : path ?? "");

/** An agent's own list of choices, as a menu has them. */
const choices = (list) => list.map((c) => ({ value: c.value, name: c.name, about: c.description }));

function ago(at) {
  const m = Math.round((Date.now() - at) / 60000);
  if (m < 1) return "now";
  return m < 60 ? `${m}m` : m < 1440 ? `${Math.round(m / 60)}h` : `${Math.round(m / 1440)}d`;
}

export default class Chat extends View {
  init(_props, cx) {
    if (props()?.bell) {
      this.bell = new Bell(cx);
      return;
    }
    this.chat = null;
    this.tab = null; // the tab it is in, known once it has been drawn there
    this.overlay = props()?.overlay ?? null;
    this.width = 0;
    this.still = true; // nothing moves until macOS has said whether Reduce Motion is on
    this.error = null;
    this.menu = null;
    this.files = [];
    this.drafts = new Map(); // chat id, or "new" -> {text, files}
    this.picks = new Map();
    this.askSeen = { id: null, at: 0 };
    this.answering = null;
    this.trust = null; // a chat that waits on "Trust this folder?": {opts, first}
    this.list = null; // the completions shown: {kind, start, options, at}
    this.closedList = null; // the text whose completions Escape closed
    this.folderFiles = new Map();
    // reading: the tasks that read the saved conversations. options: what an agent can be set to, by its key, when it
    // says so itself.
    this.start = { agent: "claude", cwd: this.here(), model: null, mode: null, reading: {}, options: {}, busy: false };
    if (AGENTS[shared(AGENT)]) installed.add(this.start.agent = shared(AGENT));
    this.scroll = ScrollHandle.new();
    this.on = {
      toggle: (id) => this.toggle(id),
      copy: (text, cx) => cx.write_to_clipboard(text),
      whole: (id) => this.whole(id),
      unsend: (item) => this.unsend(item),
    };
    this.jobs = [];

    this.box = TextareaState.new({ placeholder: "" });
    this.box.set_auto_grow(1, 14);
    this.box.on("submit", (e, cx) => { if (!e?.shift) this.enter(cx, Boolean(e?.secondary)); });
    this.box.on("change", (_e, cx) => { this.complete(cx); cx.notify(); });
    this.box.on("paste_other", (_e, cx) => cx.spawn(async (cx) => {
      const path = await clipboardImage();
      if (path) this.files.push({ path, pasted: true });
      else this.error = "The clipboard has no text or image to paste";
      cx.notify();
    }));

    if (!bound) {
      bound = true;
      // The text area takes these keys itself unless a nearer context claims them.
      const keys = ["Input", "TextArea", "Textarea"].flatMap((ctx) => [
        ...[["up", "up"], ["down", "down"], ["tab", "take"], ["escape", "shut"]]
          .map(([keystroke, does]) => ({ keystroke, action: `hchat_list_${does}`, context: `hchat_list > ${ctx}` })),
        { keystroke: "escape", action: "hchat_escape", context: `hchat_box > ${ctx}` },
      ]);
      cx.bind_keys(keys);
    }
    if (checking()) return;
    windowOpened(this);

    cx.spawn(async (cx) => {
      for (;;) {
        await this.woken();
        for (const job of this.jobs.splice(0)) cx.spawn((cx) => job(cx));
        // One bad row must not stop every later update.
        try {
          if (this.sync(cx)) cx.notify();
        } catch (e) {
          console.error("herdr-chat", e.message, e.stack);
          this.error = `Something could not be drawn: ${e.message}`;
          cx.notify();
        }
      }
    });
    cx.spawn(async (cx) => {
      for (;;) {
        const command = await nextCommand();
        if (command === "focus") this.box.focus();
        else if (command === "new") this.leave();
        cx.notify();
      }
    });
    cx.spawn(async () => {
      const r = await exec("defaults", ["read", "com.apple.universalaccess", "reduceMotion"]).catch(() => null);
      this.still = r?.code === 0 && parseReduceMotion(r.stdout);
      this.poke();
    });

    cx.spawn(async (cx) => {
      await cx.sleep(1000); // after a reload the old bell comes back by itself
      hangBell();
    });

    const asked = takeWanted();
    const wanted = props()?.chat ?? localStorage.getItem(CURRENT);
    if (asked) this.show(asked);
    else if (wanted && liveChats().some((c) => c.id === wanted)) this.open(wanted);
    else this.loadSaved();
    this.box.focus();
  }

  close() {
    if (this.bell) return this.bell.close();
    windowClosed(this);
    this.chat?.wire.close();
  }

  /** The folder being worked in: the focused terminal's, else the space's. */
  here() {
    const at = focused();
    return at?.cwd ?? spaces().find((s) => s.id === at?.space)?.folder ?? home();
  }

  // ---- redrawing. Events come from other tasks and from rows, whose cx is not this view's: they poke, and
  // one loop of this view's own redraws, so a burst of events is one redraw.

  woken() {
    if (this.dirty) {
      this.dirty = false;
      return Promise.resolve();
    }
    return new Promise((resolve) => {
      this.wake = () => { this.wake = null; this.dirty = false; resolve(); };
    });
  }

  /** all: this view's own part changed too, not only rows. */
  poke(all = true) {
    this.redraw ||= all;
    this.dirty = true;
    this.wake?.();
  }

  /** Runs `job(cx)` as a task of this view. */
  later(job) {
    this.jobs.push(async (cx) => {
      try {
        await job(cx);
      } catch (e) {
        this.error = e.message;
      }
      this.poke();
    });
    this.poke(false);
  }

  /** Makes the rows match the conversation, touching only those that changed. True when this view must redraw. */
  sync(cx) {
    const { chat } = this;
    let changed = this.redraw;
    this.redraw = false;
    if (!chat) return changed;
    chat.old.splice(0).forEach(free);
    const { conversation } = chat.wire;
    const ask = conversation.asks[0];
    if (ask?.id !== this.askSeen.id) {
      this.askSeen = { id: ask?.id ?? null, at: Date.now() };
      this.picks = new Map();
      this.answering = null;
    }
    const all = rowsOf(conversation.items, { open: chat.open, busy: this.working() });
    const shown = all.slice(-chat.limit);
    chat.hidden = all.length - shown.length;
    const rows = new Map();
    for (const row of shown) {
      const { id } = row;
      const sig = `${this.still}:${row.type === "fold" ? `${row.items.length}:${row.open}` : `${conversation.rev(id)}:${chat.open.has(id)}:${row.inside ?? ""}:${chat.full.has(id)}`}`;
      const given = () => ({ row, agent: this.agent().name, open: chat.open.has(id), full: chat.full.get(id), still: this.still, on: this.on });
      const had = chat.rows.get(id);
      if (!had) rows.set(id, { entity: cx.new(Row, given()), sig });
      else {
        if (had.sig !== sig) had.entity.set_props(given());
        rows.set(id, { entity: had.entity, sig });
      }
    }
    const ids = [...rows.keys()];
    // A row that has gone is released on the next pass, once nothing on screen holds it.
    for (const [id, had] of chat.rows) if (!rows.has(id)) chat.old.push(had.entity);
    if (chat.outer !== conversation.outer || ids.length !== chat.ids.length || ids.some((id, i) => id !== chat.ids[i])) changed = true;
    Object.assign(chat, { rows, ids, outer: conversation.outer });
    if (chat.stick) this.toEnd();
    return changed;
  }

  // ---- scrolling

  toEnd() {
    const { chat } = this;
    if (chat?.ids.length) this.scroll.scroll_to_item(chat.ids.length + (chat.hidden ? 1 : 0));
  }

  atEnd() {
    return this.scroll.offset().y + this.scroll.viewport_size().height >= this.scroll.content_size().height - 4;
  }

  wheel(e, cx) {
    const { chat } = this;
    if (!chat) return;
    if ((e.delta?.y ?? 0) > 0 && chat.stick) {
      chat.stick = false;
      cx.notify();
    }
    if (this.settling) return;
    this.settling = true;
    cx.timer.after(120, (cx) => {
      this.settling = false;
      const end = this.atEnd();
      if (this.chat !== chat || end === chat.stick) return;
      chat.stick = end;
      cx.notify();
    });
  }

  // ---- chats

  /** The agent of the chat shown, or the one picked for the next. */
  agent() {
    return this.chat ? agentOf({ provider: this.chat.agent, ...this.chat.wire.conversation.meta }) : AGENTS[this.start.agent];
  }

  working() {
    const state = this.chat?.wire.conversation.meta.state;
    return state === "running" || state === "requires_action";
  }

  keepDraft() {
    this.distrust();
    this.drafts.set(this.chat?.id ?? "new", { text: this.box.value(), files: this.files });
  }

  takeDraft(key) {
    const draft = this.drafts.get(key);
    this.box.set_value(draft?.text ?? "");
    this.files = draft?.files ?? [];
    this.error = this.list = this.menu = null;
  }

  /** Shows the chat of a notice, which may have ended since. */
  show(id) {
    if (liveChats().some((c) => c.id === id)) this.open(id);
    else {
      this.leave();
      this.later(async () => { this.error = await failureOf(id) ?? "That chat has ended. You can resume it below."; });
    }
    this.box.focus();
    this.poke();
  }

  /** Shows a chat that is running. agent: whose it is, known before its process answers. */
  open(id, agent = liveChats().find((c) => c.id === id)?.agent) {
    if (this.chat?.id === id && this.chat.wire.status !== "gone") return;
    this.keepDraft();
    this.drop();
    const chat = { id, agent, open: new Set(), full: new Map(), rows: new Map(), ids: [], old: [], outer: null, hidden: 0, limit: PAGE, stick: true, wire: null };
    this.chat = chat;
    localStorage.setItem(CURRENT, id);
    this.takeDraft(id);
    let met = false;
    // Made here, not in the task, so that a message can be given to it at once.
    chat.wire = new Wire({
      find: () => findBridge(id, (ms) => chat.cx.sleep(ms), met ? 5 : 40),
      connect: (url, options) => WebSocket.connect(url, options),
      sleep: (ms) => chat.cx.sleep(ms),
      uuid: randomUUID,
      on: {
        changed: () => { if (this.chat === chat) this.poke(false); },
        status: (word) => {
          met ||= word === "live";
          if (word === "live") hangBell(); // not sooner: Herdr lists a new chat's terminal a moment after it starts
          if (word === "gone") this.later(async () => { if (this.chat === chat && !met) this.error = await failureOf(id) ?? "The chat's process ended before it was ready"; });
          this.poke();
        },
      },
    });
    this.later((cx) => {
      chat.cx = cx; // a task's cx, held only by that task's own work
      return chat.wire.run();
    });
  }

  drop() {
    const { chat } = this;
    if (!chat) return;
    chat.wire.close();
    // Its rows may still be on screen: they go with the next chat's first pass.
    const entities = [...chat.old, ...[...chat.rows.values()].map((r) => r.entity)];
    this.later(async (cx) => {
      await cx.sleep(200);
      entities.forEach(free);
    });
    this.chat = null;
  }

  /** Back to the start screen. The chat goes on without the window. */
  leave() {
    this.keepDraft();
    const cwd = this.chat?.wire.conversation.meta.cwd;
    if (cwd) this.start.cwd = cwd;
    this.drop();
    localStorage.removeItem(CURRENT);
    this.takeDraft("new");
    this.loadSaved();
    this.box.focus();
    this.poke();
  }

  loadSaved() {
    for (const agent of Object.keys(AGENTS)) {
      this.start.reading[agent] = new Promise((read) => {
        this.later(async () => {
          try {
            const found = await savedChats(agent);
            lists[agent] = found ?? [];
            if (found) return void installed.add(agent);
            installed.delete(agent);
            if (this.start.agent === agent) this.start.agent = "claude";
          } catch (e) {
            lists[agent] = [];
            installed.add(agent); // it is there, but could not list them, as when it is signed out
            if (this.start.agent === agent) throw e; // trouble with one agent is no news to those who use another
          } finally {
            read();
          }
        });
      });
      this.later(async () => { this.start.options[agent] = await optionsOf(agent); });
    }
  }

  /** Goes on with a saved conversation. The list can be from a while ago, so it waits for the one being read. */
  resume({ id, agent }) {
    this.start.busy = true;
    this.later(async () => {
      await this.start.reading[agent];
      this.start.busy = false;
      const now = lists[agent].find((s) => s.id === id);
      if (!now || now.open) throw new Error("That conversation is open somewhere else now");
      this.begin({ cwd: now.cwd, agent, resume: id });
    });
    this.poke();
  }

  pickAgent(agent) {
    if (agent !== this.start.agent) Object.assign(this.start, { agent, model: null, mode: null });
    setShared(AGENT, agent);
    this.box.focus();
    this.poke();
  }

  /** Starts a chat, and gives it `first` ({text, files}) as its first message. */
  begin(opts, first = null) {
    if (this.start.busy) return;
    this.start.busy = true;
    this.error = null;
    this.later(async () => {
      try {
        if (!await isTrusted(opts.cwd, opts.agent)) {
          this.trust = { opts, first };
          return;
        }
        const id = await startChat(opts);
        this.open(id, opts.agent);
        if (first) this.say(first);
      } catch (e) {
        if (first) this.restore(first);
        throw e;
      } finally {
        this.start.busy = false;
      }
    });
    this.poke();
  }

  entrust() {
    const { opts, first } = this.trust;
    this.trust = null;
    this.later(async () => {
      await trust(opts.cwd);
      this.begin(opts, first);
    });
  }

  distrust() {
    const first = this.trust?.first;
    this.trust = null;
    if (first) this.restore(first);
  }

  toTerminal() {
    const { chat } = this;
    const { session, cwd } = chat.wire.conversation.meta;
    const agent = this.agent();
    this.later(async (cx) => {
      if (chat.wire.status === "live") await chat.wire.ask({ t: "stop" });
      for (let i = 0; i < 100 && chat.wire.status !== "gone"; i++) await cx.sleep(100);
      if (chat.wire.status !== "gone") throw new Error(`${agent.name} has not stopped yet, so the terminal was not opened: two copies of one conversation would overwrite each other`);
      const argv = agent.resume(session);
      run("tab.new", { name: argv[0], folder: cwd, argv });
      this.leave();
      if (props()?.overlay) closeOverlay(props().overlay);
    });
  }

  // ---- the composer

  /** Enter. hold: ⌘Enter, which waits for the turn to end, or accepts the card that is open. */
  enter(cx, hold) {
    if (this.list && !hold) return this.take(cx);
    if (this.trust) return;
    const text = this.box.value().trim();
    const ask = this.chat?.wire.conversation.asks[0];
    const fresh = Date.now() - this.askSeen.at < TOO_SOON;
    if (ask && !this.files.length) {
      if (text && !fresh) {
        this.clear();
        return this.answerWith(ask, text, cx);
      }
      if (!text) {
        if (hold && !fresh) this.accept(ask, cx);
        return;
      }
    }
    if (!text && !this.files.length) return;
    const message = { text, files: this.files };
    if (!this.chat) return this.begin(this.startOptions(), this.clear(message));
    const { status, conversation } = this.chat.wire;
    if (status === "gone") {
      const { cwd, provider: agent, session: resume, model, mode, effort } = conversation.meta;
      return this.begin({ cwd: cwd ?? this.start.cwd, agent, resume, model, mode, effort }, this.clear(message));
    }
    this.clear();
    this.say(message, hold);
    cx.notify();
  }

  startOptions() {
    const { cwd, agent, model, mode } = this.start;
    return { cwd, agent, model, mode };
  }

  clear(message) {
    this.box.set_value("");
    this.files = [];
    this.error = this.list = null;
    this.drafts.delete(this.chat?.id ?? "new");
    return message;
  }

  // A message that did not go comes back to the box, before anything typed since.
  restore({ text, files }) {
    this.box.set_value([text, this.box.value()].filter(Boolean).join("\n"));
    this.files = [...files, ...this.files];
  }

  say(message, hold = false) {
    const { chat } = this;
    chat.stick = true;
    this.later(async () => {
      try {
        await chat.wire.ask({ t: "send", id: randomUUID(), text: message.text, images: message.files.map((f) => f.path), hold });
      } catch (e) {
        if (this.chat === chat) this.restore(message);
        else this.drafts.set(chat.id, message);
        throw e;
      }
      const pasted = message.files.filter((f) => f.pasted).map((f) => f.path);
      if (pasted.length) await exec("rm", ["-f", ...pasted]);
    });
  }

  unsend(item) {
    const { chat } = this;
    this.later(async () => {
      const { text } = await chat.wire.ask({ t: "unsend", id: item.id.replace(/^user:/, "") });
      this.restore({ text, files: [] });
      this.box.focus();
    });
  }

  escape(cx) {
    if (this.menu) this.menu = null;
    else if (this.working()) this.ask({ t: "interrupt" });
    else if (props()?.overlay) closeOverlay(props().overlay);
    cx.notify();
  }

  ask(message) {
    const { wire } = this.chat;
    this.error = null;
    this.later(() => wire.ask(message));
  }

  addFiles(paths) {
    for (const path of paths) {
      if (IMAGE.test(path)) this.files.push({ path });
      else this.box.replace(`@${shortPath(path, this.cwd())} `);
    }
    this.box.focus();
    this.poke();
  }

  cwd() { return this.chat?.wire.conversation.meta.cwd ?? this.start.cwd; }

  // ---- completions

  complete(cx) {
    const text = this.box.value();
    const found = text === this.closedList ? null : completing(text, this.box.selected_range().end);
    this.list = null;
    if (!found) return;
    if (found.kind === "command") {
      const commands = this.chat?.wire.conversation.meta.commands ?? [];
      const options = rank(commands, found.query, (c) => c.name).map((c) => ({ value: `/${c.name}`, name: `/${c.name}`, about: c.description }));
      if (options.length && options[0].value !== text) this.list = { ...found, options, at: 0 };
      return;
    }
    const cwd = this.cwd();
    const files = this.folderFiles.get(cwd);
    if (files) {
      const options = rank(files, found.query).map((f) => ({ value: `@${f}`, name: f }));
      if (options.length) this.list = { ...found, options, at: 0 };
      return;
    }
    cx.spawn(async (cx) => {
      this.folderFiles.set(cwd, []); // asked once at a time
      this.folderFiles.set(cwd, await filesIn(cwd).catch(() => []));
      this.complete(cx);
      cx.notify();
    });
  }

  move(by, cx) {
    const { list } = this;
    if (list) list.at = (list.at + by + list.options.length) % list.options.length;
    cx.notify();
  }

  take(cx, at = this.list?.at) {
    const { start, options } = this.list;
    const text = this.box.value(), end = this.box.selected_range().end;
    const word = `${options[at].value} `;
    this.box.set_value(text.slice(0, start) + word + text.slice(end).replace(/^ /, ""));
    this.box.set_selected_range({ start: start + word.length, end: start + word.length });
    this.list = null;
    this.box.focus();
    cx.notify();
  }

  // ---- answers

  answer(ask, answer, cx) {
    if (this.answering === ask.id) return;
    this.answering = ask.id;
    this.error = null;
    const { wire } = this.chat;
    this.later(async () => {
      try {
        await wire.ask({ t: "answer", ask: ask.id, answer });
      } finally {
        if (this.answering === ask.id) this.answering = null;
      }
    });
    this.box.focus();
    cx.notify();
  }

  answersOf(ask) {
    return Object.fromEntries(ask.questions.map((q) => [q.question, [...(this.picks.get(q.question) ?? [])].join(", ")]).filter(([, a]) => a));
  }

  pick(ask, q, label, cx) {
    const had = this.picks.get(q.question) ?? new Set();
    const next = new Set(q.multi ? had : []);
    if (q.multi && had.has(label)) next.delete(label);
    else next.add(label);
    this.picks.set(q.question, next);
    if (needsSend(ask)) cx.notify();
    else this.answer(ask, { allow: true, answers: this.answersOf(ask) }, cx);
  }

  accept(ask, cx) {
    if (ask.kind === "questions") {
      if (answeredAll(ask, this.picks)) this.answer(ask, { allow: true, answers: this.answersOf(ask) }, cx);
    } else this.answer(ask, ask.kind === "plan" ? { allow: true, mode: "acceptEdits" } : { allow: true }, cx);
  }

  /** Words written while a card is open answer it. */
  answerWith(ask, text, cx) {
    if (ask.kind !== "questions") return this.answer(ask, { allow: false, message: text, typed: true }, cx);
    const open = ask.questions.find((q) => !this.picks.get(q.question)?.size) ?? ask.questions[ask.questions.length - 1];
    this.picks.set(open.question, new Set([text]));
    if (answeredAll(ask, this.picks)) this.answer(ask, { allow: true, answers: this.answersOf(ask) }, cx);
    else cx.notify();
  }

  // ---- rows

  toggle(id) {
    const { chat } = this;
    if (!chat.open.delete(id)) chat.open.add(id);
    chat.stick = false;
    this.poke();
  }

  whole(id) {
    const { chat } = this;
    this.later(async () => {
      const { text } = await chat.wire.ask({ t: "full", id });
      chat.full.set(id, text ?? "Only the end was kept: this is from before the chat was resumed.");
    });
  }

  // ---- drawing

  render() {
    if (this.bell) return div();
    if (!this.overlay) this.tab = focused()?.tab ?? this.tab; // only the tab in front is drawn
    const { t } = colors();
    const wide = this.width >= WIDE;
    return h_flex().id("chat-root").size_full().items_stretch().bg(t.background).font_family(UI_FONT).text_color(t.foreground)
      .on_size_change((size, cx) => {
        this.width = size.width;
        if (this.chat?.stick) this.toEnd();
        cx.notify();
      })
      .on_drop((e) => this.addFiles(e.paths ?? []))
      .when(wide, (el) => el.child(this.rail(t)))
      .child(v_flex().flex_1().min_w(0).h_full()
        .child(this.header(t, wide))
        .child(this.chat ? this.transcript(t) : this.startScreen(t))
        .child(this.bottom(t)));
  }

  rail(t) {
    const p = colors();
    const looks = { blocked: p.status.amber.border, working: p.status.cyan.border };
    const chats = liveChats();
    return v_flex().flex_none().w(RAIL).h_full().bg(t.chrome).border_r(1).border_color(t.border)
      .child(h_flex().flex_none().h(44).px(10).items_center().justify_between()
        .child(div().px(4).text_size(12.5).font_semibold().text_color(t.muted).child("Chats"))
        .child(iconButton("new-chat", "plus", "New chat", () => this.leave())))
      .child(v_flex().id("rail-list").flex_1().min_h(0).overflow_y_scroll().px(6).gap(1)
        .when(!chats.length, (el) => el.child(div().px(8).py(4).text_size(12).text_color(t.dim).child("None running")))
        .children(chats.map((c) => h_flex().id(`chat-${c.id}`).flex_none().w_full().px(8).py(6).gap(8).items_start().rounded(RADIUS_MD).cursor_pointer()
          .when(c.id === this.chat?.id, (el) => el.bg(p.pressed)).hover((s) => s.bg(p.hover))
          .on_click((_e, cx) => { this.open(c.id); this.box.focus(); cx.notify(); })
          .child(c.status === "working" ? div().flex_none().w(8).text_size(12).child(spinner(this.still, looks.working))
            : div().flex_none().mt(5).size(8).rounded(4).bg(looks[c.status] ?? t.border))
          .child(v_flex().flex_1().min_w(0)
            .child(div().w_full().truncate().text_size(12.5).text_color(t.foreground).child(c.title || c.msg || "New chat"))
            .child(div().w_full().truncate().text_size(11.5).text_color(c.status === "blocked" ? p.status.amber.text : t.muted)
              .child([c.status === "blocked" && "Needs you", c.agent !== "claude" && AGENTS[c.agent]?.name, folderName(c.cwd)].filter(Boolean).join(" · ")))))));
  }

  header(t, wide) {
    const { chat } = this;
    const overlay = props()?.overlay;
    const conversation = chat?.wire.conversation;
    const live = chat?.wire.status === "live";
    return h_flex().flex_none().w_full().h(44).px(14).gap(8).items_center().border_b(1).border_color(t.border)
      .when(!wide && chat, (el) => el.child(iconButton("back", "menu", "All chats", () => this.leave())))
      .child(div().min_w(0).truncate().text_size(13.5).font_semibold().child(chat ? titleOf(conversation) : "New chat"))
      .when(chat, (el) => el.child(div().min_w(0).truncate().text_size(12).text_color(t.muted).child(tilde(conversation.meta.cwd))))
      .child(div().flex_1())
      .when(chat, (el) => el
        .child(button("to-terminal", this.working() ? "Stop and open in terminal" : "Open in terminal", () => this.toTerminal(),
          { variant: "quiet", before: "terminal", off: !conversation.meta.session, tooltip: `Ends this chat and resumes the conversation with ${this.agent().resume("")[0]} in a tab` }))
        .when(live, (box) => box.child(button("end-chat", "End", () => this.ask({ t: "stop" }), { variant: "quiet", tooltip: "Ends this chat. You can resume it later" }))))
      .when(overlay, (el) => el.child(iconButton("close", "close", "Close (the chat goes on)", () => closeOverlay(overlay))));
  }

  transcript(t) {
    const { chat } = this;
    const { ids, rows, wire } = chat;
    // Working with nothing on screen to show for it: the last row is finished, or is the person's own.
    const last = wire.conversation.items[wire.conversation.items.length - 1];
    const quiet = this.working() && !wire.conversation.asks.length
      && !(last && (last.done === false || ["preparing", "running"].includes(last.state)));
    const wrap = (child, i) => div().id(`row-${ids[i] ?? i}`).flex_none().w_full().max_w(COLUMN).px(16).child(child)
      // Text can settle a frame late, and the end moves with it.
      .when(i >= ids.length - 2, (el) => el.on_size_change(() => { if (chat.stick) this.toEnd(); }));
    return div().id("transcript").relative().flex_1().min_h(0).w_full()
      // The composer or a card grew or shrank.
      .on_size_change(() => { if (chat.stick) this.toEnd(); })
      .on_scroll_wheel((e, cx) => this.wheel(e, cx))
      .child(v_flex().id(`transcript-${chat.id}`).size_full().items_center().overflow_y_scrollbar().track_scroll(this.scroll)
        .when(chat.hidden, (el) => el.child(h_flex().flex_none().w_full().justify_center().py(8)
          .child(button("earlier", `Show earlier (${chat.hidden})`, (cx) => this.earlier(cx), { variant: "quiet" }))))
        .children(ids.map((id, i) => wrap(rows.get(id).entity, i)))
        .child(h_flex().flex_none().w_full().max_w(COLUMN).h(quiet ? 34 : 12).px(22).gap(8).items_center().text_size(12.5).text_color(t.muted)
          .when(quiet, (el) => el.child(spinner(this.still, t.muted)).child("Working…"))))
      .when(!ids.length, (el) => el.child(v_flex().absolute().inset_0().items_center().justify_center().text_size(13).text_color(t.muted)
        .child(wire.status !== "live" ? "Connecting…" : wire.conversation.meta.loading ? "Loading the conversation…" : "Say what you want done.")))
      .when(!chat.stick && ids.length, (el) => el.child(h_flex().absolute().bottom(8).left(0).right(0).justify_center()
        .child(button("latest", "Latest", (cx) => { chat.stick = true; this.toEnd(); cx.notify(); }, { before: "down" }))));
  }

  // The row that was first stays in view, with the earlier ones above it.
  earlier(cx) {
    const { chat } = this;
    const first = chat.ids[0];
    chat.limit += PAGE;
    chat.stick = false;
    this.sync(cx);
    this.scroll.scroll_to_item(chat.ids.indexOf(first) + (chat.hidden ? 1 : 0));
    cx.notify();
  }

  startScreen(t) {
    const p = colors();
    const { busy, cwd } = this.start;
    const saved = Object.values(lists).flat().sort((a, b) => b.at - a.at).slice(0, 40);
    const looking = Object.keys(lists).length < Object.keys(AGENTS).length;
    const folders = [...new Set([cwd, this.here(), ...spaces().map((s) => s.folder), ...saved.map((s) => s.cwd)].filter(Boolean))].slice(0, 9);
    const trigger = button("folder", tilde(cwd), (cx) => this.press("folder", cx), { before: "chevron-down" });
    return v_flex().id("start").flex_1().min_h(0).w_full().items_center().overflow_y_scrollbar().child(v_flex().flex_none().w_full().max_w(COLUMN).px(16).pt(28).gap(18)
      .child(h_flex().gap(8).items_center().text_size(13).text_color(t.muted).child("Work in")
        .child(menu("folder-menu", trigger, {
          open: this.menu === "folder", current: cwd, anchor: "top_left", onShut: (cx) => this.shut(cx),
          items: [...folders.map((f) => ({ value: f, name: folderName(f), about: tilde(f) })), { value: null, name: "Choose a folder…" }],
          onPick: (value, cx) => {
            this.menu = null;
            if (value) this.start.cwd = value;
            else this.later(async () => { this.start.cwd = await pickFolder({ prompt: "Work here" }) ?? this.start.cwd; });
            cx.notify();
          },
        }, Popup))
        .when(installed.size > 1, (el) => el.child("with").children(Object.keys(AGENTS).filter((a) => installed.has(a)).map((a) =>
          button(`agent-${a}`, AGENTS[a].name, () => this.pickAgent(a), { variant: a === this.start.agent ? "secondary" : "quiet" })))))
      .child(v_flex().w_full().gap(2)
        .child(div().pb(4).text_size(12.5).font_semibold().text_color(t.muted).child("Continue a conversation"))
        .when(!saved.length, (el) => el.child(div().text_size(12.5).text_color(t.dim).child(looking ? "Looking…" : "None yet")))
        .children(saved.map((s) => h_flex().id(`saved-${s.id}`).w_full().px(8).py(6).gap(10).items_center().rounded(RADIUS_MD)
          .when(s.open, (el) => el.opacity(0.55).tooltip("Close it there first: two copies of one conversation would overwrite each other"))
          .when(!busy && !s.open, (el) => el.cursor_pointer().hover((h) => h.bg(p.hover)).on_click(() => this.resume(s)))
          .child(div().flex_1().min_w(0).truncate().text_size(13).child(s.title))
          .when(s.agent !== "claude", (el) => el.child(div().flex_none().text_size(12).text_color(t.dim).child(AGENTS[s.agent].name)))
          .child(div().flex_none().max_w(200).truncate().text_size(12).text_color(t.muted).child(folderName(s.cwd)))
          .child(div().flex_none().w(s.open ? 104 : 34).text_size(12).text_color(t.dim).child(s.open ? "Open elsewhere" : ago(s.at)))))));
  }

  bottom(t) {
    const p = colors();
    const conversation = this.chat?.wire.conversation;
    const asks = conversation?.asks ?? [];
    const { status } = this.chat?.wire ?? {};
    const lost = { lost: "Reconnecting to this chat…", gone: "This chat has ended. Send a message to resume it." }[status];
    return v_flex().flex_none().w_full().items_center().pb(12).child(v_flex().w_full().max_w(COLUMN).px(16).gap(8)
      .when(asks.length, (el) => el.child(askCard({
        ask: asks[0], agent: this.agent().name, more: asks.length - 1, picks: this.picks, busy: this.answering === asks[0].id || status !== "live",
        on: {
          answer: (ask, answer, cx) => this.answer(ask, answer, cx),
          pick: (ask, q, label, cx) => this.pick(ask, q, label, cx),
          submit: (ask, cx) => this.accept(ask, cx),
        },
      })))
      .when(this.trust, (el) => el.child(trustCard(this.trust.opts.cwd, {
        yes: () => this.entrust(),
        no: (cx) => { this.distrust(); this.box.focus(); cx.notify(); },
      })))
      .when(this.error, (el) => el.child(h_flex().w_full().gap(8).items_center().text_size(12.5).text_color(p.status.red.text)
        .child(div().flex_1().min_w(0).whitespace_normal().child(this.error))
        .child(iconButton("clear-error", "close", "Dismiss", (cx) => { this.error = null; cx.notify(); }))))
      .when(lost, (el) => el.child(div().text_size(12.5).text_color(t.muted).child(lost)))
      .child(this.composer(t, asks[0])));
  }

  composer(t, ask) {
    const p = colors();
    const busy = this.working();
    const empty = !this.box.value().trim() && !this.files.length;
    const { name } = this.agent();
    const effort = this.effortMenu();
    const hint = ask ? { questions: "Or answer in your own words…", plan: "Or say what to change…" }[ask.kind] ?? "Or say what to do instead…"
      : busy ? `Add something while ${name} works…` : this.chat ? `Reply to ${name}…` : `What should ${name} do?`;
    const { list } = this;
    return v_flex().id("composer").relative().w_full().rounded(10).border(1).border_color(t.input).bg(t.surface)
      .key_context(list ? "hchat_list" : "hchat_box")
      .on_action("hchat_list_up", (_e, cx) => this.move(-1, cx))
      .on_action("hchat_list_down", (_e, cx) => this.move(1, cx))
      .on_action("hchat_list_take", (_e, cx) => this.take(cx))
      .on_action("hchat_list_shut", (_e, cx) => { this.closedList = this.box.value(); this.list = null; cx.notify(); })
      .on_action("hchat_escape", (_e, cx) => this.escape(cx))
      .when(list, (el) => el.child(this.completions(t)))
      .when(this.files.length, (el) => el.child(h_flex().flex_wrap().px(10).pt(9).gap(6).children(this.files.map((f, i) =>
        h_flex().pl(8).pr(2).h(26).gap(4).items_center().rounded(RADIUS_MD).bg(t.raised).text_size(12)
          .child(div().max_w(200).truncate().child(f.pasted ? "Pasted image" : folderName(f.path)))
          .child(iconButton(`file-${i}`, "close", "Remove", (cx) => { this.files.splice(i, 1); cx.notify(); }, { size: 20 }))))))
      .child(div().relative().w_full().px(12).pt(9).pb(3)
        .child(Textarea.new(this.box).w_full().text_size(13.5).text_color(t.foreground))
        .when(!this.box.value(), (el) => el.child(div().absolute().top(9).left(12).text_size(13.5).text_color(t.dim).child(hint))))
      .child(h_flex().w_full().px(6).pb(6).gap(4).items_center()
        .child(iconButton("attach", "attach", "Add images or files", () => this.later(async () => this.addFiles(await pickFiles({ prompt: "Add", multiple: true }) ?? []))))
        .children([this.modelMenu(), effort, this.modeMenu()].filter(Boolean))
        .child(div().flex_1().min_w(0).truncate().text_size(11.5).text_color(t.dim).child(busy && !ask ? `Enter: ${effort ? "" : `${name} reads it `}at its next step · ⌘Enter: after this turn` : ""))
        .child(div().flex_none().text_size(11.5).text_color(t.dim).child(contextText(this.chat?.wire.conversation.meta ?? {})))
        .when(busy, (el) => el.child(iconButton("stop", "stop", "Stop (Esc)", () => this.ask({ t: "interrupt" }), { variant: "secondary" })))
        .child(iconButton("send", "send", "Send", (cx) => this.enter(cx, false), { variant: "primary", off: empty || this.start.busy })));
  }

  completions(t) {
    const p = colors();
    const { list } = this;
    return v_flex().w_full().p(4).border_b(1).border_color(t.border).children(list.options.map((o, i) =>
      h_flex().id(`complete-${i}`).w_full().h(26).px(8).gap(10).items_center().rounded(RADIUS_MD).cursor_pointer()
        .when(i === list.at, (el) => el.bg(p.pressed)).hover((s) => s.bg(p.hover))
        .on_click((_e, cx) => this.take(cx, i))
        .child(div().flex_none().max_w(520).truncate().text_size(12.5).child(o.name))
        .when(o.about, (el) => el.child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.muted).child(o.about)))));
  }

  // A press on an open menu's own button is also a press beside the menu, which has just shut it.
  shut(cx) {
    this.shutMenu = { name: this.menu, at: Date.now() };
    this.menu = null;
    cx.notify();
  }

  press(name, cx) {
    const again = this.shutMenu?.name === name && Date.now() - this.shutMenu.at < 300;
    this.menu = again || this.menu === name ? null : name;
    cx.notify();
  }

  dropdown(name, label, items, current, onPick) {
    const trigger = button(`${name}-button`, label, (cx) => this.press(name, cx), { variant: "quiet" });
    return menu(`${name}-menu`, trigger, { open: this.menu === name, items, current, onShut: (cx) => this.shut(cx), onPick: (value, cx) => { this.menu = null; onPick(value); cx.notify(); } }, Popup);
  }

  // What an agent can be set to comes from the agent, and is not shown when it offers no choice. Only Claude's is
  // known without asking it.

  /** Choices for the next chat, from what its agent offered last time. Null when it has never said. */
  offered(what, first) {
    const list = this.start.options[this.start.agent]?.[what];
    return list ? [{ value: null, name: first }, ...choices(list)] : null;
  }

  modelMenu() {
    const meta = this.chat?.wire.conversation.meta;
    const claude = this.agent() === AGENTS.claude;
    const models = meta?.models ? choices(meta.models) : !claude ? (meta ? null : this.offered("models", "Default model"))
      : [{ value: null, name: "Default model" }, ...["opus", "sonnet", "haiku", "fable"].map((m) => ({ value: m, name: m[0].toUpperCase() + m.slice(1) }))];
    if (!models) return null;
    // The list says "haiku" where the session says "claude-haiku-5-5".
    const current = meta ? models.find((m) => m.value === meta.model || m.name === modelName(meta.model))?.value ?? meta.model : this.start.model;
    const label = models.find((m) => m.value === current)?.name ?? modelName(current);
    return this.dropdown("model", label, models, current, (model) => { if (this.chat) this.ask({ t: "model", model }); else this.start.model = model; });
  }

  effortMenu() {
    const { effort, efforts } = this.chat?.wire.conversation.meta ?? {};
    if (!efforts) return null;
    const name = efforts.find((e) => e.value === effort)?.name ?? effort;
    return this.dropdown("effort", this.width < 560 ? name : `Effort: ${name}`, choices(efforts), effort, (value) => this.ask({ t: "effort", effort: value }));
  }

  modeMenu() {
    const meta = this.chat?.wire.conversation.meta;
    const current = meta ? meta.mode : this.start.mode;
    const claude = this.agent() === AGENTS.claude;
    const items = claude ? (meta ? MODES : [{ value: null, name: "Default", about: "As your Claude Code settings say" }, ...MODES])
      : meta ? meta.modes && choices(meta.modes) : this.offered("modes", "Default mode");
    if (!items) return null;
    return this.dropdown("mode", claude ? modeName(current) : items.find((m) => m.value === current)?.name ?? current, items, current, (mode) => { if (this.chat) this.ask({ t: "mode", mode }); else this.start.mode = mode; });
  }
}
