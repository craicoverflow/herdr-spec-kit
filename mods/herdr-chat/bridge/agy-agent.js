// The adapter for agy (Antigravity's CLI): `agy acp`, which speaks the Agent Client Protocol. session.js says
// what an adapter is. Seen with agy 1.6.4.

import { randomUUID } from "node:crypto";
import { realpathSync } from "node:fs";
import { AcpTranslator, formAsk, formContent, optionId, permissionAsk, permissionOption, settings } from "../acp.js";
import { Rpc } from "./rpc.js";
import { editPreview } from "./preview.js";

const START_MS = 60000; // a long conversation is told again before it answers
const SET_MS = 15000;
const SIGNED_OUT = -32000;

export const HELLO = {
  protocolVersion: 1,
  clientInfo: { name: "herdr-chat", version: "1" },
  // With forms it can ask a question and wait; without them it ends its turn on one.
  clientCapabilities: { fs: { readTextFile: false, writeTextFile: false }, terminal: false, elicitation: { form: {} } },
};

const real = (path) => {
  try {
    return realpathSync(path);
  } catch {
    return path;
  }
};

export class AgyAgent {
  constructor(host, opts) {
    this.host = host;
    this.opts = opts;
    this.session = opts.resume ?? null;
    this.translator = new AcpTranslator({ cwd: real(opts.cwd), onResult: (id, text) => host.full.set(id, text) });
    this.rpc = new Rpc((line) => host.write(line), {
      request: (id, method, params) => this.asked(id, method, params),
      notice: (method, params) => {
        if (method === "session/update") this.update(params);
        else if (method === "$/cancel_request") this.withdrawn(params.requestId);
      },
    });
    this.ready = false;
    this.early = []; // messages from before it was ready
    this.turns = new Set(); // ids of the messages whose prompt it has not finished
    this.unread = []; // messages given to it mid-turn that it has not come to yet
    this.asks = new Map(); // ask id -> {kind, id (the request's), params}
    this.options = [];
  }

  history() { return []; } // agy tells it again itself: started()

  command() {
    return { argv: [...(this.opts.argv ?? ["agy"]), "acp"], env: process.env };
  }

  async started() {
    const { cwd, resume, model, effort, mode } = this.opts;
    try {
      await this.rpc.call("initialize", HELLO, START_MS);
      this.translator.replaying = Boolean(resume);
      if (resume) this.host.emit([{ k: "meta", set: { loading: true } }]);
      const made = await this.rpc.call(resume ? "session/load" : "session/new", { ...(resume ? { sessionId: resume } : {}), cwd: real(cwd), mcpServers: [] }, START_MS);
      this.session = made.sessionId ?? resume;
      this.host.emit([...(resume ? this.translator.ended({ stopReason: "told" }) : []), { k: "meta", set: { session: this.session, loading: false } }]);
      this.translator.replaying = false;
      this.took(made.configOptions);
      // The model first: what else there is to choose depends on it.
      for (const [what, category, value] of [["model", "model", model], ["effort", "thought_level", effort], ["mode", "mode", mode]]) {
        if (value) await this.set(category, value).catch((e) => this.host.emit([this.translator.note(`Could not set the ${what} to ${value}: ${e.message}`, "error")]));
      }
    } catch (e) {
      if (!this.gone) this.host.fail(e.code === SIGNED_OUT ? "agy is not signed in. Run `agy login` in a terminal, then start the chat again." : `agy did not start: ${e.message}`);
      return;
    }
    this.ready = true;
    for (const message of this.early.splice(0)) this.prompt(message);
    if (this.host.busy()) return;
    this.host.emit([{ k: "meta", set: { state: "idle" } }]);
    if (this.host.held.length) this.host.release();
    else this.offerPlan();
  }

  ended() {
    this.gone = true;
    this.rpc.close("agy has ended");
    this.asks.clear();
  }

  line(text) { this.rpc.line(text); }

  update({ sessionId, update }) {
    if (!update || (this.session && sessionId !== this.session)) return; // a helper's own steps
    const events = this.translator.feed(update);
    // A new step: it has read what the person added since the last one.
    if (this.unread.length && events.some((e) => e.k === "item")) this.read();
    this.host.emit(events);
    // Something that woke it after its turn: no end will be told.
    if (this.ready && !this.turns.size) this.host.emit(this.translator.close());
  }

  read() {
    this.host.emit(this.unread.splice(0).flatMap(({ id }) => [{ k: "last", id: `user:${id}` }, { k: "patch", id: `user:${id}`, set: { state: "sent" } }]));
  }

  // ---- the person's words

  deliver(message) {
    this.drop("plan"); // whatever they say answers it
    if (this.ready) this.prompt(message);
    else this.early.push(message);
  }

  // A prompt sent during a turn steers it: agy answers the earlier prompt at once and goes on under this one, so
  // the turn is over when no prompt is left.
  async prompt(message) {
    const { id, text, images } = message;
    const steers = this.turns.size > 0;
    this.turns.add(id);
    if (steers) this.unread.push(message);
    else this.translator.said();
    this.host.emit([...(steers ? [] : [{ k: "last", id: `user:${id}` }]), { k: "patch", id: `user:${id}`, set: { state: steers ? "queued" : "sent" } }]);
    const prompt = images.map(({ type, data }) => ({ type: "image", mimeType: type, data }));
    if (text) prompt.push({ type: "text", text });
    const end = await this.rpc.call("session/prompt", { sessionId: this.session, prompt }).catch((e) => ({ error: e.message }));
    this.turns.delete(id);
    if (!this.turns.size && !this.gone) this.over(end);
  }

  over(end) {
    for (const kind of ["permission", "form"]) this.drop(kind);
    // agy forgets what it had not come to by then, as when it is stopped or told no: that goes to it again.
    const again = this.unread.splice(0);
    this.host.emit(again.map(({ id }) => ({ k: "patch", id: `user:${id}`, set: { state: "held" } })));
    this.host.held.unshift(...again);
    this.host.emit([...this.translator.ended(end), { k: "meta", set: { state: "idle" } }]);
    if (this.host.held.length) this.host.release();
    else if (end.stopReason === "end_turn") this.offerPlan();
  }

  interrupt() {
    this.translator.stopping = true;
    if (!this.ready) { // it has heard nothing yet
      const events = this.early.splice(0).map(({ id }) => ({ k: "patch", id: `user:${id}`, set: { state: "failed", error: "Stopped before agy read this" } }));
      this.translator.stopping = false;
      this.host.emit([...events, { k: "meta", set: { state: "starting" } }]);
      return;
    }
    for (const { kind, id } of this.asks.values()) {
      if (kind === "permission") this.rpc.reply(id, { outcome: { outcome: "cancelled" } });
      else if (kind === "form") this.rpc.reply(id, { action: "cancel" });
    }
    for (const kind of ["permission", "form"]) this.drop(kind);
    this.rpc.notify("session/cancel", { sessionId: this.session });
  }

  // ---- what agy asks

  asked(id, method, params) {
    if (method === "session/request_permission") {
      const { ask, edits } = permissionAsk(`p${id}`, params, this.translator.cwd);
      if (ask.kind === "edit") {
        const [{ old_string: old, new_string: content } = {}] = edits;
        ask.diff = !edits.length ? null : old ? editPreview("MultiEdit", { file_path: ask.path, edits }) : editPreview("Write", { file_path: ask.path, content });
      }
      this.hold("permission", id, params, ask);
    } else if (method === "elicitation/create" && params.mode !== "url") this.hold("form", id, params, formAsk(`f${id}`, params));
    else this.rpc.refuse(id, -32601, `not supported: ${method}`);
  }

  hold(kind, id, params, ask) {
    this.asks.set(ask.id, { kind, id, params });
    this.host.emit([{ k: "ask", ask }, ...(ask.toolId ? [{ k: "patch", id: `tool:${ask.toolId}`, set: { state: "waiting" } }] : [])]);
    this.host.flush();
  }

  /** Lets go of every ask of a kind: nobody waits for it now. */
  drop(kind) {
    for (const [ask, a] of this.asks) if (a.kind === kind) this.end(ask);
  }

  end(ask) {
    this.asks.delete(ask);
    this.host.emit([{ k: "askEnd", id: ask }]);
  }

  withdrawn(requestId) {
    for (const [ask, { id }] of this.asks) {
      if (id !== requestId || id === null) continue;
      this.end(ask);
      this.rpc.refuse(id, -32800, "Request cancelled");
    }
  }

  // agy ends its turn on a plan and waits to be told to go on. That is a question, so it gets a card.
  offerPlan() {
    const { plan } = this.translator;
    if (!plan) return;
    this.translator.plan = null;
    this.hold("plan", null, null, { id: `plan:${plan.id}`, tool: "Artifact", toolId: null, title: "Approve this plan?", reason: null, kind: "plan", plan: plan.text });
  }

  async answer(ask, answer) {
    const asked = this.asks.get(ask);
    if (!asked) throw new Error("That was already answered");
    const { kind, id, params } = asked;
    const words = answer.typed ? answer.message : null;
    const events = [];
    if (kind === "plan") {
      if (answer.allow) await this.setMode({ acceptEdits: "accept-edits" }[answer.mode] ?? answer.mode);
      if (!this.asks.has(ask)) throw new Error("That was already answered");
      this.end(ask);
      if (answer.allow) {
        this.host.send({ id: randomUUID(), text: "I approve the plan. Go ahead." });
      } else if (words) this.host.send({ id: randomUUID(), text: words });
      this.host.flush();
      return;
    }
    if (kind === "form") {
      const content = answer.allow ? formContent(params, answer.answers ?? {}) : null; // it throws: the card stays
      this.rpc.reply(id, answer.allow ? { action: "accept", content } : { action: "decline" });
      // agy doesn't tell the answer back.
      const said = Object.entries(answer.answers ?? {}).map(([q, a], _i, all) => (all.length > 1 ? `${q} ${a}` : a)).join("\n");
      if (params.toolCallId) events.push({ k: "patch", id: `tool:${params.toolCallId}`, set: { state: "running", result: answer.allow ? said : "Skipped", more: 0 } });
    } else {
      const optionId = permissionOption(params, answer);
      this.rpc.reply(id, { outcome: optionId === null ? { outcome: "cancelled" } : { outcome: "selected", optionId } });
      const tool = `tool:${params.toolCall.toolCallId}`;
      if (!answer.allow) this.translator.declined.add(tool);
      else events.push({ k: "patch", id: tool, set: { state: "running" } });
    }
    this.end(ask);
    this.host.emit(events);
    // A "no" has no room for words, and ends agy's turn: they follow it as a message.
    if (kind === "permission" && !answer.allow && words) this.host.send({ id: randomUUID(), text: words });
    this.host.flush();
  }

  // ---- settings

  took(options) {
    if (!options) return;
    this.options = options;
    this.host.emit([{ k: "meta", set: settings(options) }]);
  }

  async set(category, value) {
    const configId = optionId(this.options, category);
    if (!configId) throw new Error("agy does not offer that");
    const { configOptions } = await this.rpc.call("session/set_config_option", { sessionId: this.session, configId, value }, SET_MS);
    this.took(configOptions);
  }

  setMode(mode) { return this.set("mode", mode); }

  setModel(model) { return this.set("model", model); }

  setEffort(effort) { return this.set("thought_level", effort); }
}
