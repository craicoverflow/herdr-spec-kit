// What the control room's modals draw around a terminal, or in place of one. main.js hands each its
// view, whose `part` is the props the overlay was opened with (model.js builds them) and whose
// `confirm` and `sent` hold where a task action stands.

import { div } from "gpui-kit";
import { exec, hc, run, notify, theme, openOverlay, closeOverlay } from "herdr";
import { deliver, perform, readerModal, UNFOLLOWED } from "./model.js";
import { act } from "./kit.js";
import { ICONS, button, iconButton } from "./controls.js";
import { UI_FONT } from "./style.js";

// main.js, inspector.js and changes.js still take it from here, until each is restyled.
export { button };

// An overlay does not say its terminal has the keyboard until asked, once the terminal is drawn.
export function focusShell({ term }, cx) {
  cx.spawn(async (cx) => {
    await cx.sleep(100);
    run("pane.focus", { terminal: term });
  });
}

// Runs the action's hsk command on the run's machine, once per modal.
function start(view, action, { machine, tasksFile, coordinator }, cx) {
  view.confirm = null;
  view.sent = { pending: true };
  cx.notify();
  cx.spawn(async (cx) => {
    view.sent = await perform((args, input) => act(machine, args, input), action,
      { tasksFile, tell: coordinator && ((text) => deliver(hc, coordinator, text)) });
    cx.notify();
  });
}

// The buttons of a task: what to read, then what to do to it. An action that asks first
// takes the row over until confirmed or cancelled.
function controls(view, title, task) {
  if (!task) return [];
  const t = theme();
  const note = (color, value) => div().min_w(0).truncate().text_color(color).child(value);
  const { confirm, sent } = view;
  if (confirm) {
    return [
      note(t.muted, `${confirm.label} ${confirm.task}?`),
      button("confirm", `Confirm ${confirm.label.toLowerCase()}`, null,
        (_e, cx) => start(view, confirm, task, cx), false, "primary"),
      button("cancel", "Cancel", null, (_e, cx) => { view.confirm = null; cx.notify(); }),
    ];
  }
  const reads = task.docs.map((doc) => button(`read-${doc.kind}`, doc.label, null,
    () => openOverlay(readerModal(title, task.docs, doc, task.machine))));
  if (sent?.pending) return [...reads, note(t.muted, "working…")];
  if (sent?.at) {
    const at = new Date(sent.at).toTimeString().slice(0, 5);
    return [...reads, note(t.muted, `done ${at}${sent.unfollowed ? `: ${UNFOLLOWED}` : ""}`)];
  }
  return [
    ...reads,
    // One that needs words is for the control room: here the person types to the agent itself.
    ...task.actions.filter((action) => !action.ask).map((action) => button(`do-${action.kind}`, action.label,
      `${action.label} ${action.task}`, (_e, cx) => {
        if (!action.confirm) return start(view, action, task, cx);
        view.confirm = action;
        cx.notify();
      })),
    ...(sent?.error ? [note(t.blocked, `Failed: ${sent.error}`)] : []),
  ];
}

/** The title bar over a shell. Esc goes to the terminal, so this is what closes the modal. */
export function shellBar(view) {
  const { bar: { term, title, keep, task }, overlay } = view.part;
  const t = theme();
  return div().flex().items_center().gap(8).size_full().px(12).bg(t.background)
    .border_b(1).border_color(t.border).text_size(12).font_family(UI_FONT)
    .child(div().min_w(0).truncate().font_weight(600).text_color(t.foreground).child(title))
    .child(div().flex_none().font_family(view.codeFont).text_color(t.muted).child(term))
    .child(div().flex_1())
    .children(controls(view, title, task))
    .when(keep, (el) => el.child(button("keep", "Keep as tab", "Give this agent its own pane", () => {
      closeOverlay(overlay);
      run("terminal.keep", { terminal: term });
    })))
    .child(iconButton("close", ICONS.close, "Close (the agent keeps running)", () => closeOverlay(overlay)));
}

export function openPr(url, cx) {
  cx.spawn(async () => {
    try {
      const r = await exec("open", [url]);
      if (r.code !== 0) throw new Error(r.stderr.trim() || `open exited ${r.code}`);
    } catch (e) {
      notify({ title: "Could not open the PR", body: String(e?.message ?? e), level: "error" });
    }
  });
}
