// The inspector on the right: the selected task, what can be done to it, what its worker says it checked, and
// what it produced (Artifact), its brief, handoff and diff. `view` is the control room; its `deed` is the task
// action being taken.

import { div, svg } from "gpui-kit";
import { v_flex, Button, Input, Popup, Select } from "gpui-base";
import { theme, openOverlay } from "herdr";
import {
  card, isLive, shellModal, wantsYes, mergeWarning, hasArtifactTab, hasReviewSupport, NOT_RUNNING,
} from "./model.js";
import { askedSince, diffTotals, modelOptions, reviewButtonState } from "./review.js";
import { dependents } from "./work.js";
import { ICONS, button, colors, focusStyle, iconButton, tab } from "./controls.js";
import { openPr } from "./modal.js";
import { docBody } from "./reader.js";
import { ICON_SIZE, RADIUS_MD, RADIUS_SM, UI_FONT } from "./style.js";

export const INSPECTOR = 400;
const TRIGGER_H = 20; // as tall as a button of controls.js

// [mark, its colour in the palette, name]
const RESULT = {
  pass: ["✓", (p) => p.results.pass, "pass"],
  fail: ["✗", (p) => p.results.fail, "fail"],
  not_checked: ["○", (p) => p.boxMuted, "not checked"],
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
    .child(div().flex_none().w(12).text_size(12).text_color(color(colors())).child(mark))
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
  const cancel = () => button("deed-cancel", "Cancel", null, (_e, cx) => view.endDeed(cx), false, "quiet");
  // A failed push that wants a yes is asking too: its button is the panel's one primary.
  const forcing = Boolean(deed?.error && wantsYes(deed.item, deed.error));
  const out = [];
  if (deed?.asking) {
    const { action, input } = deed;
    const warning = action.kind === "merge" ? mergeWarning(task, view.unsentCount(task)) : null;
    out.push(line()
      .when(input, (el) => el.child(Input.new(input).flex_1().min_w(200).px(8).py(4).rounded(RADIUS_MD).border(1)
        .border_color(view.typing === input ? colors().focusRing : t.border).bg(t.background)
        .text_color(t.foreground)))
      .when(!input, (el) => el.child(div().text_color(t.muted).child(`${action.label}: ${task.id}?`)))
      .when(warning, (el) => el.child(div().w_full().whitespace_normal().text_color(t.blocked).child(warning)))
      .child(button("deed-go", input ? "Send" : `Confirm ${action.label.toLowerCase()}`, null,
        (_e, cx) => view.doDeed({}, cx), false, "primary"))
      .child(cancel()));
  } else {
    out.push(line()
      .when(live, (el) => el.child(button("shell", "Open shell", "Watch the agent and type to it (Enter)",
        () => openOverlay(shellModal(task.term, card(task).heading, true, view.around(task))),
        false, forcing ? "secondary" : "primary")))
      .children(list.map((action) => button(`act-${action.kind}`, action.label, null,
        (_e, cx) => view.startDeed(action, cx), Boolean(deed?.pending))))
      .when(task.pr, (el) => el.child(button("open-pr", "Open PR", task.pr,
        (_e, cx) => openPr(task.pr, cx), !/^https?:\/\//.test(task.pr)))));
  }
  if (deed?.pending) out.push(text(11, t.muted, `${deed.action.label}: working…`));
  if (deed?.done) out.push(text(11, t.muted, deed.done));
  if (deed?.error) {
    out.push(text(11, t.blocked, `Failed: ${deed.error}`));
    if (forcing) {
      out.push(line().child(button("deed-force", "Yes, do it anyway", "The push may clear the PR's approval",
        (_e, cx) => view.doDeed({ force: true }, cx), false, "primary")).child(cancel()));
    }
  }
  return out;
}

function links(view, label, ids) {
  const t = theme();
  if (!ids.length) return [];
  return [div().flex().flex_wrap().items_center().gap(6).text_size(11)
    .child(div().text_color(t.muted).child(label))
    .children(ids.map((id) => button(`to-${label}-${id}`, id, null, (_e, cx) => view.select(id, cx), false, "quiet")))];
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

// The model dropdown beside Review. A pick is for one review only, so the view drops it after. The trigger is
// not a button of controls.js: those keep a press to themselves, and the Select has to see it to open.
function picker(view, options) {
  const t = theme();
  const p = colors();
  const { menu } = view;
  const items = options.groups.flatMap((g) => g.items ?? [g]);
  const picked = items.find((i) => i.id === menu.pick) ?? items[0];
  const look = p.button.secondary;
  const trigger = focusStyle(div().id("review-model"), p).flex().items_center().gap(4).h(TRIGGER_H).px(10).rounded(RADIUS_MD)
    .border(1).border_color(look.border).bg(look.fill).text_color(look.text).cursor_pointer()
    .hover((s) => s.bg(look.hover)).active((s) => s.bg(look.pressed))
    .track_focus(menu.trigger)
    .when(options.error, (el) => el.tooltip(options.error))
    .child(picked.label)
    .child(svg(ICONS.chevronDown).size(ICON_SIZE).flex_none().text_color(look.text));
  const row = (item) => {
    const i = items.indexOf(item);
    return div().id(`model-${i}`).flex().flex_none().items_center().gap(8).px(8).py(3).rounded(RADIUS_SM)
      .cursor_pointer().text_color(t.foreground)
      .when(item === picked, (el) => el.font_weight(600).bg(p.tab.active.fill))
      .when(i === menu.hi, (el) => el.bg(p.pressed))
      .when(i !== menu.hi, (el) => el.hover((s) => s.bg(p.hover)))
      .active((s) => s.bg(p.pressed))
      .child(item.label)
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((_e, cx) => { cx.stop_propagation(); view.pickModel(item.id, cx); });
  };
  const list = () => v_flex().id("review-models").track_focus(menu.list).w(240).max_h(280).overflow_y_scroll()
    .mt(4).p(4).rounded(RADIUS_MD).border(1).border_color(t.border).bg(t.popover).font_family(UI_FONT)
    .text_size(12)
    .children(options.groups.flatMap((g) => (g.items
      ? [div().flex_none().px(8).pt(6).text_size(11).text_color(t.dim).child(g.cli), ...g.items.map(row)]
      : [row(g)])));
  return Select.new("review-pick").accessibility_label("Review model").open(menu.open)
    .track_focus(menu.trigger).content_focus_handle(menu.list)
    .on_open_change((open, cx) => view.openMenu(open, cx))
    .child(Popup.new("review-list", trigger).anchor("top_left")
      .when(menu.open, (el) => el.content(list())));
}

/** The Review button and its model dropdown, for `task`. */
export function reviewControl(view, task) {
  const entry = view.artifacts[view.taskKey(task.id)];
  const { coordinator } = view.around(task);
  const { label, disabled, tooltip } = reviewButtonState({
    task,
    liveCoordinator: Boolean(coordinator),
    filesLoaded: Boolean(entry?.result),
    hasFiles: Boolean(entry?.result?.files.length),
    askedAt: askedSince(view.asked[view.taskKey(task.id)], task.review),
    now: Date.now(),
    notRunningText: NOT_RUNNING,
  });
  const { review_models: models, review_models_error: error } = view.report.run;
  return div().flex().flex_wrap().items_center().gap(6).w_full()
    .child(button("review", label, tooltip, (_e, cx) => view.askReview(task, cx), disabled))
    .child(picker(view, modelOptions(models, error)));
}

// diffTotals' line, its counts in the code font.
function totals(view, files) {
  const [count, counts] = diffTotals(files).split(" · ");
  return div().flex().gap(4).text_color(theme().muted).child(`${count} ·`)
    .child(div().font_family(view.codeFont).child(counts));
}

// What the task produced: its changed files, or with none its handoff.
function artifact(view, task) {
  const t = theme();
  const p = colors();
  const key = view.taskKey(task.id);
  const { result, error } = view.artifacts[key] ?? {};
  const files = result?.files ?? [];
  const open = (path) => (_e, cx) => view.openReview(task, path, cx);
  // Enter opens the row, and must not reach the room, where it opens the shell.
  const file = (f, i) => focusStyle(Button.new(`file-${i}`), p).flex().flex_none().w_full().rounded(RADIUS_SM)
    .border(1).border_color(`${p.focusRing.slice(0, 7)}00`)
    .on_click(open(f.path))
    .child(div().id(`file-${i}-face`).flex().items_center().gap(8).w_full().px(4).py(2).rounded(RADIUS_SM)
      .cursor_pointer().tooltip(f.old_path ? `${f.old_path} → ${f.path}` : f.path)
      .hover((s) => s.bg(p.hover)).active((s) => s.bg(p.pressed))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((e, cx) => { cx.stop_propagation(); open(f.path)(e, cx); })
      .child(div().flex_none().w(60).text_size(11).text_color(t.dim).child(f.status))
      .child(div().flex_1().min_w(0).truncate().font_family(view.codeFont).text_size(12).line_height("18px")
        .text_color(t.foreground).child(f.path))
      .child(div().flex_none().text_size(11).text_color(t.muted)
        .when(!f.binary, (el) => el.font_family(view.codeFont))
        .child(f.binary ? "binary" : `+${f.added} −${f.removed}`)));
  const row = (el, i) => div().flex_none().w_full()
    .on_key_down((e, cx) => { if (e.key === "enter") cx.stop_propagation(); })
    .child(file(el, i));
  const asked = view.askError?.key === key ? view.askError.error : null;
  return v_flex().id("artifact").flex_1().min_h(0).gap(8).py(10)
    .child(v_flex().flex_none().gap(8).px(12).text_size(12)
      .child(div().flex().flex_wrap().items_center().gap(8).w_full()
        .when(task.pr, (el) => el.child(button("pr-pill",
          task.pr_number == null ? "PR" : `PR #${task.pr_number}`, task.pr,
          (_e, cx) => openPr(task.pr, cx), !/^https?:\/\//.test(task.pr))))
        .when(files.length, (el) => el
          .child(totals(view, files))
          .child(button("open-review", "Open review", null, open(null), false,
            view.deed?.asking ? "secondary" : "primary"))))
      .when(hasReviewSupport(view.report), (el) => el.child(reviewControl(view, task)))
      .when(asked, (el) => el.child(text(11, t.blocked, `Not sent: ${asked}`)))
      .when(error, (el) => el.child(text(11, t.blocked, `Could not read the changes: ${error}`)))
      .when(!result && !error, (el) => el.child(text(12, t.muted, "Reading the changes…")))
      .when(result && !files.length && result.why && result.why !== "no changes",
        (el) => el.child(text(12, t.muted, result.why)))
      .when(result && !files.length && !task.handoff,
        (el) => el.child(text(12, t.muted, "Nothing recorded for this task."))))
    .when(files.length, (el) => el.child(v_flex().id("files").flex_1().min_h(0).overflow_y_scroll()
      .gap(2).px(8).children(files.map(row))))
    .when(result && !files.length && task.handoff, (el) => el.child(docBody(view.pane)));
}

export function inspector(view, node, terminals) {
  const t = theme();
  const { docs } = view.around(node.task);
  const artifacts = hasArtifactTab(view.report, node.task);
  const pane = (kind, label, onClick) => tab(`tab-${kind}`, label, view.openTab === kind, onClick);
  // Keyed by task and tab, so a new one starts clear instead of easing out of the last.
  const body = v_flex().id(`body-${node.id}-${view.openTab}`).flex_1().w_full().min_h(0)
    .opacity(view.fading ? 0 : 1).transition("opacity", view.fadeMs)
    .child(view.openTab === "overview" ? overview(view, node, isLive(node.task.term, terminals))
      : view.openTab === "artifact" ? artifact(view, node.task) : docBody(view.pane));
  return v_flex().flex_none().w(INSPECTOR).h_full().min_h(0).border_l(1).border_color(t.border)
    .font_family(view.uiFont)
    .child(div().flex().flex_none().items_start().gap(8).px(12).pt(10)
      .child(div().flex_1().min_w(0).child(text(13, t.foreground, card(node.task).heading).font_weight(600)))
      .child(iconButton("unselect", ICONS.close, "Close (Esc)", (_e, cx) => view.select(null, cx))))
    .child(div().flex().flex_none().flex_wrap().gap(6).px(12).py(8).text_size(11)
      .border_b(1).border_color(t.border)
      .when(artifacts, (el) => el.child(pane("artifact", "Artifact",
        (_e, cx) => view.showTab({ kind: "artifact" }, cx))))
      .child(pane("overview", "Overview", (_e, cx) => view.showTab(null, cx)))
      .children(docs.map((doc) => pane(doc.kind, doc.label, (_e, cx) => view.showTab(doc, cx)))))
    .child(body);
}
