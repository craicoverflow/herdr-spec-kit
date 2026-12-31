// Stands in for `claude -p` over stream-json, as Claude Code 2.1.358 was seen to behave. What a message says picks
// what happens: "edit" asks to edit a file, "ask" asks a question, "slow" runs until it is interrupted or
// steered, "crash" exits, "long" returns a long output; anything else is answered in three pieces.

import { createInterface } from "node:readline";

const out = (m) => process.stdout.write(`${JSON.stringify(m)}\n`);
const args = process.argv.slice(2);
process.stdout.write("null\n"); // as a hook of the person's own can print anything
const session = args[args.indexOf("--resume") + 1] && args.includes("--resume") ? args[args.indexOf("--resume") + 1] : args[args.indexOf("--session-id") + 1];
let n = 0, turn = null;
const waiting = new Map();
const steered = [];
const state = (s) => out({ type: "system", subtype: "session_state_changed", state: s });
const life = (uuid, s) => out({ type: "command_lifecycle", command_uuid: uuid, state: s });
const event = (e) => out({ type: "stream_event", parent_tool_use_id: null, event: e });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function say(...pieces) {
  const id = `msg_${++n}`;
  event({ type: "message_start", message: { id, usage: { input_tokens: 10, cache_read_input_tokens: 90 } } });
  event({ type: "content_block_start", index: 0, content_block: { type: "text", text: "" } });
  for (const text of pieces) {
    event({ type: "content_block_delta", index: 0, delta: { type: "text_delta", text } });
    await sleep(5);
  }
  out({ type: "assistant", parent_tool_use_id: null, message: { id, content: [{ type: "text", text: pieces.join("") }] } });
  event({ type: "content_block_stop", index: 0 });
}

async function call(name, input, ask) {
  const id = `msg_${++n}`, tool = `toolu_${n}`;
  event({ type: "message_start", message: { id, usage: { input_tokens: 10 } } });
  event({ type: "content_block_start", index: 0, content_block: { type: "tool_use", id: tool, name, input: {} } });
  out({ type: "assistant", parent_tool_use_id: null, message: { id, content: [{ type: "tool_use", id: tool, name, input }] } });
  event({ type: "content_block_stop", index: 0 });
  if (!ask) return { tool, answer: null };
  state("requires_action");
  const request_id = `req_${n}`;
  const answer = await new Promise((resolve) => {
    waiting.set(request_id, resolve);
    out({ type: "control_request", request_id, request: { subtype: "can_use_tool", tool_name: name, input, tool_use_id: tool, permission_suggestions: [{ type: "setMode", mode: "acceptEdits", destination: "session" }] } });
  });
  state("running");
  return { tool, answer };
}

const result = (tool, content, is_error = false, tool_use_result) =>
  out({ type: "user", parent_tool_use_id: null, message: { role: "user", content: [{ type: "tool_result", tool_use_id: tool, content, is_error }] }, tool_use_result });

async function run(m) {
  const text = typeof m.message.content === "string" ? m.message.content : m.message.content.map((b) => b.text ?? `[${b.type}]`).join(" ");
  turn = { stop: false };
  state("running");
  life(m.uuid, "queued");
  life(m.uuid, "started");
  out({ type: "system", subtype: "init", session_id: session, model: "fake", permissionMode: "default", cwd: process.cwd() });
  if (text.includes("crash")) {
    process.stderr.write("the fake crashed\n");
    process.exit(3);
  }
  if (text.includes("edit")) {
    const { tool, answer } = await call("Edit", { file_path: `${process.cwd()}/a.txt`, old_string: "two", new_string: "2" }, true);
    result(tool, answer.behavior === "allow" ? "edited" : answer.message, answer.behavior !== "allow",
      answer.behavior === "allow" ? { structuredPatch: [{ oldStart: 1, newStart: 1, lines: [" one", "-two", "+2"] }] } : undefined);
  } else if (text.includes("ask")) {
    const { tool, answer } = await call("AskUserQuestion", { questions: [{ question: "Tea?", options: [{ label: "Yes" }, { label: "No" }] }] }, true);
    result(tool, JSON.stringify(answer.updatedInput?.answers ?? null));
  } else if (text.includes("long")) {
    const { tool } = await call("Bash", { command: "seq" });
    result(tool, "x".repeat(9000) + "END");
  } else if (text.includes("slow")) {
    const { tool } = await call("Bash", { command: "sleep 100", description: "Wait" });
    while (!turn.stop && !steered.length) await sleep(5);
    if (!turn.stop) {
      result(tool, "done");
      for (const s of steered.splice(0)) life(s.uuid, "started");
    }
  }
  if (turn.stop) {
    out({ type: "result", subtype: "error_during_execution", is_error: true, terminal_reason: "aborted_tools" });
  } else {
    await say("You said: ", text, ".");
    out({ type: "result", subtype: "success", is_error: false, terminal_reason: "completed", total_cost_usd: 0.01, modelUsage: { fake: { contextWindow: 200000 } } });
  }
  turn = null;
  state("idle");
}

const queue = [];
let running = false;
async function pump() {
  if (running) return;
  running = true;
  while (queue.length) await run(queue.shift());
  running = false;
}

const lines = createInterface({ input: process.stdin });
lines.on("line", (line) => {
  const m = JSON.parse(line);
  if (m.type === "user") {
    if (turn) {
      life(m.uuid, "queued");
      steered.push(m);
    } else {
      queue.push(m);
      pump();
    }
  } else if (m.type === "control_response") {
    waiting.get(m.response.request_id)?.(m.response.response);
    waiting.delete(m.response.request_id);
  } else if (m.type === "control_request") {
    const ok = (response) => out({ type: "control_response", response: { subtype: "success", request_id: m.request_id, response } });
    if (m.request.subtype === "initialize") ok({ commands: [{ name: "compact", description: "Compact" }], models: [{ value: "fake", displayName: "Fake" }] });
    else if (m.request.subtype === "interrupt") {
      if (turn) turn.stop = true;
      ok({ still_queued: [] });
    } else if (m.request.subtype === "set_model" && m.request.model === "none") {
      out({ type: "control_response", response: { subtype: "error", request_id: m.request_id, error: "no such model" } });
    } else ok({});
  }
});
lines.on("close", () => process.exit(0));
