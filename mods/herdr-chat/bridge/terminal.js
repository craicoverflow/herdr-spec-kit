// The bridge's own terminal: a plain log of the conversation, the status Herdr reads, and typed words. Pure.

import { lastWords, titleOf } from "../transcript.js";

const ESC = "\x1b";
const START = `${ESC}[200~`, END = `${ESC}[201~`;

/** Text safe to print: a tool's output must not be able to steer the terminal. */
export const plain = (text) => String(text ?? "").replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, "");

/** The OSC 7501 report of what a conversation is doing. title: the chat. msg: what it waits for, or how its last turn went. */
export function statusReport(conversation) {
  const { meta, asks } = conversation;
  const ask = asks[0];
  const state = ask ? "blocked" : meta.state === "running" || meta.state === "requires_action" ? "working"
    : meta.state === "ended" ? "done" : "idle";
  const fields = [`state=${state}`, "app=herdr-chat"];
  if (ask) fields.push(`kind=${ask.kind === "questions" ? "question" : "permission"}`);
  const title = titleOf(conversation);
  const add = (name, text) => { if (text) fields.push(`${name}=${Buffer.from(plain(text).slice(0, 200), "utf8").toString("base64")}`); };
  add("msg", ask?.title ?? ((state !== "working" && lastWords(conversation)) || title));
  add("title", title);
  return `${ESC}]7501;${fields.join(":")}${ESC}\\`;
}

/** The lines a batch of events adds to the terminal's log: finished things only. */
export function terminalLines(events, conversation) {
  const out = [];
  const rows = (text) => plain(text).split("\n");
  for (const ev of events) {
    const item = ev.k === "item" ? ev.item : ev.k === "patch" ? conversation?.get(ev.id) : null;
    if (ev.k === "ask") out.push(`? ${plain(ev.ask.title)}  (answer it in the chat)`);
    if (!item) continue;
    if (item.kind === "user" && (ev.set?.state === "sent" || ev.item?.state === "sent")) out.push("", ...rows(item.text).map((l) => `> ${l}`), "");
    else if (item.kind === "text" && (ev.set?.done || ev.item?.done)) out.push(...rows(item.text));
    else if (item.kind === "note" && ev.item) out.push(`- ${plain(item.text)}`);
    else if (item.kind === "tool" && ["ok", "error", "declined", "stopped"].includes(ev.set?.state)) out.push(`${ev.set.state === "ok" ? "*" : "x"} ${plain(item.title)}`);
  }
  return out;
}

/** Reads what is typed into the terminal. A bracketed paste keeps its line breaks; Enter ends a message. */
export class Paste {
  constructor(on) {
    this.on = on;
    this.text = "";
    this.pasting = false;
    this.rest = "";
  }

  push(chunk) {
    let s = this.rest + chunk;
    this.rest = "";
    while (s) {
      const mark = this.pasting ? END : START;
      if (s.startsWith(mark)) {
        this.pasting = !this.pasting;
        s = s.slice(mark.length);
        continue;
      }
      if (s[0] === ESC) {
        if (mark.startsWith(s)) { // the rest of the mark may be in the next chunk
          if (s === ESC && !this.pasting) this.on.interrupt();
          else this.rest = s;
          return;
        }
        const key = /^\x1b(?:\[[0-9;?]*[ -/]*[@-~]|O.|.)/s.exec(s);
        s = s.slice(key ? key[0].length : 1);
        continue;
      }
      const c = String.fromCodePoint(s.codePointAt(0));
      s = s.slice(c.length);
      if (this.pasting) this.text += c === "\r" ? "\n" : c;
      else if (c === "\r" || c === "\n") {
        const text = this.text.trim();
        this.text = "";
        if (text) this.on.line(text);
      } else if (c === "\x03") this.on.interrupt();
      else if (c === "\x7f") this.text = [...this.text].slice(0, -1).join("");
      else if (c >= " " || c === "\t") this.text += c;
    }
  }
}
