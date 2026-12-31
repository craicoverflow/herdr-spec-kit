// One conversation as data, and the only code that changes it. The bridge builds it and the mod mirrors it
// by applying the same events, so the two cannot disagree. Pure: no herdr, gpui-kit or node.
//
// items: what the transcript shows, in order. {id, kind, ...}
//   user  {text, images, state: "held" | "sending" | "queued" | "sent" | "failed", error}
//   text  {text, done}          think {text, done}
//   tool  {name, title, input, state: "preparing" | "running" | "waiting" | "ok" | "error" | "declined" | "stopped",
//          result, more, diff, steps, last}
//   note  {text, tone: "quiet" | "error"}
// asks: what waits on the person (asks.js). meta: the session (model, mode, state, usage, ...).

export const empty = () => ({ items: [], asks: [], meta: {} });

export class Conversation {
  constructor(state = empty()) {
    this.clock = 0;
    this.load(state);
  }

  load(state) {
    this.items = state.items;
    this.asks = state.asks;
    this.meta = state.meta;
    this.outer = ++this.clock; // new each time something other than an item changes
    this.revs = new Map(this.items.map((item) => [item.id, ++this.clock]));
    this.reindex();
  }

  /** A number that is new each time the item changes, so a view can tell whether to redraw it. */
  rev(id) {
    return this.revs.get(id) ?? 0;
  }

  snapshot() {
    return { items: this.items, asks: this.asks, meta: this.meta };
  }

  get(id) {
    const i = this.at.get(id);
    return i === undefined ? undefined : this.items[i];
  }

  /** Applies one event. Returns the id of the item it changed, or null. */
  apply(ev) {
    const id = this.change(ev);
    if (id) this.revs.set(id, ++this.clock);
    else this.outer = ++this.clock;
    return id;
  }

  change(ev) {
    switch (ev.k) {
      case "item": {
        const i = this.at.get(ev.item.id);
        if (i === undefined) {
          this.at.set(ev.item.id, this.items.length);
          this.items.push(ev.item);
        } else {
          this.items[i] = ev.item;
        }
        return ev.item.id;
      }
      case "delta": {
        const item = this.get(ev.id);
        if (!item) return null;
        item.text = (item.text ?? "") + ev.text;
        return ev.id;
      }
      case "patch": {
        const item = this.get(ev.id);
        if (!item) return null;
        Object.assign(item, ev.set);
        return ev.id;
      }
      // A message the agent took mid-turn belongs where it was read, not where it was typed.
      case "last": {
        const i = this.at.get(ev.id);
        if (i === undefined || i === this.items.length - 1) return null;
        this.items.push(...this.items.splice(i, 1));
        this.reindex();
        return ev.id;
      }
      case "drop": {
        const i = this.at.get(ev.id);
        if (i === undefined) return null;
        this.items.splice(i, 1);
        this.reindex();
        return null;
      }
      case "meta":
        Object.assign(this.meta, ev.set);
        return null;
      case "ask":
        this.asks = [...this.asks.filter((a) => a.id !== ev.ask.id), ev.ask];
        return null;
      case "askEnd":
        this.asks = this.asks.filter((a) => a.id !== ev.id);
        return null;
      default:
        return null; // a newer bridge's event
    }
  }

  reindex() {
    this.at = new Map(this.items.map((item, i) => [item.id, i]));
  }
}

/** The same events with runs of deltas to one item joined, so a burst of tokens is one redraw. */
export function coalesce(events) {
  const out = [];
  for (const ev of events) {
    const prev = out[out.length - 1];
    if (ev.k === "delta" && prev?.k === "delta" && prev.id === ev.id) out[out.length - 1] = { ...prev, text: prev.text + ev.text };
    else out.push(ev);
  }
  return out;
}
