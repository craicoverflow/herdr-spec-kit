// JSON-RPC 2.0, one message to a line, as the Agent Client Protocol uses it.

export class Rpc {
  /** write(line). on: {request(id, method, params), notice(method, params)}, for what the other side sends. */
  constructor(write, on) {
    this.write = (message) => write(JSON.stringify({ jsonrpc: "2.0", ...message }));
    this.on = on;
    this.calls = new Map();
    this.last = 0;
  }

  /** ms: how long to wait for the answer; 0 for as long as it takes. An error's code is on the Error. */
  call(method, params, ms = 0) {
    const id = ++this.last;
    return new Promise((resolve, reject) => {
      const timer = ms && setTimeout(() => {
        this.calls.delete(id);
        reject(new Error(`No answer to ${method}`));
      }, ms);
      this.calls.set(id, { resolve, reject, timer });
      this.write({ id, method, params });
    });
  }

  notify(method, params) { this.write({ method, params }); }

  reply(id, result) { this.write({ id, result }); }

  refuse(id, code, message) { this.write({ id, error: { code, message } }); }

  line(text) {
    let m;
    try {
      m = JSON.parse(text);
    } catch {
      return; // a hook or a wrapper printed something of its own
    }
    if (!m) return;
    if (m.method) return m.id === undefined ? this.on.notice(m.method, m.params ?? {}) : this.on.request(m.id, m.method, m.params ?? {});
    const call = this.calls.get(m.id);
    if (!call) return;
    this.calls.delete(m.id);
    clearTimeout(call.timer);
    if (m.error) call.reject(Object.assign(new Error(m.error.message ?? "It refused"), { code: m.error.code }));
    else call.resolve(m.result ?? {});
  }

  /** Nothing more will come: whatever waits hears why. */
  close(why) {
    for (const { reject, timer } of this.calls.values()) {
      clearTimeout(timer);
      reject(new Error(why));
    }
    this.calls.clear();
  }
}
