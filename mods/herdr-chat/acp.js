// The Agent Client Protocol (agentclientprotocol.com, version 1) as agy speaks it, as conversation events
// (conversation.js). Pure. agy's tools get the names and inputs of Claude Code's that do the same, so the rest
// of the chat has one set of them to know.

import { describe, shortPath, toolTitle } from "./asks.js";
import { RESULT_SHOWN, clipResult } from "./claude.js";
import { diffLines, hunks } from "./diff.js";

/** {name, title, input} for a tool call, as conversation items have them. */
export function toolOf(call, cwd) {
  const { name = "", kind, title = "" } = call;
  const a = call.rawInput ?? {};
  const path = call.locations?.[0]?.path ?? a.Path;
  const as = (known, input, words = toolTitle(known, input, cwd)) => ({ name: known, title: words, input });
  if (a.ArtifactMetadata) { // a document of its own, kept outside the project
    const file = String(path ?? "notes").split("/").pop().replace(/\.md$/, "").replace(/_/g, " ");
    return as("Artifact", { file_path: path }, a.ArtifactMetadata.RequestFeedback ? "Write down the plan" : `Write its ${file}`);
  }
  switch (name) {
    case "run_command": return as("Bash", { command: a.CommandLine ?? title, ...(a.toolSummary ? { description: a.toolSummary } : {}) });
    case "ask_question": return as("AskUserQuestion", { questions: a.questions ?? [] });
    case "invoke_subagent": return as("Agent", { description: a.Role, prompt: a.Prompt });
    case "call_mcp_tool": return as(`mcp__${a.ServerName}__${a.ToolName}`, a.Arguments ?? {});
  }
  if (kind === "execute") return as("Bash", { command: title });
  if (path && kind === "read") return as("Read", { file_path: path });
  if (path && kind === "edit") return as(/write|create/.test(name) ? "Write" : "Edit", { file_path: path });
  if (path && (kind === "delete" || kind === "move")) return as("Edit", { file_path: path }, `${kind === "move" ? "Move" : "Delete"} ${shortPath(path, cwd)}`);
  if (kind === "search") return as("Grep", a, title || "Search files");
  if (kind === "fetch") return as("WebFetch", a, title || "Fetch a page");
  // agy's own title for these is "Run some_tool".
  const words = (title && title !== `Run ${name}` ? title : name.replace(/_/g, " ")) || "Tool";
  return as(name || "Tool", a, words[0].toUpperCase() + words.slice(1));
}

/** The output of a finished call, without what agy puts around a command's. */
function outputOf({ rawOutput, content }) {
  const text = typeof rawOutput?.output === "string" ? rawOutput.output
    : (content ?? []).filter((c) => c.type === "content").map((c) => c.content?.text ?? `[${c.content?.type}]`).join("\n");
  return text.replace(/^Command exited with code -?\d+\.\n\nCommand output:\n/, "").replace(/\r\n/g, "\n");
}

const diffsOf = (content) => (content ?? []).filter((c) => c.type === "diff");

export class AcpTranslator {
  constructor({ cwd = "", onResult = () => {} } = {}) {
    this.cwd = cwd;
    this.onResult = onResult; // (itemId, whole text) for outputs that were cut
    this.replaying = false; // a loaded conversation is being told again
    this.stopping = false; // the person stopped the turn, so what fails now was cut short
    this.declined = new Set(); // tool items the person said no to
    this.tools = new Map(); // tool item id -> what its calls and updates have said of it
    this.unfinished = new Set(); // tool items that still run
    this.seen = new Set(); // ids of the text items made
    this.open = null; // the text being streamed: {id, kind, message}
    this.typing = null; // the person's message being told again: {id, text}
    this.plan = null; // a plan that wants a yes: {id, text}
    this.turn = 0;
    this.loose = 0;
  }

  note(text, tone = "quiet") {
    return { k: "item", item: { id: `note:${++this.loose}:${text.length}`, kind: "note", text, tone } };
  }

  /** The events one `session/update` makes. */
  feed(u) {
    if (u.sessionUpdate !== "user_message_chunk") this.typing = null;
    switch (u.sessionUpdate) {
      case "agent_message_chunk": return this.words(u, "text");
      case "agent_thought_chunk": return this.words(u, "think");
      case "user_message_chunk": return this.typed(u);
      case "tool_call": case "tool_call_update": return this.tool(u);
      case "available_commands_update":
        return [{ k: "meta", set: { commands: (u.availableCommands ?? []).map((c) => ({ name: c.name, description: c.description ?? "", hint: c.input?.hint ?? "" })) } }];
      case "config_option_update": return [{ k: "meta", set: settings(u.configOptions) }];
      case "current_mode_update": return [{ k: "meta", set: { mode: u.currentModeId } }];
      case "session_info_update": return u.title ? [{ k: "meta", set: { title: u.title } }] : [];
      case "usage_update": return [{ k: "meta", set: { context: u.used ?? 0, window: u.size ?? 0 } }];
      default: return [];
    }
  }

  // Chunks with one messageId are one message. agy leaves the id out at times: then they go on with the last.
  words(u, kind) {
    const text = u.content?.text ?? "";
    if (!text) return [];
    if (this.open?.kind === kind && (!u.messageId || this.open.message === u.messageId)) return [{ k: "delta", id: this.open.id, text }];
    const out = this.close();
    const id = `${kind}:${this.turn}:${u.messageId ?? `w${++this.loose}`}`;
    this.open = { id, kind, message: u.messageId };
    if (this.seen.has(id)) return [...out, { k: "delta", id, text }];
    this.seen.add(id);
    return [...out, { k: "item", item: { id, kind, text, done: false } }];
  }

  close() {
    if (!this.open) return [];
    const { id } = this.open;
    this.open = null;
    return [{ k: "patch", id, set: { done: true } }];
  }

  /** The person has said something: what follows is a new turn. */
  said() {
    this.turn++;
    this.plan = null;
  }

  // Only when told again: live, the window already shows the person's own words. One message comes in several
  // chunks with nothing to mark its end. In plan mode agy puts "/plan" before it as a chunk of its own.
  typed({ content }) {
    if (!this.replaying) return [];
    const text = content?.text ?? "";
    if (!this.typing) {
      this.said();
      this.typing = { id: `user:told${this.turn}`, text, images: 0 };
      const out = this.close();
      if (content?.type === "image") this.typing.images = 1;
      return [...out, { k: "item", item: { id: this.typing.id, kind: "user", text, images: this.typing.images, state: "sent" } }];
    }
    const had = this.typing;
    if (content?.type === "image") had.images++;
    else if (had.text === "/plan") had.text = text.trimStart();
    else if (text) had.text += /\s$/.test(had.text) || /^\s/.test(text) || !had.text ? text : `\n\n${text}`;
    return [{ k: "patch", id: had.id, set: { text: had.text, images: had.images } }];
  }

  tool(u) {
    const id = `tool:${u.toolCallId}`;
    const had = this.tools.get(id);
    const call = { ...had?.call };
    for (const key of ["name", "kind", "title", "rawInput", "locations"]) if (u[key] != null) call[key] = u[key];
    const look = toolOf(call, this.cwd);
    const key = JSON.stringify(look);
    this.tools.set(id, { call, key });
    const out = [];
    if (!had) {
      this.unfinished.add(id);
      out.push(...this.close(), { k: "item", item: { id, kind: "tool", ...look, state: "running" } });
    }
    const set = had && had.key !== key ? { ...look } : {};
    if (u.status === "completed" || u.status === "failed") Object.assign(set, this.finished(id, u, call));
    else if (u.status === "in_progress" && had) set.state = "running";
    // "pending" says nothing new: the request for the person's yes does.
    if (Object.keys(set).length) out.push({ k: "patch", id, set });
    return out;
  }

  finished(id, u, call) {
    this.unfinished.delete(id);
    const text = outputOf(u);
    if (text.length > RESULT_SHOWN) this.onResult(id, text);
    // Its words are all that says so when a conversation is told again.
    const no = this.declined.has(id) || /user denied permission/i.test(text);
    const cut = this.stopping || /terminated by signal or canceled/i.test(text);
    const set = { state: u.status === "completed" ? (u.rawOutput?.exit_code ? "error" : "ok") : no ? "declined" : cut ? "stopped" : "error" };
    if (set.state === "declined") return set; // its text is what agy tells the model of a no
    if (text) Object.assign(set, clipResult(text));
    const diffs = diffsOf(u.content);
    if (diffs.length && set.state === "ok") set.diff = diffs.flatMap((d) => hunks(diffLines(d.oldText ?? "", d.newText ?? "")));
    if (set.state === "ok" && call.rawInput?.ArtifactMetadata?.RequestFeedback) {
      this.plan = { id, text: diffs[0]?.newText ?? call.rawInput.Content ?? "" };
    }
    return set;
  }

  /** The turn is over, or everything saved has been told. Work left in the background counts as done. */
  ended({ stopReason = "end_turn", error = null } = {}) {
    const out = this.close();
    for (const id of this.unfinished) out.push({ k: "patch", id, set: { state: stopReason === "end_turn" && !error ? "ok" : "stopped" } });
    this.unfinished.clear();
    this.stopping = false;
    const early = { max_tokens: "it reached the most it can write", max_turn_requests: "it reached the most steps a turn can take", refusal: "the model refused" }[stopReason];
    if (error) out.push(this.note(error, "error"));
    else if (stopReason === "cancelled") out.push(this.note("Stopped"));
    else if (early) out.push(this.note(`The turn ended early: ${early}`, "error"));
    return out;
  }
}

/** What a session can be set to, and is, from its `configOptions`: null where it offers no choice. */
export function settings(options) {
  const of = (category) => {
    const o = (options ?? []).find((c) => c.type === "select" && (c.category ?? c.id) === category);
    if (!o) return [null, null];
    const all = o.options.flatMap((c) => c.options ?? [c]); // they can come in groups
    return [o.currentValue, all.map((c) => ({ value: c.value, name: c.name, description: c.description ?? "" }))];
  };
  const [model, models] = of("model"), [mode, modes] = of("mode"), [effort, efforts] = of("thought_level");
  // The chat's own word for it, which says what it does.
  return { model, models, mode, modes: modes?.map((m) => (m.value === "default" ? { ...m, name: "Ask first" } : m)) ?? null, effort, efforts };
}

/** The id of the option that sets a category ("model", "mode", "thought_level"). */
export const optionId = (options, category) => (options ?? []).find((c) => (c.category ?? c.id) === category)?.id;

/** A `session/request_permission` as a card, without the diff of an edit: `edits` says what it would change. */
export function permissionAsk(id, { toolCall, options }, cwd) {
  const look = toolOf(toolCall, cwd);
  const ask = describe(id, { tool_name: look.name, input: look.input, tool_use_id: toolCall.toolCallId }, cwd);
  // Beyond a plain yes and no.
  const choices = (options ?? []).map((o, index) => ({ index, label: o.name, kind: o.kind })).filter((o) => o.kind !== "allow_once" && o.kind !== "reject_once");
  const edits = diffsOf(toolCall.content).map((d) => ({ old_string: d.oldText ?? "", new_string: d.newText ?? "" }));
  return { ask: { ...ask, title: look.title, choices: choices.map(({ index, label }) => ({ index, label })) }, edits };
}

/** The optionId that an answer picks, or null when there is none for it. */
export function permissionOption({ options }, { allow, choice }) {
  const kinds = allow ? ["allow_once", "allow_always"] : ["reject_once", "reject_always"];
  return (options?.[choice] ?? kinds.map((k) => options?.find((o) => o.kind === k)).find(Boolean))?.optionId ?? null;
}

// ---- forms

const YES_NO = [{ value: true, label: "Yes", description: "" }, { value: false, label: "No", description: "" }];

function fields({ properties = {} } = {}) {
  return Object.entries(properties)
    .filter(([key]) => !(key.endsWith("_other") && properties[key.slice(0, -6)])) // room for other words, beside a choice
    .map(([key, p]) => {
      const from = p.items ?? p;
      const titled = from.oneOf ?? from.anyOf;
      const choices = titled ? titled.map((o) => ({ value: o.const, label: String(o.title ?? o.const), description: o.description ?? "" }))
        : from.enum ? from.enum.map((v, i) => ({ value: v, label: String(from.enumNames?.[i] ?? v), description: "" }))
          : p.type === "boolean" ? YES_NO : [];
      return { key, type: p.type, question: p.title ?? p.description ?? key, choices, other: properties[`${key}_other`] ? `${key}_other` : null };
    });
}

/** An `elicitation/create` form as the window's questions. */
export function formAsk(id, { message, requestedSchema, toolCallId }) {
  const questions = fields(requestedSchema).map((f) => ({
    question: f.question, header: "", multi: f.type === "array", options: f.choices.map(({ label, description }) => ({ label, description })),
  }));
  const plain = /^The agent has (a|\d+) questions?\.?$/.test(message ?? "");
  return { id, tool: "AskUserQuestion", toolId: toolCallId ?? null, title: questions[0]?.question ?? message, reason: plain ? null : message ?? null, kind: "questions", questions };
}

/** The labels that "A, B" names, when it is nothing but labels: they can have commas of their own. */
function labelsIn(text, labels) {
  if (labels.includes(text)) return [text];
  for (const label of labels) {
    const rest = text.startsWith(`${label}, `) && labelsIn(text.slice(label.length + 2), labels);
    if (rest) return [label, ...rest];
  }
  return null;
}

/** The form's content for the person's answers: {question: "label, label" or typed words}. Throws in words to show. */
export function formContent({ requestedSchema }, answers) {
  const content = {};
  for (const f of fields(requestedSchema)) {
    const said = answers[f.question];
    if (said === undefined) continue;
    const picked = labelsIn(said, f.choices.map((c) => c.label))?.map((label) => f.choices.find((c) => c.label === label).value);
    if (picked && (f.type === "array" || picked.length === 1)) content[f.key] = f.type === "array" ? picked : picked[0];
    else if (f.other) content[f.other] = said;
    else if (f.choices.length) throw new Error(`This takes one of its choices only: ${f.question}`);
    else if (f.type === "number" || f.type === "integer") {
      if (!said.trim() || Number.isNaN(Number(said))) throw new Error(`This takes a number: ${f.question}`);
      content[f.key] = Number(said);
    } else content[f.key] = said;
  }
  return content;
}
