// The adapter for Claude Code: `claude` over stream-json. session.js says what an adapter is.

import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, readdirSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { ClaudeTranslator, history } from "../claude.js";
import { describe, reply } from "../asks.js";
import { editPreview } from "./preview.js";

const CONTROL_MS = 15000;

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

export class ClaudeAgent {
  constructor(host, opts) {
    this.host = host;
    this.opts = opts;
    this.session = opts.resume ?? randomUUID();
    this.requests = new Map(); // what claude asked and still waits for: request id -> request
    this.controls = new Map(); // what we asked claude: request id -> {resolve, reject, timer}
    this.translator = new ClaudeTranslator({ cwd: opts.cwd, onResult: (id, text) => host.full.set(id, text) });
  }

  history() {
    const path = this.opts.resume && transcriptPath(this.opts.resume);
    if (!path) return [];
    const lines = parseLines(readFileSync(path, "utf8"));
    const events = history(lines, this.translator);
    const title = lines.findLast((l) => l.type === "custom-title" || l.type === "ai-title");
    if (title) events.push({ k: "meta", set: { title: title.customTitle ?? title.aiTitle } });
    return events;
  }

  command() {
    const [program, ...rest] = this.opts.argv ?? ["claude"];
    // Without what an outer Claude Code tells its own children: this one is nobody's child.
    const env = Object.fromEntries(Object.entries(process.env).filter(([name]) => !OUTER.test(name)));
    env.CLAUDE_CODE_EMIT_SESSION_STATE_EVENTS = "1";
    return { argv: [program, ...rest, ...claudeArgs({ ...this.opts, session: this.session })], env };
  }

  started() {
    const { host } = this;
    this.control({ subtype: "initialize" }).then((r) => {
      host.emit([{ k: "meta", set: {
        state: host.conversation.meta.state === "starting" ? "idle" : host.conversation.meta.state,
        commands: (r?.commands ?? []).map((c) => ({ name: c.name, description: c.description ?? "", hint: c.argumentHint ?? "" })),
        models: (r?.models ?? []).map((m) => ({ value: m.value, name: m.displayName ?? m.value, description: m.description ?? "" })),
      } }]);
    }, (e) => { if (!this.gone) host.emit([this.translator.note(`Claude Code did not start: ${e.message}`, "error")]); });
  }

  ended() {
    this.gone = true;
    for (const { reject, timer } of this.controls.values()) {
      clearTimeout(timer);
      reject(new Error("Claude Code has ended"));
    }
    this.controls.clear();
    this.requests.clear();
  }

  line(line) {
    let m;
    try {
      m = JSON.parse(line);
    } catch {
      return; // a hook or a wrapper printed something of its own
    }
    if (!m) return;
    if (m.type === "control_request") return this.asked(m);
    if (m.type === "control_cancel_request") return this.withdraw(m.request_id);
    if (m.type === "control_response") return this.answered(m.response);
    this.host.emit(this.translator.feed(m));
    if (m.type === "system" && m.subtype === "session_state_changed") {
      this.reportsState = true;
      if (m.state === "idle") this.host.release();
    } else if (m.type === "result" && !this.reportsState) { // an older Claude Code
      this.host.emit([{ k: "meta", set: { state: "idle" } }]);
      this.host.release();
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
    this.host.emit(events);
    this.host.flush();
  }

  withdraw(id) {
    if (!this.requests.delete(id)) return;
    this.host.emit([{ k: "askEnd", id }]);
  }

  answer(id, answer) {
    const request = this.requests.get(id);
    if (!request) throw new Error("That was already answered");
    this.requests.delete(id);
    this.write({ type: "control_response", response: { subtype: "success", request_id: id, response: reply(request, answer) } });
    const events = [{ k: "askEnd", id }];
    if (!answer.allow) this.translator.declined.add(`tool:${request.tool_use_id}`);
    if (request.tool_use_id && answer.allow) events.push({ k: "patch", id: `tool:${request.tool_use_id}`, set: { state: "running" } });
    this.host.emit(events);
    this.host.flush();
  }

  // ---- what we ask claude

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

  deliver({ id, text, images }) {
    const blocks = images.map(({ type, data }) => ({ type: "image", source: { type: "base64", media_type: type, data } }));
    if (text) blocks.push({ type: "text", text });
    this.write({ type: "user", uuid: id, message: { role: "user", content: images.length ? blocks : text } });
  }

  interrupt() {
    return this.control({ subtype: "interrupt" });
  }

  async setMode(mode) {
    await this.control({ subtype: "set_permission_mode", mode });
    this.host.emit([{ k: "meta", set: { mode } }]);
  }

  async setModel(model) {
    await this.control({ subtype: "set_model", model });
    this.host.emit([{ k: "meta", set: { model } }]);
  }

  write(message) {
    this.host.write(JSON.stringify(message));
  }
}
