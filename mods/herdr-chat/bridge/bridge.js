#!/usr/bin/env node
// One chat's own process: Claude Code on one side, any number of chat windows on the other. It runs in an hc
// terminal, so it outlives the window, shows in `hc ls` with its status, and takes `hc send` like any agent.
//
//   node bridge.js --chat <id> --cwd <folder> [--resume <session>] [--model m] [--mode m] [--effort e]
//
// It writes <state>/<chat>.json (this user only): where to connect and with what token.

import { randomBytes } from "node:crypto";
import { chmodSync, mkdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { isMain } from "./cli.js";
import { serve } from "./ws.js";
import { Session } from "./session.js";
import { Paste, statusReport, terminalLines } from "./terminal.js";

export const stateDir = () => process.env.HERDR_CHAT_STATE || join(homedir(), ".local", "state", "herdr-chat");

export async function run(opts, { stdin = process.stdin, stdout = process.stdout } = {}) {
  const dir = stateDir();
  mkdirSync(dir, { recursive: true, mode: 0o700 });
  chmodSync(dir, 0o700);
  const file = join(dir, `${opts.chat}.json`);
  const token = randomBytes(24).toString("hex");
  const clients = new Set();
  let lastReport = "";

  const session = new Session(opts, {
    events: (seq, events) => {
      const text = JSON.stringify({ t: "events", seq, events });
      for (const client of clients) client.send(text);
      for (const line of terminalLines(events, session?.conversation)) stdout.write(`${line}\r\n`);
      report();
    },
    exit: (code, why) => {
      rmSync(file, { force: true });
      const failed = code !== 0 && !session.stopping;
      if (failed) writeFileSync(join(dir, `${opts.chat}.log`), `${why || `Claude Code stopped with code ${code}`}\n`, { mode: 0o600 });
      setTimeout(() => {
        server.close();
        process.exit(failed ? 1 : 0);
      }, 300); // the windows get the last events first
    },
  });

  function report() {
    if (!session) return;
    const text = statusReport(session.conversation);
    if (text !== lastReport) stdout.write(lastReport = text);
  }

  const actions = {
    send: (m) => session.send(m),
    unsend: (m) => ({ text: session.unsend(m.id) }),
    answer: (m) => session.answer(m.ask, m.answer),
    interrupt: () => session.interrupt(),
    mode: (m) => session.setMode(m.mode),
    model: (m) => session.setModel(m.model),
    full: (m) => ({ text: session.full.get(m.id) ?? null }),
    stop: () => session.stop(),
  };

  const server = await serve({
    token,
    onClient: (client) => {
      client.onText = async (text) => {
        let m;
        try {
          m = JSON.parse(text);
        } catch {
          return client.close();
        }
        // Every request gets one reply, so a window always knows whether it was done.
        try {
          if (!Object.hasOwn(actions, m.t)) throw new Error(`This chat's process is older than the window: it can't ${m.t}`);
          const result = await actions[m.t](m);
          client.send(JSON.stringify({ t: "reply", re: m.re, ok: true, result: result ?? null }));
        } catch (e) {
          client.send(JSON.stringify({ t: "reply", re: m.re, ok: false, error: e.message }));
        }
      };
      client.onClose = () => clients.delete(client);
      client.send(JSON.stringify({ t: "snapshot", ...session.snapshot() }));
      clients.add(client);
    },
  });

  session.loadHistory();
  session.start();
  const info = { v: 1, chat: opts.chat, port: server.port, token, pid: process.pid, terminal: process.env.HC_TERMINAL_ID ?? null, session: session.id, cwd: opts.cwd };
  writeFileSync(`${file}.${process.pid}`, JSON.stringify(info), { mode: 0o600 });
  renameSync(`${file}.${process.pid}`, file);

  // Words typed or pasted into the terminal, as `hc send` does, are a message.
  if (stdin.isTTY) {
    stdin.setRawMode(true);
    stdout.write("\x1b[?2004h");
  }
  stdin.setEncoding?.("utf8");
  const paste = new Paste({
    line: (text) => {
      try {
        session.send({ id: crypto.randomUUID(), text });
      } catch (e) {
        stdout.write(`${e.message}\r\n`);
      }
    },
    interrupt: () => session.interrupt().catch(() => {}),
  });
  stdin.on("data", (chunk) => paste.push(chunk));
  for (const signal of ["SIGTERM", "SIGINT", "SIGHUP"]) process.on(signal, () => session.stop());
  report();
  return { session, server, info };
}

if (isMain(import.meta.url)) {
  const { values } = parseArgs({ options: {
    chat: { type: "string" }, cwd: { type: "string" }, resume: { type: "string" }, model: { type: "string" },
    mode: { type: "string" }, effort: { type: "string" }, claude: { type: "string" },
  } });
  if (!/^[a-z0-9-]{1,40}$/.test(values.chat ?? "") || !values.cwd) {
    console.error("usage: bridge.js --chat <id> --cwd <folder> [--resume <session>] [--model m] [--mode m] [--effort e]");
    process.exit(2);
  }
  await run({ ...values, argv: values.claude ? JSON.parse(values.claude) : undefined });
}
