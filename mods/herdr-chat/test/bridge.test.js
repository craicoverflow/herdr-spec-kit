// The whole bridge as its own process, over a real socket.

import { test } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { existsSync, mkdtempSync, readFileSync, statSync } from "node:fs";
import { connect } from "node:net";
import { request } from "node:http";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { randomUUID } from "node:crypto";
import { fileURLToPath } from "node:url";
import { Conversation } from "../conversation.js";
import { FrameReader, frame } from "../bridge/ws.js";

const here = (p) => fileURLToPath(new URL(p, import.meta.url));
const until = async (what, check) => {
  for (let i = 0; i < 500; i++) {
    const got = check();
    if (got) return got;
    await new Promise((r) => setTimeout(r, 10));
  }
  throw new Error(`never: ${what}`);
};

async function start(t, agent = "claude") {
  const state = mkdtempSync(join(tmpdir(), "herdr-chat-"));
  const child = spawn(process.execPath, [here("../bridge/bridge.js"), "--chat", "c1", "--cwd", state,
    "--agent", agent, "--argv", JSON.stringify([process.execPath, here(`./fake-${agent}.js`)])], { env: { ...process.env, HERDR_CHAT_STATE: state } });
  t.after(() => child.kill("SIGKILL"));
  let screen = "", errors = "";
  child.stdout.on("data", (d) => { screen += d; });
  child.stderr.on("data", (d) => { errors += d; });
  const file = join(state, "c1.json");
  await until(`the bridge's file ${errors}`, () => existsSync(file));
  return { child, state, file, info: JSON.parse(readFileSync(file, "utf8")), screen: () => screen };
}

/** A window: a client-side socket and a conversation fed by it. */
function dial(info, headers = { "x-token": info.token }) {
  return new Promise((resolve, reject) => {
    const req = request({ host: "127.0.0.1", port: info.port, headers: { Connection: "Upgrade", Upgrade: "websocket", "Sec-WebSocket-Version": 13, "Sec-WebSocket-Key": "dGhlIHNhbXBsZSBub25jZQ==", ...headers } });
    req.on("response", (res) => reject(new Error(`HTTP ${res.statusCode}`)));
    req.on("error", reject);
    req.on("upgrade", (res, socket, head) => {
      const window = { accept: res.headers["sec-websocket-accept"], conversation: new Conversation(), seq: null, replies: new Map(), socket };
      const take = (text) => {
        const m = JSON.parse(text);
        if (m.t === "snapshot") {
          window.conversation.load(m.state);
          window.seq = m.seq;
        } else if (m.t === "events") {
          assert.equal(m.seq, window.seq + 1, "no event is missed or repeated");
          window.seq = m.seq;
          m.events.forEach((e) => window.conversation.apply(e));
        } else window.replies.set(m.re, m);
      };
      // The server's frames are unmasked; masking them with zeros lets the same reader take them.
      let rest = Buffer.alloc(0);
      const read = (chunk) => {
        rest = Buffer.concat([rest, chunk]);
        for (;;) {
          if (rest.length < 2) return;
          let n = rest[1], at = 2;
          if (n === 126) { if (rest.length < 4) return; n = rest.readUInt16BE(2); at = 4; }
          else if (n === 127) { if (rest.length < 10) return; n = Number(rest.readBigUInt64BE(2)); at = 10; }
          if (rest.length < at + n) return;
          if ((rest[0] & 15) === 1) take(rest.subarray(at, at + n).toString());
          rest = rest.subarray(at + n);
        }
      };
      socket.on("data", read);
      if (head.length) read(head);
      window.ask = async (m) => {
        const re = randomUUID();
        socket.write(masked(JSON.stringify({ ...m, re })));
        return until(`a reply to ${m.t}`, () => window.replies.get(re));
      };
      resolve(window);
    });
    req.end();
  });
}

function masked(text) {
  const payload = Buffer.from(text), mask = Buffer.from([1, 2, 3, 4]);
  const f = frame(1, payload);
  const head = f.subarray(0, f.length - payload.length);
  head[1] |= 0x80;
  return Buffer.concat([head, mask, payload.map((b, i) => b ^ mask[i & 3])]);
}

test("two windows show the same conversation, and one that joins late catches up", async (t) => {
  const { info } = await start(t);
  const a = await dial(info);
  assert.equal(a.accept, "s3pPLMBiTxaQ9kYGzzhZRbK+xOo="); // the handshake's published example
  assert.equal((await a.ask({ t: "send", id: randomUUID(), text: "hello" })).ok, true);
  const b = await dial(info);
  await until("both idle", () => [a, b].every((w) => w.conversation.items.length === 2 && w.conversation.meta.state === "idle"));
  assert.deepEqual(b.conversation.snapshot(), a.conversation.snapshot());
});

test("a request that can't be done says why, and the chat goes on", async (t) => {
  const { info } = await start(t);
  const w = await dial(info);
  assert.match((await w.ask({ t: "answer", ask: "gone", answer: { allow: true } })).error, /already answered/);
  assert.match((await w.ask({ t: "teleport" })).error, /can't teleport/);
  assert.match((await w.ask({ t: "constructor" })).error, /can't constructor/);
  assert.equal((await w.ask({ t: "send", id: randomUUID(), text: "still here" })).ok, true);
});

test("no token, a wrong one, or a web page: refused", async (t) => {
  const { info, file } = await start(t);
  await assert.rejects(dial(info, {}), /403/);
  await assert.rejects(dial(info, { "x-token": "guess" }), /403/);
  await assert.rejects(dial(info, { "x-token": info.token, Origin: "https://example.com" }), /403/);
  assert.equal(statSync(file).mode & 0o777, 0o600);
  await assert.rejects(new Promise((resolve, reject) => { // only this machine can reach it
    const socket = connect({ host: "::1", port: info.port }, resolve);
    socket.on("error", reject);
  }));
});

test("what hc sends to its terminal is a message, and its status is reported", async (t) => {
  const { child, info, screen } = await start(t);
  const w = await dial(info);
  child.stdin.write("\x1b[200~from\nanother agent\x1b[201~\r");
  await until("the answer", () => w.conversation.items.length === 2 && w.conversation.meta.state === "idle");
  assert.equal(w.conversation.items[0].text, "from\nanother agent");
  await until("the log", () => screen().includes("You said: from"));
  assert.match(screen(), /7501;state=working/);
  await until("the last status", () => screen().slice(screen().lastIndexOf("7501;")).startsWith("7501;state=idle"));
});

test("a chat with agy: its own id for the conversation, and what to offer next time, are written down", async (t) => {
  const { state, file, info } = await start(t, "agy");
  const w = await dial(info);
  assert.equal((await w.ask({ t: "send", id: randomUUID(), text: "hello" })).ok, true);
  await until("the answer", () => w.conversation.items.length === 2 && w.conversation.meta.state === "idle");
  assert.deepEqual({ ...JSON.parse(readFileSync(file, "utf8")), session: null }, { ...info, session: null });
  assert.equal(JSON.parse(readFileSync(file, "utf8")).session, "s-new");
  assert.equal((await w.ask({ t: "effort", effort: "low" })).ok, true);
  await until("the new effort", () => w.conversation.meta.effort === "low");
  const { models, modes } = JSON.parse(readFileSync(join(state, "agy.options"), "utf8"));
  assert.deepEqual([models.map((m) => m.value), modes.map((m) => m.value)], [["fast", "deep"], ["default", "accept-edits", "auto", "plan"]]);
});

test("stopping ends claude, and takes the address away", async (t) => {
  const { child, info, file } = await start(t);
  const w = await dial(info);
  const gone = new Promise((resolve) => child.on("exit", resolve));
  await w.ask({ t: "stop" });
  assert.equal(await gone, 0);
  assert.equal(existsSync(file), false);
  assert.equal(w.conversation.meta.state, "ended");
});

test("frames are read whole however they are cut", () => {
  const big = "é".repeat(40000);
  const bytes = Buffer.concat([masked("one"), masked(big), masked("x".repeat(300))]);
  for (const size of [1, 7, 4096, bytes.length]) {
    const got = [];
    const reader = new FrameReader({ text: (s) => got.push(s), ping() {}, close() {}, bad: (why) => assert.fail(why) });
    for (let i = 0; i < bytes.length; i += size) reader.push(bytes.subarray(i, i + size));
    assert.deepEqual(got.map((s) => s.length), [3, 40000, 300]);
    assert.equal(got[1], big);
  }
});
