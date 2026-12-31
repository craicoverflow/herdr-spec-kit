// What waits on the person: a permission, questions or a plan, and the reply Claude Code takes for each.
// Pure. The bridge adds a `diff` for edits, because only it can read the file.

/** A path as people say it: from the agent's folder when it is inside, else whole, with ~ for a home folder. */
export function shortPath(path, cwd) {
  const p = String(path ?? "");
  return cwd && p.startsWith(`${cwd}/`) ? p.slice(cwd.length + 1) : p.replace(/^\/(?:Users|home)\/[^/]+(?=\/)/, "~");
}

/** Claude Code's own copy of a plan. The person reads the plan when asked to approve it. */
export const isPlanFile = (path) => /\/\.claude\/plans\/[^/]+\.md$/.test(path ?? "");

const first = (text) => String(text ?? "").split("\n")[0];

/** One line that says what a tool call does. */
export function toolTitle(name, input = {}, cwd = "") {
  const path = input.file_path ?? input.notebook_path ?? input.path;
  if (isPlanFile(path) && name !== "Read") return "Write down the plan";
  switch (name) {
    case "Bash": return input.description || first(input.command) || "Run a command";
    case "Read": return path ? `Read ${shortPath(path, cwd)}` : "Read a file";
    case "Write": return path ? `Write ${shortPath(path, cwd)}` : "Write a file";
    case "Edit": case "MultiEdit": case "NotebookEdit": return path ? `Edit ${shortPath(path, cwd)}` : "Edit a file";
    case "Glob": return `Find ${input.pattern ?? "files"}`;
    case "Grep": return `Search ${input.pattern ? `“${input.pattern}”` : "files"}${path ? ` in ${shortPath(path, cwd)}` : ""}`;
    case "WebFetch": return `Fetch ${input.url ?? "a page"}`;
    case "WebSearch": return `Search the web: ${input.query ?? ""}`;
    case "Agent": case "Task": return input.description || "Run a helper";
    case "Skill": return `Use ${input.skill ?? "a skill"}`;
    case "ToolSearch": return "Look up its tools";
    case "TodoWrite": return "Update the to-do list";
    case "AskUserQuestion": return input.questions?.[0]?.question ?? "Ask you a question";
    case "ExitPlanMode": return "Plan";
  }
  const mcp = /^mcp__(.+?)__(.+)$/.exec(name ?? "");
  return mcp ? `${mcp[2].replace(/_/g, " ")} (${mcp[1].replace(/_/g, " ")})` : String(name ?? "Tool");
}

/** What a permission suggestion would change, as a button says it. Null when it can't be said truthfully. */
export function suggestionLabel(s, cwd) {
  const until = { session: "for this session", localSettings: "in this project", projectSettings: "for everyone in this project", userSettings: "everywhere" }[s?.destination];
  if (!until) return null;
  if (s.type === "setMode") {
    return { acceptEdits: "Accept all edits", auto: "Switch to auto mode", plan: "Switch to plan mode", default: "Ask every time" }[s.mode]?.concat(` ${until}`) ?? null;
  }
  if (s.type === "addDirectories") return `Allow access to ${s.directories?.map((d) => (d === cwd ? "this folder" : shortPath(d, cwd))).join(", ")} ${until}`;
  if (s.type === "addRules" && s.behavior === "allow") {
    return `Always allow ${s.rules?.map((r) => (r.ruleContent ? `${r.toolName}(${r.ruleContent})` : r.toolName)).join(", ")} ${until}`;
  }
  return null;
}

/** A `can_use_tool` request as a card. */
export function describe(requestId, request, cwd) {
  const { tool_name: name, input = {} } = request;
  const ask = { id: requestId, tool: name, toolId: request.tool_use_id ?? null, title: toolTitle(name, input, cwd), reason: request.decision_reason ?? null };
  if (name === "AskUserQuestion") {
    const questions = (input.questions ?? []).map((q) => ({
      question: q.question, header: q.header ?? "", multi: q.multiSelect === true,
      options: (q.options ?? []).map((o) => ({ label: o.label, description: o.description ?? "" })),
    }));
    return { ...ask, kind: "questions", questions };
  }
  if (name === "ExitPlanMode") return { ...ask, kind: "plan", title: "Approve this plan?", plan: String(input.plan ?? "") };
  const choices = (request.permission_suggestions ?? []).map((s, index) => ({ index, label: suggestionLabel(s, cwd) })).filter((c) => c.label);
  if (name === "Bash") return { ...ask, kind: "command", code: String(input.command ?? ""), choices };
  if (["Edit", "MultiEdit", "Write"].includes(name)) return { ...ask, kind: "edit", path: input.file_path, choices };
  return { ...ask, kind: "tool", title: ask.title, code: JSON.stringify(input, null, 2), choices };
}

/**
 * The person's answer as Claude Code's reply. answer: {allow, choice?, message?, answers?, mode?}
 *   choice: the index of a suggestion to apply as well. answers: {question: "label" or typed words}.
 */
export function reply(request, answer) {
  if (!answer.allow) {
    return { behavior: "deny", message: answer.message || "The user declined this. Ask what they would like instead.", interrupt: answer.stop === true };
  }
  const updatedInput = answer.answers ? { ...request.input, answers: answer.answers } : request.input;
  const updatedPermissions = [];
  const chosen = request.permission_suggestions?.[answer.choice];
  if (chosen) updatedPermissions.push(chosen);
  if (answer.mode) updatedPermissions.push({ type: "setMode", mode: answer.mode, destination: "session" });
  return { behavior: "allow", updatedInput, ...(updatedPermissions.length ? { updatedPermissions } : {}) };
}
