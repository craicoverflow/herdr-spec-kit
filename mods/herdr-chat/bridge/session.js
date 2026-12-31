// One Claude Code conversation: runs `claude` over stream-json, keeps the conversation it makes, and hands out
// every change as numbered events. It knows nothing of sockets or terminals (bridge.js), so tests drive it
// with a stand-in for claude.

import { spawn } from "node:child_process";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { extname, join } from "node:path";
import { Conversation, coalesce } from "../conversation.js";
import { ClaudeTranslator, history } from "../claude.js";
import { describe, reply } from "../asks.js";
import { diffLines, hunks } from "../diff.js";

const FLUSH_MS = 25; // tokens within this of each other travel, and redraw, together
const CONTROL_MS = 15000;
const IMAGES = { ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp" };

export const claudeArgs = ({ session, resume, model, mode, effort }) => [
  "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--include-partial-messages",
  "--replay-user-messages", "--verbose", "--permission-prompt-tool", "stdio",
  ...(resume ? ["--resume", resume] : ["--session-id", session]),
  ...(model ? ["--model", model] : []),
  ...(mode ? ["--permission-mode", mode] : []),
  ...(effort ? ["--effort", effort] : []),
];

const OUTER = /^(CLAUDECODE|CLAUDE_PID|CLAUDE_EFFORT|CLAUDE_CODE_(ENTRYPOINT|EXECPATH|SESSION_.*|CHILD_.*|MESSAGING_.*|STARTER_.*|SSE_PORT))$/;

/** The saved transcript of a session, by its id, or null. */
export function transcriptPath(id, root = join(process.env.CLAUDE_CONFIG_DIR || join(homedir(), ".claude"), "projects")) {
  let folders;
  try {
    folders = readdirSync(root);
  } catch {
    return null;
  }
  for (const folder of folders) {
    const path = join(root, folder, `${id}.jsonl`);
    if (existsSync(path)) return path;
  }
  return null;
}

export function parseLines(text) {
  const out = [];
  for (const line of text.split("\n")) {
    if (!line) continue;
    try {
      out.push(JSON.parse(line));
    } catch { /* the last line can be half written */ }
  }
  return out;
}

/** What an edit would do to its file, as diff rows. Null when that can't be worked out. */
export function editPreview(tool, input, read = (path) => readFileSync(path, "utf8")) {
  let before = null;
  try {
    before = read(input.file_path);
  } catch { /* a new file */ }
  if (tool === "Write") return hunks(diffLines(before ?? "", input.content ?? ""));
  let after = before ?? "";
  for (const e of tool === "MultiEdit" ? input.edits ?? [] : [input]) {
    if (e.old_string && !after.includes(e.old_string)) return hunks(diffLines(e.old_string, e.new_string ?? ""));
    // A function, so "$&" in the new text is not read as a pattern.
    after = e.replace_all ? after.split(e.old_string).join(e.new_string) : after.replace(e.old_string, () => e.new_string);
  }
  return hunks(diffLines(before ?? "", after));
}

export class Session {
  /**
   * opts: {cwd, resume?, model?, mode?, effort?, argv?} (argv: the program to run in place of "claude").
   * on: {events(seq, events), exit(code, why)}.
   */
  constructor(opts, on) {
    this.opts = opts;
    this.on = on;
    this.id = opts.resume ?? randomUUID();
    this.seq = 0;
    this.pending = [];
    this.timer = null;
    this.full = new Map(); // whole outputs of calls whose shown output was cut
    this.requests = new Map(); // what claude asked and still waits for: request id -> request
    this.controls = new Map(); // what we asked claude: request id -> {resolve, reject, timer}
    this.held = []; // messages to send once the turn ends
    this.stderr = "";
    this.conversation = new Conversation();
    this.translator = new ClaudeTranslator({ cwd: opts.cwd, onResult: (id, text) => this.full.set(id, text) });
    this.emit([{ k: "meta", set: { session: this.id, cwd: opts.cwd, state: "starting", provider: "claude" } }]);
  }

  loadHistory() {
    if (!this.opts.resume) return;
    const path = transcriptPath(this.opts.resume);
    if (!path) return;
    const lines = parseLines(readFileSync(path, "utf8"));
    this.emit(history(lines, this.translator));
    const title = lines.findLast((l) => l.type === "custom-title" || l.type === "ai-title");
    if (title) this.emit([{ k: "meta", set: { title: title.customTitle ?? title.aiTitle } }]);
  }

  start() {
    const [program, ...rest] = this.opts.argv ?? ["claude"];
    const args = [...rest, ...claudeArgs({ ...this.opts, session: this.id })];
    // Without what an outer Claude Code tells its own children: this one is nobody's child.
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !OUTER.test(name)));
    env.CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS = "1";
    this.child = spawn(program, args, { cwd: this.opts.cwd, env, stdio: ["pipe", "pipe", "pipe"] });
    let partial = "";
    this.child.stdout.setEncoding("utf8");
    this.child.stdout.on("data", (chunk) => {
      const lines = (partial + chunk).split("\n");
      partial = lines.pop();
      for (const line of lines) if (line) this.line(line);
    });
    this.child.stderr.setEncoding("utf8");
    this.child.stderr.on("data", (text) => { this.stderr = (this.stderr + text).slice(-4000); });
    this.child.stdin.on("error", () => {}); // its exit says so
    let ended = false;
    const end = (code, why) => {
      if (ended) return;
      ended = true;
      this.ended(code, why);
    };
    this.child.on("error", (e) => end(null, e.code === "ENOENT" ? `${program} is not on the PATH` : e.message));
    this.child.on("close", (code) => end(code, this.stderr.trim()));
    this.control({ subtype: "initialize" }).then((r) => {
      this.emit([{ k: "meta", set: {
        state: this.conversation.meta.state === "starting" ? "idle" : this.conversation.meta.state,
        commands: (r?.commands ?? []).map((c) => ({ name: c.name, description: c.description ?? "", hint: c.argumentHint ?? "" })),
        models: (r?.models ?? []).map((m) => ({ value: m.value, name: m.displayName ?? m.value, description: m.description ?? "" })),
      } }]);
    }, (e) => { if (!ended) this.emit([this.translator.note(`Claude Code did not start: ${e.message}`, "error")]); });
  }

  ended(code, why) {
    for (const { reject, timer } of this.controls.values()) {
      clearTimeout(timer);
      reject(new Error("Claude Code has ended"));
    }
    this.controls.clear();
    const events = this.conversation.asks.map((a) => ({ k: "askEnd", id: a.id }));
    this.requests.clear();
    // Nobody will read these now: say so on the message itself, where the words can be copied or sent again.
    for (const item of this.conversation.items) {
      if (item.kind === "user" && item.state !== "sent" && item.state !== "failed") {
        events.push({ k: "patch", id: item.id, set: { state: "failed", error: "Claude Code ended before reading this" } });
      }
    }
    this.held = [];
    // Claude Code can say why as its last message too: once is enough.
    const told = this.conversation.items.some((i) => i.kind === "note" && i.tone === "error" && i.text === why);
    if (!this.stopping && !told) events.push(this.translator.note(why || `Claude Code ended (code ${code})`, "error"));
    events.push({ k: "meta", set: { state: "ended" } });
    this.emit(events);
    this.flush();
    this.on.exit(code, why);
  }

  line(line) {
    let m;
    try {
      m = JSON.parse(line);
    } catch {
      return; // a hook or a wrapper printed something of its own
    }
    if (m.type === "control_request") return this.asked(m);
    if (m.type === "control_cancel_request") return this.withdraw(m.request_id);
    if (m.type === "control_response") return this.answered(m.response);
    this.emit(this.translator.feed(m));
    if (m.type === "system" && m.subtype === "session_state_changed") {
      this.reportsState = true;
      if (m.state === "idle") this.release();
    } else if (m.type === "result" && !this.reportsState) { // an older Claude Code
      this.emit([{ k: "meta", set: { state: "idle" } }]);
      this.release();
    }
  }

  // ---- what claude asks

  asked(m) {
    if (m.request.subtype !== "can_use_tool") {
      this.write({ type: "control_response", response: { subtype: "error", request_id: m.request_id, error: `not supported: ${m.request.subtype}` } });
      return;
    }
    this.requests.set(m.request_id, m.request);
    const ask = describe(m.request_id, m.request, this.opts.cwd);
    if (ask.kind === "edit") ask.diff = editPreview(ask.tool, m.request.input);
    const events = [{ k: "ask", ask }];
    if (ask.toolId) events.push({ k: "patch", id: `tool:${ask.toolId}`, set: { state: "waiting" } });
    this.emit(events);
    this.flush();
  }

  withdraw(id) {
    if (!this.requests.delete(id)) return;
    this.emit([{ k: "askEnd", id }]);
  }

  /** The person's answer to an ask. Throws when it is no longer waiting, so a late click is never lost quietly. */
  answer(id, answer) {
    const request = this.requests.get(id);
    if (!request) throw new Error("That was already answered");
    this.requests.delete(id);
    this.write({ type: "control_response", response: { subtype: "success", request_id: id, response: reply(request, answer) } });
    const events = [{ k: "askEnd", id }];
    if (!answer.allow) this.translator.declined.add(`tool:${request.tool_use_id}`);
    if (request.tool_use_id && answer.allow) events.push({ k: "patch", id: `tool:${request.tool_use_id}`, set: { state: "running" } });
    this.emit(events);
    this.flush();
  }

  // ---- what the person asks

  control(request) {
    const id = randomUUID();
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.controls.delete(id);
        reject(new Error("Claude Code did not answer"));
      }, CONTROL_MS);
      this.controls.set(id, { resolve, reject, timer });
      this.write({ type: "control_request", request_id: id, request });
    });
  }

  answered(r) {
    const waiting = this.controls.get(r.request_id);
    if (!waiting) return; // claude also repeats our own answers
    this.controls.delete(r.request_id);
    clearTimeout(waiting.timer);
    if (r.subtype === "success") waiting.resolve(r.response);
    else waiting.reject(new Error(r.error ?? "Claude Code refused"));
  }

  /**
   * Sends the person's words. id: a uuid the caller made, so that sending the same message twice (a retry
   * after a lost connection) is one message. hold: only once the current turn has ended.
   */
  send({ id, text, images = [], hold = false }) {
    if (this.conversation.get(`user:${id}`)) return;
    if (this.conversation.meta.state === "ended") throw new Error("This conversation has ended");
    const content = images.map((path) => {
      const type = IMAGES[extname(path).toLowerCase()];
      if (!type) throw new Error(`Not an image Claude can read: ${path}`);
      return { type: "image", source: { type: "base64", media_type: type, data: readFileSync(path).toString("base64") } };
    });
    if (text) content.push({ type: "text", text });
    if (!content.length) throw new Error("Nothing to send");
    const message = { type: "user", uuid: id, message: { role: "user", content: images.length ? content : text } };
    const wait = hold && this.busy();
    this.emit([{ k: "item", item: { id: `user:${id}`, kind: "user", text, images: images.length, state: wait ? "held" : "sending" } }]);
    if (wait) this.held.push(message);
    else this.deliver(message);
    this.flush();
  }

  /** Takes back a message that is still held here. Returns its words. */
  unsend(id) {
    const i = this.held.findIndex((m) => m.uuid === id);
    if (i < 0) throw new Error("Claude already has that message");
    this.held.splice(i, 1);
    const { text } = this.conversation.get(`user:${id}`);
    this.emit([{ k: "drop", id: `user:${id}` }]);
    this.flush();
    return text;
  }

  release() {
    const next = this.held.shift();
    if (!next) return;
    this.emit([{ k: "patch", id: `user:${next.uuid}`, set: { state: "sending" } }]);
    this.deliver(next);
  }

  // Busy from now, not from when claude says so: a message held a moment later must wait for this one.
  deliver(message) {
    if (!this.busy()) this.emit([{ k: "meta", set: { state: "running" } }]);
    this.write(message);
  }

  busy() {
    return this.conversation.meta.state === "running" || this.conversation.meta.state === "requires_action";
  }

  async interrupt() {
    if (this.busy()) await this.control({ subtype: "interrupt" });
  }

  async setMode(mode) {
    await this.control({ subtype: "set_permission_mode", mode });
    this.emit([{ k: "meta", set: { mode } }]);
  }

  async setModel(model) {
    await this.control({ subtype: "set_model", model });
    this.emit([{ k: "meta", set: { model } }]);
  }

  /** Ends claude: its input closes, and it is stopped if it has not gone in 3 seconds. */
  stop() {
    if (!this.child || this.stopping) return;
    this.stopping = true;
    this.child.stdin.end();
    setTimeout(() => this.child.kill("SIGTERM"), 3000).unref();
  }

  write(message) {
    if (this.child?.stdin.writable) this.child.stdin.write(`${JSON.stringify(message)}\n`);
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
