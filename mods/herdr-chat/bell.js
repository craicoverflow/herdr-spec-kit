// Tells the person when a chat needs them or has finished. A mod's code runs only while a copy of it is mounted,
// and the chat window is usually closed by then, so the bell is a copy of its own: an empty window two pixels
// wide, there while any chat runs. It says so with Herdr's own toasts and sounds.

import { closeOverlay, focused, nextCommand, notify, openOverlay, panes, playSound, props, run, settings, setShared, shared, spaces, window } from "herdr";
import { liveChats } from "./chats.js";
import { news } from "./news.js";

const MOD = "herdr-chat";
const TOLD = "herdr-chat.told"; // kept by Herdr, so that a reload or a restart repeats nothing
const LOOK = 400; // ms between looks. A copy is not drawn while Herdr is covered, so it can't wait to be redrawn
const STAY = { blocked: 10000 }; // ms a toast stays; Herdr's own time for the rest
const LINGER = 60000; // ms the bell stays after the last chat went, so that a click on its toast still works

// Every copy of the mod shares these: Herdr runs a module once.
const views = new Set(); // the chat windows, in tabs and over the work: {chat, tab, overlay, show(id)}
let ringing = 0; // when the bell last looked
let moved = 0; // when a bell last went with its layout
let wanted = null; // the chat the next window to open shows

export const windowOpened = (view) => views.add(view);
export const windowClosed = (view) => views.delete(view);

/** The chat a click asked this new window to show, once. */
export function takeWanted() {
  const id = wanted;
  wanted = null;
  return id;
}

/** The chat windows on screen. One over the work covers those in tabs. */
function inFront() {
  const all = [...views];
  const over = all.filter((v) => v.overlay);
  if (over.length) return over;
  const tab = focused()?.tab;
  const zoomed = panes().find((p) => p.tab === tab && p.zoomed);
  return !tab || (zoomed && zoomed.mod !== MOD) ? [] : all.filter((v) => v.tab === tab);
}

const looking = (id) => window()?.active === true && inFront().some((v) => v.chat?.id === id);

/** Shows a chat: in the chat window on screen, else in the tab that has it, else over the work. */
export function reveal(id) {
  const front = inFront();
  const here = front.find((v) => v.chat?.id === id) ?? front[0];
  if (here) return here.show(id);
  const there = [...views].find((v) => v.chat?.id === id && panes().some((p) => p.mod === MOD && p.tab === v.tab));
  if (there) {
    const space = spaces().find((s) => s.tabs.some((t) => t.id === there.tab));
    if (space && !space.active) run("space.select", { id: space.id });
    run("tab.select", { id: there.tab });
    return there.show(id);
  }
  wanted = id;
  run("mod.open", { name: MOD });
}

/** Puts the bell up unless it is there. `keep` brings it back when Herdr starts again. */
export function hangBell() {
  if (Date.now() - ringing < 5 * LOOK || !liveChats().length) return;
  ringing = Date.now();
  openOverlay({ mod: MOD, props: { bell: true }, kind: "window", frame: "none", width: 2, height: 2, at: { x: 0, y: 0 }, key: "herdr-chat-bell", keep: true });
}

export class Bell {
  constructor(cx) {
    this.toasts = new Map(); // chat id -> its toast
    this.last = Date.now(); // when a chat was last seen running
    ringing = Date.now();
    cx.spawn(async (cx) => {
      while (Date.now() - this.last < LINGER) {
        try {
          this.look();
        } catch (e) {
          console.error(MOD, e.message, e.stack); // one bad look must not stop the next
        }
        await cx.sleep(LOOK);
      }
      closeOverlay(props().overlay);
    });
    cx.spawn(async () => {
      for (;;) {
        const id = /^show-(.+)$/.exec(await nextCommand())?.[1];
        if (id) reveal(id);
      }
    });
  }

  look() {
    ringing = Date.now();
    const chats = liveChats();
    if (chats.length) this.last = Date.now();
    const before = shared(TOLD) ?? {};
    const { told, sound, say, hush } = news(before, chats, { looking, shown: window()?.visible === true });
    if (JSON.stringify(told) !== JSON.stringify(before)) setShared(TOLD, told); // first, so that nothing is said twice
    if (sound && settings().sounds?.enabled !== false) playSound(sound);
    for (const id of hush) this.hush(id);
    for (const { id, ...notice } of say) {
      this.hush(id);
      const timeout = STAY[told[id].state];
      this.toasts.set(id, notify({ ...notice, ...(timeout ? { timeout } : {}), action: { name: `${MOD}.show-${id}`, args: {} } }));
    }
  }

  /** Its window went. A switch of layout closes every window, so hang it again in the new one. */
  close() {
    ringing = 0;
    if (Date.now() - moved < 2000) return; // two bells must not put each other up for ever
    moved = Date.now();
    hangBell();
  }

  hush(id) {
    const toast = this.toasts.get(id);
    if (!toast) return;
    this.toasts.delete(id);
    closeOverlay(toast);
  }
}
