// What to tell the person about the chats they are not looking at, once each. Pure.

const clip = (text, n) => (text.length > n ? `${text.slice(0, n - 1).trimEnd()}…` : text);
const FAILED = /^Error: /; // how a bridge starts the words of a turn that went wrong (bridge/terminal.js)

/** A notice for a chat: which one, and what it wants or how it went. A toast shows one line of each. */
export function words({ title, cwd, state, kind, msg }) {
  const folder = cwd?.split("/").filter(Boolean).pop() ?? "";
  const name = title ? `“${clip(title, 32)}”` : `A chat in ${folder}`;
  if (state === "blocked") {
    const asks = kind === "question" || msg.endsWith("?");
    return { title: `${name} needs you`, body: asks ? msg : `Allow “${msg}”?`, level: "error" };
  }
  if (FAILED.test(msg)) return { title: `${name} stopped`, body: msg.replace(FAILED, ""), level: "error" };
  return { title: `${name} finished`, body: msg && msg !== title ? msg : folder, level: "success" };
}

const KEEP = 20; // chats that have gone are remembered: just after Herdr starts it lists none, and they come back

/**
 * Compares the chats with what was known of them. chats: [{id, title, cwd, state, kind, msg, turn}], where turn
 * counts the turns that have ended. told: what the last call returned. looking(id): the person has that chat in
 * front of them. shown: Herdr's window can be seen; while it can't, a notice waits as `owed`.
 * Returns {told, sound: "blocked" | "done" | null, say: [{id, title, body, level}], hush: [ids whose notice is stale]}.
 */
export function news(told, chats, { looking, shown }) {
  const live = new Set(chats.map((c) => c.id));
  const next = Object.fromEntries(Object.entries(told).filter(([id]) => !live.has(id)).slice(-KEEP));
  const say = [], hush = [];
  let sound = null;
  for (const chat of chats) {
    const { id, state, msg, turn } = chat;
    const had = told[id];
    if (!state) { // its process has not reported yet
      if (had) next[id] = had;
      continue;
    }
    const needs = state === "blocked" && !(had?.state === "blocked" && had.turn === turn && had.msg === msg);
    // The first sight of an idle chat is not news: it may have finished long ago.
    const ended = Boolean(had) && ((state === "idle" && turn > had.turn)
      || (state === "done" && had.state !== "done" && had.msg !== msg && FAILED.test(msg)));
    let owed = had?.owed ?? null;
    if (state === "working" || looking(id)) {
      owed = null;
      hush.push(id);
    } else if (needs || ended) {
      owed = words(chat);
      if (sound !== "blocked") sound = needs ? "blocked" : "done";
    }
    next[id] = { state, turn, msg, owed };
  }
  if (shown) {
    for (const [id, was] of Object.entries(next)) {
      if (!was.owed) continue;
      say.push({ id, ...was.owed });
      next[id] = { ...was, owed: null };
    }
  }
  return { told: next, sound, say, hush };
}
