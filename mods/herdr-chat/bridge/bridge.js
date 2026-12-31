#!/usr/bin/env node
// One chat's own process: its agent on one side, any number of chat windows on the other. It runs in an hc
// terminal, so it outlives the window, shows in `hc ls` with its status, and takes `hc send` like any agent.
//
//   node bridge.js --chat <id> --cwd <folder> [--agent claude | agy] [--resume <session>] [--model m] [--mode m] [--effort e]
//
// It writes <state>/<chat>.json (this user only): where to connect and with what token. For an agent that says what
// it can be set to, also <state>/<agent>.options: what to offer before the next chat with it starts.

import { randomBytes } from "node:crypto";
import { chmodSync, mkdirSync, renameSync, rmSync, writeFileSync } from "node:fs";
import { homedir } from "node:os";
import { join } from "node:path";
import { parseArgs } from "node:util";
import { AGENTS } from "../agents.js";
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
  let lastReport = "", lastOptions = null, server = null, info = null;

  const session = new Session(opts, {
    events: (seq, events) => {
      if (session) keep(); // before a window can ask about it
      const text = JSON.stringify({ t: "events", seq, events });
      for (const client of clients) client.send(text);
      for (const line of terminalLines(events, session?.conversation)) stdout.write(`${line}\r\n`);
      report();
    },
    exit: (code, why) => {
      rmSync(file, { force: true });
      const failed = code !== 0 && !session.stopping;
      if (failed) writeFileSync(join(dir, `${opts.chat}.log`), `${why || `${session.words.program} stopped with code ${code}`}\n`, { mode: 0o600 });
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

  function save(path, value) {
    writeFileSync(`${path}.${process.pid}`, JSON.stringify(value), { mode: 0o600 });
    renameSync(`${path}.${process.pid}`, path);
  }

  // What comes to be known as the agent starts: its id for the conversation, and what it offers.
  function keep() {
    if (info && info.session !== session.id) save(file, info = { ...info, session: session.id });
    const { models, modes, provider } = session.conversation.meta;
    if (!modes || models === lastOptions) return;
    lastOptions = models;
    save(join(dir, `${provider}.options`), { models, modes });
  }

  const actions = {
    send: (m) => session.send(m),
    unsend: (m) => ({ text: session.unsend(m.id) }),
    answer: (m) => session.answer(m.ask, m.answer),
    interrupt: () => session.interrupt(),
    mode: (m) => session.setMode(m.mode),
    model: (m) => session.setModel(m.model),
    effort: (m) => session.setEffort(m.effort),
    full: (m) => ({ text: session.full.get(m.id) ?? null }),
    stop: () => session.stop(),
  };

  server = await serve({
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
  info = { v: 1, chat: opts.chat, port: server.port, token, pid: process.pid, terminal: process.env.HC_TERMINAL_ID ?? null, session: session.id, cwd: opts.cwd };
  save(file, info);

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
    mode: { type: "string" }, effort: { type: "string" }, agent: { type: "string", default: "claude" },
    argv: { type: "string" }, // a stand-in for the agent's program, as JSON
  } });
  if (!/^[a-z0-9-]{1,40}$/.test(values.chat ?? "") || !values.cwd || !Object.hasOwn(AGENTS, values.agent)) {
    console.error("usage: bridge.js --chat <id> --cwd <folder> [--agent claude | agy] [--resume <session>] [--model m] [--mode m] [--effort e]");
    process.exit(2);
  }
  await run({ ...values, argv: values.argv ? JSON.parse(values.argv) : undefined });
}
