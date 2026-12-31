// Stands in for `agy acp`, as agy 1.6.4 was seen to behave. What a message says picks what happens: "edit" asks to
// edit a file, "ask" asks a question, "slow" runs until it is stopped or steered ("slow and deaf": stopped), "fail" runs a command that fails,
// "plan" writes a plan and ends its turn on it, "quota" is refused, "crash" exits; anything else is answered in
// three pieces. With "signed-out" as its first argument it has no account.

import { readFileSync, writeFileSync } from "node:fs";
import { createInterface } from "node:readline";

const args = process.argv.slice(2);
const signedOut = args[0] === "signed-out";
if (args.includes("conversations")) {
  console.log(`Saved conversations: 2 (total 1.0 MB)

ID                                    SIZE      MODIFIED          STATUS  TITLE
11111111-1111-1111-1111-111111111111  1.0 MB    2026-12-31 20:23  idle    Was active once
22222222-2222-2222-2222-222222222222  480.0 KB  2026-12-31 20:27  active  Open in a terminal`);
  process.exit(0);
}

const out = (m) => process.stdout.write(`${JSON.stringify({ jsonrpc: "2.0", ...m })}\n`);
process.stdout.write("null\n"); // as a hook of the person's own can print anything
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let session = null, cwd = null, forms = false, steps = 0, asked = 0, turn = null;
const waiting = new Map();
const set = { model: "fast", thought_level: "high", mode: "default" };
const options = () => [
  { id: "model", name: "Model", category: "model", type: "select", currentValue: set.model, options: [{ value: "fast", name: "Fast" }, { value: "deep", name: "Deep" }] },
  { id: "thinking", name: "Thinking", category: "thought_level", type: "select", currentValue: set.thought_level, options: [{ value: "low", name: "Low" }, { value: "high", name: "High" }] },
  { id: "mode", name: "Mode", category: "mode", type: "select", currentValue: set.mode, options: ["default", "accept-edits", "auto", "plan"].map((value) => ({ value, name: value, description: `About ${value}` })) },
];

const update = (u) => out({ method: "session/update", params: { sessionId: session, update: u } });
const request = (method, params) => new Promise((resolve) => {
  const id = String(++asked);
  waiting.set(id, resolve);
  out({ id, method, params: { sessionId: session, ...params } });
});

async function say(...pieces) {
  const messageId = `step-${++steps}`;
  for (const text of pieces) {
    update({ sessionUpdate: "agent_message_chunk", content: { type: "text", text }, messageId });
    await sleep(5);
  }
}

/** Announces a call, as agy does: whole, then again with each change. */
function call(name, kind, title, rawInput, more = {}) {
  const base = { toolCallId: `call_${++steps}`, name, args: rawInput, kind, title, rawInput, ...more };
  update({ sessionUpdate: "tool_call", ...base, status: "in_progress" });
  return { base, now: (status, rest = {}) => update({ sessionUpdate: "tool_call_update", ...base, status, ...rest }) };
}

async function permit(tool, content) {
  tool.now("pending");
  const answer = await request("session/request_permission", {
    toolCall: { ...tool.base, status: "pending", ...(content ? { content } : {}) },
    options: [{ optionId: "allow", name: "Allow", kind: "allow_once" }, { optionId: "deny", name: "Deny", kind: "reject_once" }],
  });
  return answer.outcome;
}

async function run(text) {
  if (text.includes("crash")) {
    process.stderr.write("the fake crashed\n");
    process.exit(3);
  }
  if (text.includes("edit")) {
    const path = `${cwd}/a.txt`;
    const tool = call("edit_file", "edit", "File a.txt", { Path: path, Target: "two", Replacement: "2" }, { locations: [{ path }] });
    const outcome = await permit(tool, [{ type: "diff", path, oldText: "two", newText: "2" }]);
    if (outcome.optionId === "allow") {
      const before = readFileSync(path, "utf8"), after = before.replace("two", "2");
      writeFileSync(path, after);
      tool.now("in_progress");
      tool.now("completed", { rawOutput: {}, content: [{ type: "diff", path, oldText: before, newText: after }] });
    } else { // a "no" ends the turn, and what was sent since is forgotten
      tool.now("failed", { content: [{ type: "content", content: { type: "text", text: "User denied permission to edit" } }] });
      return sleep(20);
    }
  } else if (text.includes("ask")) {
    const questions = [{ question: "Tea?", options: ["Yes", "No, thanks"], is_multi_select: false }];
    const tool = call("ask_question", "other", "Run ask_question", { questions });
    if (forms) {
      tool.now("pending");
      const answer = await request("elicitation/create", { toolCallId: tool.base.toolCallId, mode: "form", message: "The agent has a question.", requestedSchema: { type: "object", properties: {
        q1: { type: "string", title: "Tea?", oneOf: [{ const: "1", title: "Yes" }, { const: "2", title: "No, thanks" }] }, q1_other: { type: "string", title: "Other" } } } });
      tool.now("completed");
      return say(JSON.stringify(answer));
    }
  } else if (text.includes("fail")) {
    const tool = call("run_command", "execute", "ls nope", { CommandLine: "ls nope", toolSummary: "List nope" });
    const output = "Command exited with code 1.\n\nCommand output:\nls: nope: No such file\r\n";
    tool.now("completed", { rawOutput: { output, exit_code: 1 }, content: [{ type: "content", content: { type: "text", text: output } }] });
  } else if (text.startsWith("plan")) {
    const path = "/home/u/.gemini/antigravity-cli/brain/s/implementation_plan.md";
    const tool = call("write_file", "edit", `File ${path}`, { Path: path, Content: "# The plan\n", ArtifactMetadata: { RequestFeedback: true, UserFacing: true } }, { locations: [{ path }] });
    tool.now("completed", { rawOutput: {}, content: [{ type: "diff", path, newText: "# The plan\n" }] });
    return say("Please review the plan");
  } else if (text.includes("slow")) {
    const tool = call("run_command", "execute", "sleep 100", { CommandLine: "sleep 100", toolSummary: "Wait" });
    while (!turn.stop && !(turn.steered.length && !text.includes("deaf"))) await sleep(5);
    if (turn.stop) return tool.now("failed", { rawOutput: { output: "Command was terminated by signal or canceled" } });
    tool.now("completed", { rawOutput: { output: "done", exit_code: 0 } });
    return say(`Steered: ${turn.steered.splice(0).join(", ")}.`);
  }
  if (!turn.stop) await say("You said: ", text, ".");
}

const HISTORY = [
  { sessionUpdate: "user_message_chunk", content: { type: "text", text: "/plan" } },
  { sessionUpdate: "user_message_chunk", content: { type: "text", text: " Fix it" } },
  { sessionUpdate: "agent_thought_chunk", content: { type: "text", text: "Hmm" }, messageId: "step-1" },
  { sessionUpdate: "tool_call", toolCallId: "call_h", name: "edit_file", kind: "edit", title: "File a.txt", status: "completed", rawInput: { Path: "/p/a.txt" }, locations: [{ path: "/p/a.txt" }], content: [{ type: "diff", path: "/p/a.txt", oldText: "two\n", newText: "2\n" }] },
  { sessionUpdate: "agent_message_chunk", content: { type: "text", text: "Fixed." }, messageId: "step-3" },
];

async function handle({ id, method, params }) {
  const ok = (result) => out({ id, result });
  const no = (code, message) => out({ id, error: { code, message } });
  switch (method) {
    case "initialize":
      forms = Boolean(params.clientCapabilities?.elicitation?.form);
      return ok({ protocolVersion: 1, agentCapabilities: { loadSession: true } });
    case "session/list": return ok({ sessions: ["11111111", "22222222", "33333333"].map((s, i) => ({ sessionId: s + "-1111-1111-1111-111111111111".replaceAll("1", s[0]), cwd: "/p", title: `Chat ${s[0]}`, updatedAt: `2026-12-31T20:2${i}:00Z` })) });
    case "session/new": case "session/load":
      if (signedOut) return no(-32000, "Authentication required");
      if (params.sessionId === "gone") return no(-32002, "Session not found");
      session = params.sessionId ?? "s-new";
      cwd = params.cwd;
      if (method === "session/load") HISTORY.forEach(update);
      ok({ sessionId: session, configOptions: options() });
      update({ sessionUpdate: "available_commands_update", availableCommands: [{ name: "compact", description: "Compact" }] });
      return update({ sessionUpdate: "usage_update", used: 100, size: 1000 });
    case "session/set_config_option": {
      const option = options().find((o) => o.id === params.configId);
      if (!option?.options.some((o) => o.value === params.value)) return no(-32602, `no such ${option?.name ?? "option"}`);
      set[option.category] = params.value;
      return ok({ configOptions: options() });
    }
    case "session/cancel":
      if (turn) turn.stop = true;
      return;
    case "session/prompt": {
      const text = params.prompt.map((b) => b.text ?? `[${b.type} ${b.mimeType}]`).join(" ");
      if (text.includes("quota")) return no(-32603, "Out of quota");
      if (turn) { // a turn that is steered goes on under the later prompt
        out({ id: turn.id, result: { stopReason: "end_turn" } });
        turn.id = id;
        turn.steered.push(text);
        return;
      }
      turn = { id, stop: false, steered: [] };
      update({ sessionUpdate: "session_info_update", title: `About ${text}` });
      await run(text);
      const { id: last, stop } = turn;
      turn = null;
      return out({ id: last, result: { stopReason: stop ? "cancelled" : "end_turn" } });
    }
    default: return id === undefined ? undefined : no(-32601, `no ${method}`);
  }
}

const lines = createInterface({ input: process.stdin });
lines.on("line", (line) => {
  const m = JSON.parse(line);
  if (m.method) return handle(m);
  waiting.get(m.id)?.(m.result);
  waiting.delete(m.id);
});
lines.on("close", () => process.exit(0));
