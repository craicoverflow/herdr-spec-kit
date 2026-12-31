#!/usr/bin/env node
// Whether the person has said they trust a folder. In a terminal Claude Code asks this itself, because a project's
// own settings can run commands; run the way a chat runs it, it does not ask, so the window must.
//   node trust.js <folder>            prints yes or no
//   node trust.js --accept <folder>   remembers a yes, for chats only

import { mkdirSync, readFileSync, realpathSync, renameSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { dirname, join } from "node:path";
import { isMain } from "./cli.js";
import { stateDir } from "./bridge.js";

const claudeFile = () => join(process.env.CLAUDE_CONFIG_DIR || homedir(), ".claude.json");
const ownFile = () => join(stateDir(), "trusted.json");

function read(path, fallback) {
  try {
    return JSON.parse(readFileSync(path, "utf8"));
  } catch {
    return fallback;
  }
}

const real = (path) => {
  try {
    return realpathSync(path);
  } catch {
    return path;
  }
};

/** Trusted here or in Claude Code: the folder itself, or one it is inside. */
export function trusted(folder) {
  const projects = read(claudeFile(), {}).projects ?? {};
  const own = read(ownFile(), []);
  for (let at = real(folder); ; at = dirname(at)) {
    if (projects[at]?.hasTrustDialogAccepted === true || own.includes(at)) return true;
    if (dirname(at) === at) return false;
  }
}

export function accept(folder) {
  const own = new Set(read(ownFile(), []));
  own.add(real(folder));
  mkdirSync(stateDir(), { recursive: true, mode: 0o700 });
  writeFileSync(`${ownFile()}.${process.pid}`, JSON.stringify([...own], null, 1), { mode: 0o600 });
  renameSync(`${ownFile()}.${process.pid}`, ownFile());
}

if (isMain(import.meta.url)) {
  const [flag, folder] = process.argv.slice(2);
  if (flag === "--accept") accept(folder);
  else console.log(trusted(flag) ? "yes" : "no");
}
