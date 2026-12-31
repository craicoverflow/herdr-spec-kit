// Starting, finding and listing chats: each is a bridge (bridge/bridge.js) in its own hc terminal.

import { appHome, exec, hc, home, readTextFile, terminals } from "herdr";

const LABEL = "herdr.chat";
const AGENT = "herdr.chat-agent";
const script = (name) => `${appHome()}/mods/herdr-chat/bridge/${name}`;
const fileOf = (id, ext = "json") => `${home()}/.local/state/herdr-chat/${id}.${ext}`;

/**
 * Live chats on this machine, those that need the person first, else in the order they started. Live data.
 * status: Herdr's word. state, kind, msg, title: the bridge's own report (bridge/terminal.js); state is null until
 * it makes one, and a bridge started by an older version sends no title. turn: how many turns have ended. agent: a
 * key of AGENTS.
 */
export function liveChats() {
  return terminals()
    .filter((t) => t.state === "live" && t.labels?.[LABEL])
    .map((t) => ({ id: t.labels[LABEL], address: t.address, cwd: t.cwd, agent: t.labels[AGENT] ?? "claude", status: t.status ?? "idle", turn: t.turn ?? 0,
      state: t.report?.state ?? null, kind: t.report?.kind ?? null, msg: t.report?.msg ?? "", title: t.report?.title ?? "" }))
    .sort((a, b) => (b.status === "blocked") - (a.status === "blocked") || a.id.localeCompare(b.id));
}

/** Starts a chat and returns its id. opts: {cwd, agent, resume, model, mode, effort}. Throws in words to show. */
export async function startChat({ cwd, ...opts }) {
  const id = `c${Date.now().toString(36)}${Math.floor(Math.random() * 1296).toString(36)}`;
  const flags = Object.entries(opts).filter(([, v]) => v).flatMap(([k, v]) => [`--${k}`, v]);
  const r = await hc(["run", "--bg", "--json", "--rm", "--no-parent", "--no-notify", "--name", `chat-${id}`, "--cwd", cwd,
    "--label", `${LABEL}=${id}`, "--label", `${AGENT}=${opts.agent ?? "claude"}`, "--", "node", script("bridge.js"), "--chat", id, "--cwd", cwd, ...flags]);
  if (r.code !== 0) {
    let why = r.stderr.trim();
    try {
      why = JSON.parse(why).error.message;
    } catch { /* plain words */ }
    throw new Error(/node/.test(why) ? "Chat needs Node.js 22 or newer on your PATH" : why || "The chat did not start");
  }
  return id;
}

/** Where a chat's bridge listens, or null when it has not shown up in `tries` tenths of a second. A bridge that
 *  crashed leaves its file behind, so its terminal must be alive too. */
export async function findBridge(id, sleep, tries) {
  for (let i = 0; i < tries; i++) {
    const text = await readTextFile(fileOf(id));
    if (text && liveChats().some((c) => c.id === id)) return JSON.parse(text);
    await sleep(100);
  }
  return null;
}

/** Whether the person trusts a folder to run what its own settings say (bridge/trust.js). */
export async function isTrusted(cwd, agent = "claude") {
  const r = await exec("node", [script("trust.js"), cwd, agent]);
  const said = r.stdout.trim();
  if (said !== "yes" && said !== "no") throw new Error("Chat needs Node.js 22 or newer on your PATH");
  return said === "yes";
}

export const trust = (cwd) => exec("node", [script("trust.js"), "--accept", cwd]);

/** Why a chat's process failed, when it left word. */
export const failureOf = async (id) => (await readTextFile(fileOf(id, "log")))?.trim() || null;

/** An agent's saved conversations (bridge/sessions.js), or null when it is not installed. */
export async function savedChats(agent = "claude") {
  const r = await exec("node", [script("sessions.js"), "40", agent]);
  if (r.code !== 0) throw new Error(r.stderr.trim().split("\n")[0]);
  return JSON.parse(r.stdout)?.map((s) => ({ ...s, agent })) ?? null;
}

/** {models, modes} that an agent offered when a chat with it last started (bridge/bridge.js), or null. */
export async function optionsOf(agent) {
  const text = await readTextFile(fileOf(agent, "options"));
  return text ? JSON.parse(text) : null;
}

/** The files of a folder that git knows, or, outside a repo, those near the top. */
export async function filesIn(cwd) {
  const git = await exec("git", ["ls-files", "--cached", "--others", "--exclude-standard"], { cwd });
  if (git.code === 0) return git.stdout.split("\n").filter(Boolean).slice(0, 20000);
  const found = await exec("find", [".", "-maxdepth", "3", "-type", "f", "-not", "-path", "*/.*"], { cwd });
  return found.stdout.split("\n").filter(Boolean).map((p) => p.slice(2)).slice(0, 5000);
}

/** Saves the image on the clipboard (macOS) and returns its path, or null when there is none. */
export async function clipboardImage() {
  const path = fileOf(`paste-${Date.now()}`, "png");
  await exec("mkdir", ["-p", "-m", "700", path.slice(0, path.lastIndexOf("/"))]);
  const r = await exec("osascript", ["-e", `set f to open for access POSIX file "${path}" with write permission`,
    "-e", "try", "-e", "write (the clipboard as «class PNGf») to f", "-e", "close access f",
    "-e", "on error", "-e", "close access f", "-e", `do shell script "rm -f " & quoted form of "${path}"`, "-e", "error number 1", "-e", "end try"]);
  return r.code === 0 ? path : null;
}
