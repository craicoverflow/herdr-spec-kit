// One conversation with an agent: runs the agent, keeps the conversation it makes, and hands out every change
// as numbered events. It knows nothing of sockets or terminals (bridge.js), so tests drive it with a stand-in
// for the agent. What differs from one agent to the next is in its adapter, a class made with (session, opts):
//
//   session          the conversation's id, or null until the agent has given it one
//   translator       .note(text, tone) makes a note's event
//   history()        the events that rebuild a resumed conversation, when they can be had before the agent runs
//   command()        {argv, env}: how to run it
//   started()        it runs: say hello, then emit meta: state, and what it offers (models, modes, commands, ...)
//   line(text)       it printed a line. Once a turn is over: emit meta state "idle", then session.release()
//   deliver(message) give it the person's words: {id, text, images: [{type, data (base64)}]}
//   answer(id, a)    the person's answer to an ask (asks.js); throws when it no longer waits, so that a late
//                    click is never lost quietly
//   interrupt()      stop the turn
//   setMode(mode), setModel(model), setEffort(effort)   only those it offers
//   ended()          it has gone: reject whatever waits on it

import { spawn } from "node:child_process";
import { readFileSync } from "node:fs";
import { extname } from "node:path";
import { AGENTS } from "../agents.js";
import { Conversation, coalesce } from "../conversation.js";
import { AgyAgent } from "./agy-agent.js";
import { ClaudeAgent } from "./claude-agent.js";

const ADAPTERS = { claude: ClaudeAgent, agy: AgyAgent };
const FLUSH_MS = 25; // tokens within this of each other travel, and redraw, together
const IMAGES = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp" };

export class Session {
  /**
   * opts: {agent? ("claude"), cwd, resume?, model?, mode?, effort?, argv?} (argv: the program to run in place of
   * the agent's own). on: {events(seq, events), exit(code, why)}.
   */
  constructor(opts, on) {
    const provider = opts.agent ?? "claude";
    this.opts = opts;
    this.on = on;
    this.words = AGENTS[provider];
    this.seq = 0;
    this.pending = [];
    this.timer = null;
    this.full = new Map(); // whole outputs of calls whose shown output was cut
    this.held = []; // messages to send once the turn ends
    this.stderr = "";
    this.conversation = new Conversation();
    this.agent = new ADAPTERS[provider](this, opts);
    this.emit([{ k: "meta", set: { session: this.id, cwd: opts.cwd, state: "starting", provider } }]);
  }

  get id() {
    return this.agent.session;
  }

  loadHistory() {
    this.emit(this.agent.history());
  }

  start() {
    const { argv: [program, ...args], env } = this.agent.command();
    this.child = spawn(program, args, { cwd: this.opts.cwd, env, stdio: ["pipe", "pipe", "pipe"] });
    let partial = "";
    this.child.stdout.setEncoding("utf8");
    this.child.stdout.on("data", (chunk) => {
      const lines = (partial + chunk).split("\n");
      partial = lines.pop();
      for (const line of lines) if (line) this.agent.line(line);
    });
    this.child.stderr.setEncoding("utf8");
    this.child.stderr.on("data", (text) => { this.stderr = (this.stderr + text).slice(-4000); });
    this.child.stdin.on("error", () => {}); // its exit says so
    let ended = false;
    const end = (code, why) => {
      if (ended) return;
      ended = true;
      this.ended(code, this.failure ?? why);
    };
    this.child.on("error", (e) => end(null, e.code === "ENOENT" ? `${program} is not on the PATH` : e.message));
    this.child.on("close", (code) => end(code, this.stderr.trim()));
    this.agent.started();
  }

  /** The agent can't be used: ends it, with the reason in words to show. */
  fail(why) {
    this.failure ??= why;
    this.child.kill();
  }

  ended(code, why) {
    this.agent.ended();
    const events = this.conversation.asks.map((a) => ({ k: "askEnd", id: a.id }));
    // Nobody will read these now: say so on the message itself, where the words can be copied or sent again.
    for (const item of this.conversation.items) {
      if (item.kind === "user" && item.state !== "sent" && item.state !== "failed") {
        events.push({ k: "patch", id: item.id, set: { state: "failed", error: `${this.words.program} ended before reading this` } });
      }
    }
    this.held = [];
    // The agent can say why as its last message too: once is enough.
    const told = this.conversation.items.some((i) => i.kind === "note" && i.tone === "error" && i.text === why);
    if (!this.stopping && !told) events.push(this.agent.translator.note(why || `${this.words.program} ended (code ${code})`, "error"));
    events.push({ k: "meta", set: { state: "ended" } });
    this.emit(events);
    this.flush();
    this.on.exit(code, why);
  }

  // ---- what the person does

  /** Their answer to an ask. Throws when it is no longer waiting. */
  answer(id, answer) {
    return this.agent.answer(id, answer);
  }

  /**
   * Sends the person's words. id: a uuid the caller made, so that sending the same message twice (a retry
   * after a lost connection) is one message. hold: only once the current turn has ended.
   */
  send({ id, text, images = [], hold = false }) {
    if (this.conversation.get(`user:${id}`)) return;
    if (this.conversation.meta.state === "ended") throw new Error("This conversation has ended");
    const message = { id, text, images: images.map((path) => {
      const type = IMAGES[extname(path).toLowerCase()];
      if (!type) throw new Error(`Not an image ${this.words.name} can read: ${path}`);
      return { type, data: readFileSync(path).toString("base64") };
    }) };
    if (!text && !images.length) throw new Error("Nothing to send");
    const wait = hold && this.busy();
    this.emit([{ k: "item", item: { id: `user:${id}`, kind: "user", text, images: images.length, state: wait ? "held" : "sending" } }]);
    if (wait) this.held.push(message);
    else this.deliver(message);
    this.flush();
  }

  /** Takes back a message that is still held here. Returns its words. */
  unsend(id) {
    const i = this.held.findIndex((m) => m.id === id);
    if (i < 0) throw new Error(`${this.words.name} already has that message`);
    this.held.splice(i, 1);
    const { text } = this.conversation.get(`user:${id}`);
    this.emit([{ k: "drop", id: `user:${id}` }]);
    this.flush();
    return text;
  }

  /** The turn is over: the first held message starts the next. */
  release() {
    const next = this.held.shift();
    if (!next) return;
    this.emit([{ k: "patch", id: `user:${next.id}`, set: { state: "sending" } }]);
    this.deliver(next);
  }

  // Busy from now, not from when the agent says so: a message held a moment later must wait for this one.
  deliver(message) {
    if (!this.busy()) this.emit([{ k: "meta", set: { state: "running" } }]);
    this.agent.deliver(message);
  }

  busy() {
    return this.conversation.meta.state === "running" || this.conversation.meta.state === "requires_action";
  }

  async interrupt() {
    if (this.busy()) await this.agent.interrupt();
  }

  setMode(mode) { return this.agent.setMode(mode); }

  setModel(model) { return this.agent.setModel(model); }

  setEffort(effort) { return this.agent.setEffort(effort); }

  /** Ends the agent: its input closes, and it is stopped if it has not gone in 3 seconds. */
  stop() {
    if (!this.child || this.stopping) return;
    this.stopping = true;
    this.child.stdin.end();
    setTimeout(() => this.child.kill("SIGTERM"), 3000).unref();
  }

  write(line) {
    if (this.child?.stdin.writable) this.child.stdin.write(`${line}\n`);
  }

  // ---- events out

  emit(events) {
    if (!events.length) return;
    this.pending.push(...events);
    this.timer ??= setTimeout(() => this.flush(), FLUSH_MS);
    for (const ev of events) this.conversation.apply(structuredClone(ev));
  }

  flush() {
    clearTimeout(this.timer);
    this.timer = null;
    if (!this.pending.length) return;
    const events = coalesce(this.pending);
    this.pending = [];
    this.on.events(++this.seq, events);
  }

  /** Everything so far. Flushes first, so the events after it are exactly what it lacks. */
  snapshot() {
    this.flush();
    return { seq: this.seq, state: this.conversation.snapshot() };
  }
}
