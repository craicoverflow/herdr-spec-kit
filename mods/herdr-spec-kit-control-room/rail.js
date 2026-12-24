// The rail on the left: every run on every machine, and the agents that belong to none.

import { div } from "gpui-kit";
import { v_flex, Button } from "gpui-base";
import { theme, agents, terminals, panes, openOverlay } from "herdr";
import { shellModal, timeAgo } from "./model.js";
import { runSections, sessions } from "./work.js";
import { colors, focusStyle } from "./controls.js";
import { RADIUS_MD, UI_FONT } from "./style.js";

export const RAIL = 220;

const DOT = { blocked: "blocked", working: "working", done: "done" };

// A Button, for the focus ring and the keys, around a face that takes the mouse, as controls.js does.
// `dot` is the colour of an agent's status mark.
function row(id, label, note, count, on, onClick, dot) {
  const t = theme();
  const p = colors();
  const face = div().id(`${id}-face`).flex().items_center().gap(6).w_full().px(7).py(3).rounded(RADIUS_MD - 1)
    .cursor_pointer().text_color(on ? t.foreground : t.muted).when(on, (el) => el.bg(t.selected))
    .when(!on, (el) => el.hover((s) => s.bg(p.hover)))
    .active((s) => s.bg(on ? p.button.secondary.pressed : p.pressed))
    .tooltip(label)
    .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
    .on_click((e, cx) => {
      cx.stop_propagation();
      onClick(e, cx);
    })
    .child(div().flex_1().min_w(0).truncate().child(label))
    .when(note, (el) => el.child(div().flex_none().text_size(10).text_color(t.muted).child(note)))
    .when(count > 0, (el) => el.child(div().flex_none().px(5).rounded(RADIUS_MD).bg(t.blocked)
      .text_color(t.background).text_size(10).font_weight(600).child(String(count))))
    .when(dot, (el) => el.child(div().flex_none().size(6).rounded(3).bg(dot)));
  // Enter opens the row, and must not reach the room, where it opens the shell.
  return div().flex_none().w_full()
    .on_key_down((e, cx) => {
      if (e.key === "enter") cx.stop_propagation();
    })
    .child(focusStyle(Button.new(id), p).flex().w_full().rounded(RADIUS_MD).border(1)
      .border_color(`${p.focusRing.slice(0, 7)}00`)
      .on_click(onClick)
      .child(face));
}

const heading = (label) => div().flex_none().px(8).pt(8).pb(2).text_size(10).font_weight(600)
  .text_color(theme().muted).child(label);

/** `view` is the control room: its `runs`, the `file` shown, and choose(). */
export function rail(view) {
  const t = theme();
  const live = terminals();
  const found = sessions(live, agents(), view.runs ?? []);
  const docked = new Set(panes().map((p) => p.terminal));
  const now = Date.now();
  return v_flex().id("rail").flex_none().w(RAIL).h_full().overflow_y_scroll().px(6).pb(8).text_size(12)
    .font_family(UI_FONT)
    .border_r(1).border_color(t.border)
    .children(runSections(view.runs ?? []).flatMap((section) => [
      heading(section.title),
      ...section.runs.map((run) => row(`run-${run.id}`, run.title || run.key,
        [run.machine, run.finished_at && timeAgo(run.finished_at, now)].filter(Boolean).join(" · "),
        run.finished_at ? 0 : run.needs_you, run.id === view.file, (_e, cx) => view.choose(run.id, cx))),
    ]))
    .when(view.runs && !view.runs.length, (el) => el.child(heading("No runs yet")))
    .when(found.length, (el) => el.child(heading("Agents")).children(found.map((s) =>
      row(`agent-${s.term}`, s.label, null, 0, false,
        () => openOverlay(shellModal(s.term, s.label, !docked.has(s.term))),
        // Not t.idle: it is under 3:1 on paper.
        t[DOT[s.status]] ?? t.muted))));
}
