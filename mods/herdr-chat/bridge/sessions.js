#!/usr/bin/env node
// Lists an agent's saved conversations, newest first, as JSON: [{id, cwd, title, at, open}]. open: the agent has it
// open somewhere else, so going on with it here would make two writers of one conversation. Those in a chat already
// are left out. null: the agent is not installed.
//   node sessions.js [limit] [claude | agy]

import { execFile, spawn } from "node:child_process";
import { closeSync, openSync, readFileSync, readSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { isMain } from "./cli.js";
import { typedText } from "../claude.js";
import { HELLO } from "./agy-agent.js";
import { stateDir } from "./bridge.js";
import { parseLines } from "./claude-agent.js";
import { Rpc } from "./rpc.js";

const PART = 128 * 1024; // read from each end: transcripts run to tens of megabytes

function ends(path, size) {
  const fd = openSync(path, "r");
  try {
    const part = (from) => {
      const buffer = Buffer.alloc(Math.min(PART, size - from));
      readSync(fd, buffer, 0, buffer.length, from);
      return buffer.toString("utf8");
    };
    return [part(0), size > PART ? part(Math.max(PART, size - PART)) : ""].map(parseLines);
  } finally {
    closeSync(fd);
  }
}

/** The values of `key` in the .json files of a folder whose process still runs. */
function running(folder, key) {
  const found = new Set();
  let names = [];
  try {
    names = readdirSync(folder).filter((n) => n.endsWith(".json"));
  } catch { /* nothing has run yet */ }
  for (const name of names) {
    try {
      const entry = JSON.parse(readFileSync(join(folder, name), "utf8"));
      process.kill(entry.pid, 0); // throws when it has gone
      found.add(entry[key]);
    } catch { /* gone, or being written */ }
  }
  return found;
}

export function savedSessions(limit = 30, claude = process.env.CLAUDE_CONFIG_DIR || join(homedir(), ".claude")) {
  const root = join(claude, "projects");
  const open = running(join(claude, "sessions"), "sessionId");
  const chats = running(stateDir(), "session");
  const files = [];
  let folders = [];
  try {
    folders = readdirSync(root);
  } catch { /* Claude Code has never run here */ }
  for (const folder of folders) {
    let names;
    try {
      names = readdirSync(join(root, folder));
    } catch {
      continue; // a file beside the folders
    }
    for (const name of names) {
      if (!name.endsWith(".jsonl")) continue;
      const path = join(root, folder, name);
      const { size, mtimeMs } = statSync(path);
      files.push({ path, id: name.slice(0, -6), size, at: Math.round(mtimeMs) });
    }
  }
  files.sort((a, b) => b.at - a.at);
  const out = [];
  for (const { path, id, size, at } of files) {
    if (out.length >= limit) break;
    if (chats.has(id)) continue;
    const [head, tail] = ends(path, size);
    const cwd = head.find((l) => l.cwd)?.cwd;
    const named = [...tail, ...head].findLast?.((l) => l.type === "custom-title" || l.type === "ai-title");
    const first = head.map(typedText).find(Boolean);
    const title = named?.customTitle ?? named?.aiTitle ?? first?.split("\n").find((l) => l.trim());
    if (cwd && title) out.push({ id, cwd, title: title.slice(0, 120), at, open: open.has(id) });
  }
  return out;
}

const AGY_MS = 10000;

/** The ids of the conversations that agy has open, as its own list of them marks each. */
export function openIn(list) {
  return new Set(list.split("\n").map((l) => /^([0-9a-f-]{36})\s+[\d.]+ \w+\s+\S+ \S+\s+active\b/.exec(l)?.[1]).filter(Boolean));
}

/** agy's, asked of agy itself: its files are its own. argv: the program to run in place of "agy". */
export async function agySessions(limit = 30, [program, ...args] = ["agy"]) {
  const child = spawn(program, [...args, "acp"], { cwd: homedir(), stdio: ["pipe", "pipe", "ignore"] });
  const rpc = new Rpc((line) => child.stdin.write(`${line}\n`), { request: () => {}, notice: () => {} });
  let partial = "", missing = false;
  child.stdin.on("error", () => {});
  child.stdout.setEncoding("utf8");
  child.stdout.on("data", (chunk) => {
    const lines = (partial + chunk).split("\n");
    partial = lines.pop();
    lines.forEach((l) => rpc.line(l));
  });
  child.on("error", (e) => { missing = e.code === "ENOENT"; rpc.close(e.message); });
  child.on("close", () => rpc.close("agy ended"));
  const open = new Promise((resolve) => {
    execFile(program, [...args, "conversations", "list", "--limit", "0"], { timeout: AGY_MS }, (_e, stdout) => resolve(openIn(stdout ?? "")));
  });
  try {
    await rpc.call("initialize", HELLO, AGY_MS);
    const { sessions = [] } = await rpc.call("session/list", {}, AGY_MS);
    const opened = await open, chats = running(stateDir(), "session");
    return sessions.filter((s) => s.cwd && s.title && !chats.has(s.sessionId))
      .map((s) => ({ id: s.sessionId, cwd: s.cwd, title: s.title.slice(0, 120), at: Date.parse(s.updatedAt) || 0, open: opened.has(s.sessionId) }))
      .sort((a, b) => b.at - a.at).slice(0, limit);
  } catch (e) {
    if (missing) return null;
    throw e;
  } finally {
    child.kill();
  }
}

if (isMain(import.meta.url)) {
  const [limit, agent] = process.argv.slice(2);
  console.log(JSON.stringify(await (agent === "agy" ? agySessions : savedSessions)(Number(limit) || 30)));
}
