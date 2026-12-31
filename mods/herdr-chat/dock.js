// The card above the composer: what the agent waits on, whole enough to decide, and the ways to answer it.

import { div } from "gpui-kit";
import { TextView, h_flex, v_flex } from "gpui-base";
import { button, codeText, colors, diffLines, icon } from "./parts.js";
import { RADIUS_MD, RADIUS_SM } from "./style.js";

const box = (child) => {
  const { t } = colors();
  return div().id("ask-body").w_full().max_h(300).overflow_y_scroll().rounded(RADIUS_MD).border(1).border_color(t.border).bg(t.background).child(child);
};

function body(ask) {
  const { t } = colors();
  if (ask.kind === "plan") {
    return box(div().w_full().px(12).py(8).text_size(13).text_color(t.foreground)
      .child(TextView.markdown(`plan-${ask.id}`, ask.plan).selectable(true).raw_html(false)));
  }
  if (ask.kind === "edit") return ask.diff ? box(diffLines(ask.diff, ask.path)) : div();
  return box(div().w_full().px(10).py(7).child(codeText(ask.code || " ", t.foreground)));
}

/**
 * The agent's questions. picks: Map of question to the Set of labels chosen so far.
 * One question with one choice is answered by the click; anything else collects first.
 */
function questions(ask, picks, on) {
  const p = colors(), { t } = p;
  return v_flex().id("ask-body").w_full().max_h(380).overflow_y_scroll().gap(12).children(ask.questions.map((q, n) => v_flex().w_full().gap(5)
    .child(div().w_full().text_size(13.5).font_semibold().text_color(t.foreground).whitespace_normal().child(q.question))
    .children(q.options.map((o, i) => {
      const chosen = picks.get(q.question)?.has(o.label);
      return h_flex().id(`option-${n}-${i}`).w_full().px(10).py(6).gap(9).items_start().rounded(RADIUS_MD).border(1)
        .border_color(chosen ? p.focusRing : t.border).cursor_pointer()
        .when(chosen, (el) => el.bg(p.pressed)).hover((s) => s.bg(p.hover))
        .on_click((_e, cx) => on.pick(ask, q, o.label, cx))
        .child(div().flex_none().mt(4).size(10).rounded(q.multi ? RADIUS_SM - 2 : 5).border(1).border_color(chosen ? p.focusRing : t.muted)
          .when(chosen, (el) => el.bg(p.focusRing)))
        .child(v_flex().flex_1().min_w(0)
          .child(div().w_full().text_size(13).text_color(t.foreground).whitespace_normal().child(o.label))
          .when(o.description, (el) => el.child(div().w_full().text_size(12).text_color(t.muted).whitespace_normal().child(o.description))));
    }))));
}

/** Asked before the first chat in a folder. on: {yes, no}. */
export function trustCard(folder, on) {
  const p = colors(), { t } = p;
  const look = p.status.amber;
  return v_flex().id("trust").w_full().p(12).gap(9).rounded(10).border(1).border_color(look.border).bg(t.surface)
    .child(h_flex().w_full().gap(8).items_center().child(icon("alert", look.text, 14))
      .child(div().text_size(13).font_semibold().text_color(t.foreground).child("Trust this folder?")))
    .child(codeText(folder, t.foreground))
    .child(div().w_full().text_size(12.5).text_color(t.muted).whitespace_normal()
      .child("Its own settings, such as hooks, can run commands without asking you."))
    .child(h_flex().gap(7).child(button("trust-yes", "Trust and start", on.yes, { variant: "primary" })).child(button("trust-no", "Cancel", on.no, { variant: "quiet" })));
}

export const answeredAll = (ask, picks) => ask.questions.every((q) => picks.get(q.question)?.size);
export const needsSend = (ask) => ask.questions.length > 1 || ask.questions.some((q) => q.multi);

/** ask: asks.js's card. agent: its name. more: how many wait behind it. busy: its answer is on its way. on: {answer, pick, submit}. */
export function askCard({ ask, agent, more, picks, busy, on }) {
  const p = colors(), { t } = p;
  const look = p.status.amber;
  const say = (label, answer, variant, tooltip) => button(`ask-${label}`, label, (cx) => on.answer(ask, answer, cx), { variant, off: busy, tooltip });
  const buttons = {
    plan: () => [
      say("Approve, accept edits", { allow: true, mode: "acceptEdits" }, "primary", "⌘Enter"),
      say("Approve, ask before edits", { allow: true, mode: "default" }),
      say("Keep planning", { allow: false, message: "The user wants to keep planning. Ask what to change." }, "quiet"),
    ],
    questions: () => [
      ...(needsSend(ask) ? [button("ask-send", "Send answers", (cx) => on.submit(ask, cx), { variant: "primary", off: busy || !answeredAll(ask, picks), tooltip: "⌘Enter" })] : []),
      say("Skip", { allow: false, message: "The user skipped this. Go on with your best judgment, or ask another way." }, "quiet"),
    ],
  }[ask.kind] ?? (() => [
    say("Allow", { allow: true }, "primary", "⌘Enter"),
    ...ask.choices.map((c) => say(c.label, { allow: true, choice: c.index })),
    say("Decline", { allow: false }, "quiet"),
  ]);
  return v_flex().id(`ask-${ask.id}`).w_full().p(12).gap(9).rounded(10).border(1).border_color(look.border).bg(t.surface)
    .child(h_flex().w_full().gap(8).items_center()
      .child(icon("alert", look.text, 14))
      .child(div().flex_1().min_w(0).truncate().text_size(13).font_semibold().text_color(t.foreground)
        .child(ask.kind === "questions" ? `${agent} has a question` : ask.title))
      .when(more, (el) => el.child(div().flex_none().text_size(12).text_color(t.muted).child(`${more} more after this`))))
    .when(ask.reason, (el) => el.child(div().w_full().text_size(12).text_color(t.muted).whitespace_normal().child(ask.reason)))
    .child(ask.kind === "questions" ? questions(ask, picks, on) : body(ask))
    .child(h_flex().w_full().flex_wrap().gap(7).children(buttons()));
}
