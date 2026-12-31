// Claude Code's stream-json, and its saved transcripts, as conversation events (conversation.js). Pure.

import { toolTitle } from "./asks.js";
import { fromPatch } from "./diff.js";

export const RESULT_SHOWN = 4000; // characters of a tool's output kept in the conversation; the rest on demand

/** A tool result's content as text. */
export function resultText(content) {
  if (typeof content === "string") return content;
  if (!Array.isArray(content)) return content == null ? "" : JSON.stringify(content);
  return content.map((c) => (c.type === "text" ? c.text : c.type === "image" ? "[image]" : JSON.stringify(c))).join("\n");
}

/** {result, more}: the end of a long output, which says how it went, and how many characters came before. */
export function clipResult(text) {
  return text.length <= RESULT_SHOWN ? { result: text, more: 0 } : { result: text.slice(-RESULT_SHOWN), more: text.length - RESULT_SHOWN };
}

const contextOf = (u) => (u.input_tokens ?? 0) + (u.cache_creation_input_tokens ?? 0) + (u.cache_read_input_tokens ?? 0);

export class ClaudeTranslator {
  constructor({ cwd = "", onResult = () => {} } = {}) {
    this.cwd = cwd;
    this.onResult = onResult; // (itemId, whole text) for outputs that were cut
    this.message = null; // the message being streamed: {id, open: Map(index -> {type, itemId})}
    this.unfinished = new Set(); // items that a stopped turn leaves behind
    this.declined = new Set(); // tool items the person said no to
    this.steps = new Map(); // a helper's tool item -> its calls so far
    this.loose = 0;
  }

  /** The events one line of Claude Code's output makes. Control messages are the bridge's. */
  feed(m) {
    switch (m.type) {
      case "system": return this.system(m);
      case "stream_event": return m.parent_tool_use_id ? [] : this.stream(m.event);
      case "assistant": return this.assistant(m);
      case "user": return this.user(m);
      case "command_lifecycle": return this.lifecycle(m);
      case "rate_limit_event": return [{ k: "meta", set: { limits: m.rate_limit_info?.unifiedWindows ?? null, limitStatus: m.rate_limit_info?.status ?? null } }];
      case "result": return this.result(m);
      default: return [];
    }
  }

  system(m) {
    switch (m.subtype) {
      case "init":
        return [{ k: "meta", set: { session: m.session_id, model: m.model, mode: m.permissionMode, cwd: m.cwd, version: m.claude_code_version ?? null } }];
      case "session_state_changed":
        return [{ k: "meta", set: { state: m.state } }];
      case "status":
        return [{ k: "meta", set: { compacting: m.status === "compacting", ...(m.permissionMode ? { mode: m.permissionMode } : {}) } }];
      case "compact_boundary":
        return [this.note("Earlier conversation summarised to free up context")];
      default:
        return [];
    }
  }

  note(text, tone = "quiet") {
    return { k: "item", item: { id: `note:${++this.loose}:${text.length}`, kind: "note", text, tone } };
  }

  stream(e) {
    if (e.type === "message_start") {
      this.message = { id: e.message.id, open: new Map() };
      return [{ k: "meta", set: { context: contextOf(e.message.usage ?? {}) } }];
    }
    if (!this.message) return [];
    if (e.type === "content_block_start") {
      const b = e.content_block;
      if (b.type === "text" || b.type === "thinking") {
        const id = `${this.message.id}:${e.index}`;
        const kind = b.type === "text" ? "text" : "think";
        this.message.open.set(e.index, { type: b.type, id });
        this.unfinished.add(id);
        return [{ k: "item", item: { id, kind, text: b.text ?? b.thinking ?? "", done: false } }];
      }
      if (b.type === "tool_use") {
        const id = `tool:${b.id}`;
        this.message.open.set(e.index, { type: b.type, id });
        this.unfinished.add(id);
        return [{ k: "item", item: { id, kind: "tool", name: b.name, title: toolTitle(b.name, {}, this.cwd), input: {}, state: "preparing" } }];
      }
      return [];
    }
    const block = this.message.open.get(e.index);
    if (!block) return [];
    if (e.type === "content_block_delta") {
      const text = e.delta.text ?? e.delta.thinking;
      return text ? [{ k: "delta", id: block.id, text }] : [];
    }
    if (e.type === "content_block_stop") {
      this.message.open.delete(e.index);
      if (block.type === "tool_use") return [];
      this.unfinished.delete(block.id);
      return [{ k: "patch", id: block.id, set: { done: true } }];
    }
    return [];
  }

  // Each block arrives whole here, just before its stream stops: this is the text that counts.
  assistant(m) {
    if (m.parent_tool_use_id) return this.helper(m);
    const out = [];
    for (const b of m.message.content ?? []) {
      if (b.type === "tool_use") {
        const id = `tool:${b.id}`;
        this.unfinished.add(id);
        out.push({ k: "item", item: { id, kind: "tool", name: b.name, title: toolTitle(b.name, b.input, this.cwd), input: b.input, state: "running" } });
        continue;
      }
      const text = b.type === "text" ? b.text : b.type === "thinking" ? b.thinking : null;
      if (text === null) continue;
      const open = this.message?.id === m.message.id
        ? [...this.message.open.values()].find((o) => o.type === b.type) : null;
      if (open) out.push({ k: "patch", id: open.id, set: { text } });
      else if (text) out.push({ k: "item", item: { id: `${m.message.id}:w${++this.loose}`, kind: b.type === "text" ? "text" : "think", text, done: true } });
    }
    if (m.error) out.push(this.note(resultText(m.message.content) || String(m.error), "error"));
    return out;
  }

  // A helper's own calls show as a count and its latest step on the call that started it.
  helper(m) {
    const id = `tool:${m.parent_tool_use_id}`;
    const calls = (m.message.content ?? []).filter((b) => b.type === "tool_use");
    if (!calls.length) return [];
    const steps = (this.steps.get(id) ?? 0) + calls.length;
    this.steps.set(id, steps);
    const last = calls[calls.length - 1];
    return [{ k: "patch", id, set: { steps, last: toolTitle(last.name, last.input, this.cwd) } }];
  }

  user(m) {
    if (m.parent_tool_use_id) return [];
    const content = m.message.content;
    const out = [];
    for (const b of Array.isArray(content) ? content : []) {
      if (b.type !== "tool_result") continue;
      const id = `tool:${b.tool_use_id}`;
      this.unfinished.delete(id);
      const text = resultText(b.content);
      if (text.length > RESULT_SHOWN) this.onResult(id, text);
      const set = { state: !b.is_error ? "ok" : this.declined.has(id) ? "declined" : "error", ...clipResult(text) };
      const how = m.tool_use_result ?? m.toolUseResult;
      if (how?.structuredPatch?.length) set.diff = fromPatch(how.structuredPatch);
      else if (how?.type === "create" && typeof how.content === "string") {
        set.diff = how.content.replace(/\n$/, "").split("\n").map((line, i) => ({ kind: "add", text: line, new: i + 1 }));
      }
      out.push({ k: "patch", id, set });
    }
    return out;
  }

  // What became of a message the person sent, by the uuid it was sent with.
  lifecycle(m) {
    const id = `user:${m.command_uuid}`;
    if (m.state === "queued") return [{ k: "patch", id, set: { state: "queued" } }];
    if (m.state === "started") return [{ k: "last", id }, { k: "patch", id, set: { state: "sent" } }];
    return [];
  }

  result(m) {
    const out = [];
    for (const id of this.unfinished) {
      out.push({ k: "patch", id, set: id.startsWith("tool:") ? { state: "stopped" } : { done: true } });
    }
    this.unfinished.clear();
    this.message = null;
    const usage = Object.values(m.modelUsage ?? {});
    out.push({ k: "meta", set: { cost: m.total_cost_usd ?? null, ...(usage.length ? { window: Math.max(...usage.map((u) => u.contextWindow ?? 0)) } : {}) } });
    if (String(m.terminal_reason ?? "").startsWith("aborted")) out.push(this.note("Stopped"));
    else if (m.is_error || (m.subtype && m.subtype !== "success")) {
      out.push(this.note(m.errors?.join("\n") || m.result || `The turn ended early (${m.terminal_reason ?? m.subtype})`, "error"));
    }
    return out;
  }
}

/** The words of a saved user line, or null when it is not something the person typed. */
export function typedText(line) {
  if (line.type !== "user" || line.isMeta || line.isSidechain || line.isCompactSummary || line.isSynthetic) return null;
  const c = line.message?.content;
  const text = typeof c === "string" ? c : Array.isArray(c) && !c.some((b) => b.type === "tool_result")
    ? c.filter((b) => b.type === "text").map((b) => b.text).join("\n") : null;
  if (!text) return null;
  const command = /<command-name>(.*?)<\/command-name>/s.exec(text);
  if (command) return `${command[1]} ${/<command-args>(.*?)<\/command-args>/s.exec(text)?.[1] ?? ""}`.trim();
  return /^<(local-command-|task-notification|system-reminder|bash-)|^\[Request interrupted/.test(text.trim()) ? null : text;
}

/**
 * The lines of the branch a saved transcript ends on, in file order. A rewound session keeps its abandoned
 * branches in the file. The chain runs through every type of line, attachments included. Calls made side by
 * side are siblings, so a message's other blocks and the results of any call that is kept are kept too.
 */
export function currentBranch(lines) {
  const main = lines.filter((l) => (l.type === "user" || l.type === "assistant" || l.type === "system") && l.uuid && !l.isSidechain);
  const byId = new Map(lines.filter((l) => l.uuid).map((l) => [l.uuid, l]));
  const keep = new Set();
  for (let at = main.filter((l) => l.type !== "system").pop(); at && !keep.has(at.uuid);) {
    keep.add(at.uuid);
    at = byId.get(at.parentUuid ?? at.logicalParentUuid);
  }
  const messages = new Set(main.filter((l) => keep.has(l.uuid) && l.type === "assistant").map((l) => l.message.id));
  const calls = new Set();
  for (const l of main) {
    if (l.type !== "assistant" || !messages.has(l.message.id)) continue;
    keep.add(l.uuid);
    for (const b of l.message.content ?? []) if (b.type === "tool_use") calls.add(b.id);
  }
  return main.filter((l) => keep.has(l.uuid)
    || (l.type === "user" && Array.isArray(l.message.content) && l.message.content.some((b) => b.type === "tool_result" && calls.has(b.tool_use_id))));
}

/** Events that rebuild the conversation a saved transcript (its parsed lines) holds. */
export function history(lines, translator) {
  const out = [];
  for (const line of currentBranch(lines)) {
    const text = typedText(line);
    if (text !== null) {
      out.push({ k: "item", item: { id: `user:${line.uuid}`, kind: "user", text, images: countImages(line), state: "sent" } });
    } else if (line.type === "system") {
      if (line.subtype === "compact_boundary") out.push(...translator.system(line));
    } else {
      out.push(...translator.feed(line));
    }
  }
  // Nothing in a saved transcript is still running.
  for (const id of translator.unfinished) if (id.startsWith("tool:")) out.push({ k: "patch", id, set: { state: "stopped" } });
  translator.unfinished.clear();
  return out;
}

const countImages = (line) => (Array.isArray(line.message.content) ? line.message.content.filter((b) => b.type === "image").length : 0);
