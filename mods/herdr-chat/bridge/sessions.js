#!/usr/bin/env node
// Lists Claude Code's saved conversations, newest first, as JSON: [{id, cwd, title, at, open}]. open: some other
// Claude Code has it open, so going on with it here would make two writers of one conversation. Those in a chat
// already are left out.
//   node sessions.js [limit]

import { closeSync, openSync, readFileSync, readSync, readdirSync, statSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { isMain } from "./cli.js";
import { typedText } from "../claude.js";
import { stateDir } from "./bridge.js";
import { parseLines } from "./session.js";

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

if (isMain(import.meta.url)) console.log(JSON.stringify(savedSessions(Number(process.argv[2]) || 30)));
