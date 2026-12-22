// The inspector on the right: the selected task, what can be done to it, what its worker says it checked, and
// its brief, handoff and diff. `view` is the control room; its `deed` is the task action being taken.

import { div } from "gpui-kit";
import { v_flex, Input } from "gpui-base";
import { theme, openOverlay } from "herdr";
import { card, isLive, shellModal, wantsYes } from "./model.js";
import { dependents } from "./work.js";
import { button, openPr } from "./modal.js";
import { docBody } from "./reader.js";

export const INSPECTOR = 400;

const RESULT = {
  pass: ["✓", "ansi2", "pass"],
  fail: ["✗", "blocked", "fail"],
  not_checked: ["○", "dim", "not checked"],
};

const text = (size, color, value) => div().w_full().whitespace_normal().text_size(size)
  .line_height(`${size * 1.45}px`).text_color(color).child(value);

const heading = (label, note) => div().flex().flex_wrap().items_center().gap(6).pt(6).text_size(11)
  .child(div().font_weight(600).text_color(theme().foreground).child(label))
  .when(note, (el) => el.child(div().text_color(theme().dim).child(note)));

function criterion({ text: said, result, evidence }, i) {
  const t = theme();
  const [mark, color, name] = RESULT[result] ?? RESULT.not_checked;
  return div().id(`criterion-${i}`).flex().flex_none().items_start().gap(8).w_full().tooltip(name)
    .child(div().flex_none().w(12).text_size(12).text_color(t[color]).child(mark))
    .child(v_flex().flex_1().min_w(0).gap(2)
      .child(text(12, t.foreground, said))
      .child(text(11, t.muted, evidence ? `${name}: ${evidence}` : name)));
}

// The buttons, or the question the pressed one asks.
function actions(view, task, live) {
  const t = theme();
  const { deed } = view;
  const list = view.around(task).actions;
  const line = () => div().flex().flex_wrap().items_center().gap(6).w_full().text_size(12);
  const cancel = () => button("deed-cancel", "Cancel", null, (_e, cx) => view.endDeed(cx));
  const out = [];
  if (deed?.asking) {
    const { action, input } = deed;
    out.push(line()
      .when(input, (el) => el.child(Input.new(input).flex_1().min_w(200).px(8).py(4).rounded(6).border(1)
        .border_color(t.border).bg(t.background).text_color(t.foreground)))
      .when(!input, (el) => el.child(div().text_color(t.muted).child(`${action.label}: ${task.id}?`)))
      .child(button("deed-go", input ? "Send" : `Confirm ${action.label.toLowerCase()}`, null,
        (_e, cx) => view.doDeed({}, cx)))
      .child(cancel()));
  } else {
    out.push(line()
      .when(live, (el) => el.child(button("shell", "Open shell", "Watch the agent and type to it (Enter)",
        () => openOverlay(shellModal(task.term, card(task).heading, true, view.around(task))))))
      .children(list.map((action) => button(`act-${action.kind}`, action.label, null,
        (_e, cx) => view.startDeed(action, cx), Boolean(deed?.pending))))
      .when(task.pr, (el) => el.child(button("open-pr", "Open PR", task.pr,
        (_e, cx) => openPr(task.pr, cx), !/^https?:\/\//.test(task.pr)))));
  }
  if (deed?.pending) out.push(text(11, t.muted, `${deed.action.label}: working…`));
  if (deed?.done) out.push(text(11, t.muted, deed.done));
  if (deed?.error) {
    out.push(text(11, t.blocked, `Failed: ${deed.error}`));
    if (wantsYes(deed.item, deed.error)) {
      out.push(line().child(button("deed-force", "Yes, do it anyway", "The push may clear the PR's approval",
        (_e, cx) => view.doDeed({ force: true }, cx))).child(cancel()));
    }
  }
  return out;
}

function links(view, label, ids) {
  const t = theme();
  if (!ids.length) return [];
  return [div().flex().flex_wrap().items_center().gap(6).text_size(11)
    .child(div().text_color(t.muted).child(label))
    .children(ids.map((id) => button(`to-${label}-${id}`, id, null, (_e, cx) => view.select(id, cx))))];
}

function overview(view, node, live) {
  const t = theme();
  const { task } = node;
  const { summary } = card(task);
  const facts = [node.status, node.cost, task.ctx_pct == null ? null : `${Math.round(task.ctx_pct)}% context`,
    task.waiting_on ? `waiting on ${task.waiting_on}` : null].filter(Boolean).join(" · ");
  return v_flex().id("overview").flex_1().min_h(0).overflow_y_scroll().gap(8).px(12).py(10)
    .child(text(12, t.muted, facts))
    .children(actions(view, task, live))
    .when(summary, (el) => el.child(text(12, t.foreground, summary)))
    .when(task.criteria?.length, (el) => el
      .child(heading("Acceptance criteria", "as reported by the worker, not verified"))
      .children((task.criteria ?? []).map(criterion)))
    .children(links(view, "Needs", task.needs.map((n) => n.id)))
    .children(links(view, "Needed by", dependents(view.report, task)))
    .when(node.chips.length, (el) => el.child(heading("Attempts"))
      .children(node.chips.map((a) => text(11, t.muted, `${a.text} · ${a.tip}`))))
    .when(task.last_handoff_line, (el) => el.child(heading("Last handoff line"))
      .child(text(12, t.muted, task.last_handoff_line)));
}

export function inspector(view, node, terminals) {
  const t = theme();
  const { docs } = view.around(node.task);
  const tab = (kind, label, onClick) => button(`tab-${kind}`, view.openTab === kind ? `● ${label}` : label, null, onClick);
  return v_flex().flex_none().w(INSPECTOR).h_full().min_h(0).border_l(1).border_color(t.border)
    .child(div().flex().flex_none().items_start().gap(8).px(12).pt(10)
      .child(div().flex_1().min_w(0).child(text(13, t.foreground, card(node.task).heading).font_weight(600)))
      .child(button("unselect", "✕", "Close (Esc)", (_e, cx) => view.select(null, cx))))
    .child(div().flex().flex_none().flex_wrap().gap(6).px(12).py(8).text_size(11)
      .border_b(1).border_color(t.border)
      .child(tab("overview", "Overview", (_e, cx) => view.showTab(null, cx)))
      .children(docs.map((doc) => tab(doc.kind, doc.label, (_e, cx) => view.showTab(doc, cx)))))
    .child(view.openTab === "overview" ? overview(view, node, isLive(node.task.term, terminals)) : docBody(view.pane));
}
