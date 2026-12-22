// The rail on the left: every run on every machine, and the agents that belong to none.

import { div } from "gpui-kit";
import { v_flex } from "gpui-base";
import { theme, agents, terminals, panes, openOverlay } from "herdr";
import { shellModal, timeAgo } from "./model.js";
import { runSections, sessions } from "./work.js";

export const RAIL = 220;

const DOT = { blocked: "blocked", working: "working", done: "done" };

function row(id, label, note, count, on, onClick) {
  const t = theme();
  return div().id(id).flex().flex_none().items_center().gap(6).w_full().px(8).py(4).rounded(6).cursor_pointer()
    .text_color(on ? t.foreground : t.muted).when(on, (el) => el.bg(t.selected))
    .hover((s) => s.bg(t.hover)).tooltip(label).on_click(onClick)
    .child(div().flex_1().min_w(0).truncate().child(label))
    .when(note, (el) => el.child(div().flex_none().text_size(10).text_color(t.dim).child(note)))
    .when(count > 0, (el) => el.child(div().flex_none().px(5).rounded(8).bg(t.blocked).text_color(t.background)
      .text_size(10).font_weight(600).child(String(count))));
}

const heading = (label) => div().flex_none().px(8).pt(8).pb(2).text_size(10).font_weight(600)
  .text_color(theme().dim).child(label);

/** `view` is the control room: its `runs`, the `file` shown, and choose(). */
export function rail(view) {
  const t = theme();
  const live = terminals();
  const found = sessions(live, agents(), view.runs ?? []);
  const docked = new Set(panes().map((p) => p.terminal));
  const now = Date.now();
  return v_flex().id("rail").flex_none().w(RAIL).h_full().overflow_y_scroll().px(6).pb(8).text_size(12)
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
        () => openOverlay(shellModal(s.term, s.label, !docked.has(s.term))))
        .child(div().flex_none().size(6).rounded(3).bg(t[DOT[s.status]] ?? t.idle)))));
}
