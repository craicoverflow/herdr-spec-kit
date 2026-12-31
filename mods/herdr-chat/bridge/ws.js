// A WebSocket server for one machine's own programs: text messages, no extensions, no dependencies.

import { createHash, timingSafeEqual } from "node:crypto";
import { createServer } from "node:http";

const GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";
const MAX_MESSAGE = 32 * 1024 * 1024;

const same = (a, b) => {
  const [x, y] = [a, b].map((v) => createHash("sha256").update(String(v ?? "")).digest());
  return timingSafeEqual(x, y);
};

/** One frame, final and unmasked, as a server sends it. */
export function frame(opcode, payload) {
  const n = payload.length;
  const head = n < 126 ? Buffer.from([0x80 | opcode, n])
    : n < 65536 ? Buffer.from([0x80 | opcode, 126, n >> 8, n & 255])
      : Buffer.concat([Buffer.from([0x80 | opcode, 127]), (() => { const b = Buffer.alloc(8); b.writeBigUInt64BE(BigInt(n)); return b; })()]);
  return Buffer.concat([head, payload]);
}

/** Reads a client's frames from chunks cut anywhere. on: {text(string), ping(payload), close(), bad(why)}. */
export class FrameReader {
  constructor(on) {
    this.on = on;
    this.buffer = Buffer.alloc(0);
    this.parts = [];
    this.size = 0;
  }

  push(chunk) {
    this.buffer = this.buffer.length ? Buffer.concat([this.buffer, chunk]) : chunk;
    while (this.next());
  }

  next() {
    const b = this.buffer;
    if (b.length < 2) return false;
    const fin = b[0] & 0x80, opcode = b[0] & 0x0f;
    if (!(b[1] & 0x80)) return this.on.bad("unmasked frame"), false;
    let n = b[1] & 0x7f, at = 2;
    if (n === 126) {
      if (b.length < 4) return false;
      n = b.readUInt16BE(2);
      at = 4;
    } else if (n === 127) {
      if (b.length < 10) return false;
      n = Number(b.readBigUInt64BE(2));
      at = 10;
    }
    if (n + this.size > MAX_MESSAGE) return this.on.bad("message too big"), false;
    if (b.length < at + 4 + n) return false;
    const mask = b.subarray(at, at + 4);
    const payload = Buffer.from(b.subarray(at + 4, at + 4 + n));
    for (let i = 0; i < n; i++) payload[i] ^= mask[i & 3];
    this.buffer = b.subarray(at + 4 + n);
    if (opcode === 8) return this.on.close(), false;
    if (opcode === 9) this.on.ping(payload);
    else if (opcode <= 2) {
      this.parts.push(payload);
      this.size += n;
      if (fin) {
        const text = Buffer.concat(this.parts).toString("utf8");
        this.parts = [];
        this.size = 0;
        this.on.text(text);
      }
    }
    return true;
  }
}

/**
 * Listens on a free port of 127.0.0.1. Refuses a client without the token, and any that sends an Origin:
 * browsers always do, so no web page can connect. onClient({send(text), close(), onText, onClose}).
 * Resolves with {port, close()}.
 */
export function serve({ token, onClient }) {
  const server = createServer((_req, res) => res.writeHead(404).end());
  const sockets = new Set();
  server.on("upgrade", (req, socket, rest) => {
    const key = req.headers["sec-websocket-key"];
    if (!key || req.headers.origin !== undefined || !same(req.headers["x-token"], token)) {
      socket.end("HTTP/1.1 403 Forbidden\r\nConnection: close\r\n\r\n");
      return;
    }
    const accept = createHash("sha1").update(key + GUID).digest("base64");
    socket.write(`HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: ${accept}\r\n\r\n`);
    socket.setNoDelay(true);
    sockets.add(socket);
    const client = {
      send: (text) => { if (socket.writable) socket.write(frame(1, Buffer.from(text, "utf8"))); },
      close: () => { if (socket.writable) socket.end(frame(8, Buffer.alloc(0))); },
      onText: () => {},
      onClose: () => {},
    };
    const reader = new FrameReader({
      text: (text) => client.onText(text),
      ping: (payload) => { if (socket.writable) socket.write(frame(10, payload)); },
      close: () => client.close(),
      bad: () => socket.destroy(),
    });
    socket.on("data", (chunk) => reader.push(chunk));
    socket.on("error", () => socket.destroy());
    socket.on("close", () => {
      sockets.delete(socket);
      client.onClose();
    });
    onClient(client);
    if (rest.length) reader.push(rest);
  });
  return new Promise((resolve, reject) => {
    server.on("error", reject);
    server.listen(0, "127.0.0.1", () => resolve({
      port: server.address().port,
      close: () => {
        for (const socket of sockets) socket.destroy();
        server.close();
      },
    }));
  });
}
