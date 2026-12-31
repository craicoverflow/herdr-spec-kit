// A window's line to a chat's process (bridge/bridge.js). It keeps a Conversation equal to the bridge's, comes
// back by itself after a break, and gives every request an answer. Pure: the socket, the clock and the search
// for the bridge are passed in.

import { Conversation } from "./conversation.js";

const BACKOFF = [100, 250, 500, 1000, 2000];

export class Wire {
  /**
   * find(): {port, token} of the bridge, or null when it has gone. connect(url, options): a socket with
   * read(), write(text) and close(). on.changed(ids, rebuilt): items that changed; rebuilt when all may have.
   * on.status(word): "connecting" | "live" | "lost" | "gone".
   */
  constructor({ find, connect, sleep, uuid, on }) {
    Object.assign(this, { find, connect, sleep, uuid, on });
    this.conversation = new Conversation();
    this.waiting = new Map(); // re -> {resolve, reject, message}
    this.closed = false;
    this.status = "connecting";
  }

  setStatus(word) {
    if (this.status === word) return;
    this.status = word;
    this.on.status(word);
  }

  /** Runs until close(), or until the bridge has gone. */
  async run() {
    for (let tries = 0; !this.closed; tries++) {
      try {
        const info = await this.find();
        if (!info) break;
        this.socket = await this.connect(`ws://127.0.0.1:${info.port}/`, { headers: { "x-token": info.token } });
        this.seq = null;
        for (;;) {
          this.take(JSON.parse(await this.socket.read()));
          tries = 0;
        }
      } catch { /* the line broke: say so, and try again */ }
      this.drop();
      if (this.closed) return;
      this.setStatus("lost");
      await this.sleep(BACKOFF[Math.min(tries, BACKOFF.length - 1)]);
    }
    if (this.closed) return;
    this.fail(() => true, "This chat's process has ended");
    this.setStatus("gone");
  }

  drop() {
    const socket = this.socket;
    this.socket = null;
    try {
      Promise.resolve(socket?.close()).catch(() => {});
    } catch { /* already closed */ }
    // A message can be sent again safely: the bridge knows it by its id. Anything else might be done twice.
    this.fail((w) => w.message.t !== "send", "The connection to this chat broke. Try again.");
  }

  fail(which, why) {
    for (const [re, w] of this.waiting) {
      if (!which(w)) continue;
      this.waiting.delete(re);
      w.reject(new Error(why));
    }
  }

  take(m) {
    if (m.t === "snapshot") {
      this.conversation.load(m.state);
      this.seq = m.seq;
      this.setStatus("live");
      this.on.changed([], true);
      for (const { message } of this.waiting.values()) this.write(message);
    } else if (m.t === "events") {
      if (m.seq !== this.seq + 1) throw new Error("an event was missed"); // reconnecting brings a snapshot
      this.seq = m.seq;
      const ids = new Set();
      let moved = false;
      for (const ev of m.events) {
        const id = this.conversation.apply(ev);
        if (id) ids.add(id);
        moved ||= ev.k === "last" || ev.k === "drop";
      }
      this.on.changed([...ids], moved);
    } else if (m.t === "reply") {
      const w = this.waiting.get(m.re);
      if (!w) return;
      this.waiting.delete(m.re);
      if (m.ok) w.resolve(m.result);
      else w.reject(new Error(m.error));
    }
  }

  write(message) {
    Promise.resolve(this.socket?.write(JSON.stringify(message))).catch(() => {}); // the read loop sees the break
  }

  /** Asks the bridge to do something. Resolves with its result, or rejects with why not, in words to show. */
  ask(message) {
    if (this.status === "gone" || this.closed) return Promise.reject(new Error("This chat's process has ended"));
    if (this.status !== "live" && message.t !== "send") return Promise.reject(new Error("Not connected to this chat yet"));
    const re = this.uuid();
    const full = { ...message, re };
    return new Promise((resolve, reject) => {
      this.waiting.set(re, { resolve, reject, message: full });
      if (this.status === "live") this.write(full);
    });
  }

  close() {
    this.closed = true;
    this.fail(() => true, "This chat was closed");
    this.drop();
  }
}
