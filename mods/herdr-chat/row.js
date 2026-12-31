// One row of the transcript, as a view of its own: a new token redraws this row and nothing else.
// props: {row (transcript.js), agent (its name), open, full, still, on: {toggle, copy, whole, unsend}}.

import { View, div } from "gpui-kit";
import { TextView, h_flex, v_flex } from "gpui-base";
import { button, codeText, colors, diffLines, frame, icon } from "./parts.js";
import { foldTitle, isEdit, keepBreaks, sendState, toolMeta } from "./transcript.js";
import { RADIUS_MD } from "./style.js";

const PREVIEW = 12; // lines of an edit shown before it is opened
const SPIN = ["⠋", "⠙", "⠹", "⠸", "⠼", "⠴", "⠦", "⠧", "⠇", "⠏"];

export const spinner = (still, color) => (still ? div().child(SPIN[0]) : div().frames(SPIN, 90)).flex_none().text_color(color);

export class Row extends View {
  init(props) { this.p = props; }

  update(props) { this.p = props; }

  render() {
    const { row } = this.p;
    const draw = { user: said, text: words, think: thought, tool: step, fold: folded, note: noted }[row.type];
    return draw ? draw(this.p) : div();
  }
}

function said({ row: { item }, agent, on }) {
  const p = colors(), { t } = p;
  const state = sendState(item, agent);
  const failed = item.state === "failed";
  return v_flex().w_full().pt(14).pb(6).gap(4)
    .child(v_flex().w_full().px(12).py(9).gap(4).rounded(10).bg(t.raised)
      .when(item.state !== "sent" && !failed, (el) => el.opacity(0.75))
      .when(item.text, (el) => el.child(div().w_full().text_size(13.5).text_color(t.foreground)
        .child(TextView.markdown(`user-${item.id}`, keepBreaks(item.text)).selectable(true).raw_html(false))))
      .when(item.images, (el) => el.child(h_flex().gap(5).items_center().text_size(12).text_color(t.muted)
        .child(icon("attach", t.muted, 12)).child(item.images === 1 ? "1 image" : `${item.images} images`))))
    .when(state, (el) => el.child(h_flex().px(12).gap(8).items_center().text_size(12).text_color(failed ? p.status.red.text : t.muted)
      .child(state)
      .when(item.state === "held", (line) => line.child(button(`unsend-${item.id}`, "Edit", (cx) => on.unsend(item, cx), { variant: "quiet" })))
      .when(failed, (line) => line.child(button(`copy-${item.id}`, "Copy", (cx) => on.copy(item.text, cx), { variant: "quiet" })))));
}

function words({ row: { item } }) {
  const { t } = colors();
  return div().w_full().py(5).text_size(13.5).text_color(t.foreground)
    .child(TextView.markdown(`text-${item.id}`, keepBreaks(item.text)).selectable(true).raw_html(false));
}

const line = (id, onClick) => h_flex().id(id).w_full().min_h(26).px(6).gap(8).items_center().rounded(RADIUS_MD).text_size(12.5)
  .when(onClick, (el) => el.cursor_pointer().hover((s) => s.bg(colors().hover)).on_click((_e, cx) => onClick(cx)));

const chevron = (open) => icon(open ? "chevron-down" : "chevron-right", colors().t.dim, 12);

function thought({ row: { item, inside }, open, still, on }) {
  const { t } = colors();
  if (!item.done && !item.text) return line(item.id).child(spinner(still, t.muted)).child(div().text_color(t.muted).child("Thinking…"));
  return v_flex().w_full().when(inside, (el) => el.pl(16))
    .child(line(item.id, (cx) => on.toggle(item.id, cx))
      .child(item.done ? chevron(open) : spinner(still, t.muted))
      .child(div().text_color(t.muted).child(item.done ? "Thought" : "Thinking…")))
    .when(open || !item.done, (el) => el.child(div().w_full().pl(26).pb(6).text_size(12.5).text_color(t.muted)
      .child(TextView.markdown(`think-${item.id}`, item.text).selectable(true).raw_html(false))));
}

function folded({ row, on }) {
  const { t } = colors();
  return line(row.id, (cx) => on.toggle(row.id, cx)).child(chevron(row.open))
    .child(div().text_color(t.muted).truncate().child(foldTitle(row.items)));
}

function noted({ row: { item } }) {
  const p = colors(), { t } = p;
  const bad = item.tone === "error";
  return h_flex().w_full().py(6).gap(10).items_center().text_size(12).text_color(bad ? p.status.red.text : t.muted)
    .when(!bad, (el) => el.child(div().flex_1().h(1).bg(t.border)))
    .child(div().when(bad, (el) => el.flex_1()).min_w(0).whitespace_normal().child(item.text))
    .when(!bad, (el) => el.child(div().flex_1().h(1).bg(t.border)));
}

const LOOK = { ok: "teal", error: "red", stopped: "slate", declined: "slate", waiting: "amber", running: "cyan", preparing: "cyan" };

function step({ row: { item, inside }, open, full, still, on }) {
  const p = colors(), { t } = p;
  const look = p.status[LOOK[item.state]];
  const busy = item.state === "running" || item.state === "preparing";
  const rows = item.diff;
  const shown = rows && (open ? rows : isEdit(item) ? rows.slice(0, PREVIEW) : null);
  const meta = toolMeta(item);
  return v_flex().w_full().when(inside, (el) => el.pl(16))
    .child(line(item.id, (cx) => on.toggle(item.id, cx))
      .child(h_flex().flex_none().w(12).justify_center()
        .child(busy ? spinner(still, look.text) : div().size(7).rounded(4).bg(look.border)))
      .child(div().min_w(0).truncate().text_color(item.state === "error" ? look.text : t.foreground).child(item.title))
      .when(meta, (el) => el.child(div().flex_none().max_w(380).truncate().text_color(item.state === "waiting" ? look.text : t.muted).child(meta)))
      .child(div().flex_1())
      .child(chevron(open)))
    .when(shown, (el) => el.child(v_flex().w_full().pl(26).pt(2).pb(6).gap(4).child(frame(diffLines(shown, item.input.file_path)))
      .when(rows.length > shown.length, (box) => box.child(h_flex().child(button(`more-${item.id}`, `Show all ${rows.length} lines`, (cx) => on.toggle(item.id, cx), { variant: "quiet" }))))))
    .when(open && !shown, (el) => el.child(details(item, full, on)))
    .when(!open && ["error", "declined"].includes(item.state) && item.result, (el) => el.child(div().w_full().pl(26).pb(6)
      .child(codeText(item.result.trim().split("\n").slice(0, 4).join("\n"), item.state === "error" ? p.status.red.text : t.muted))));
}

function details(item, full, on) {
  const { t } = colors();
  const input = item.name === "Bash" ? item.input.command : Object.keys(item.input ?? {}).length ? JSON.stringify(item.input, null, 2) : "";
  const output = (full ?? item.result ?? "").replace(/\n+$/, "");
  return div().w_full().pl(26).pt(2).pb(6).child(frame(v_flex().w_full()
    .when(input, (el) => el.child(div().w_full().px(10).py(7).child(codeText(input, t.foreground))))
    .when(output, (el) => el.child(v_flex().w_full().px(10).py(7).gap(6).border_t(1).border_color(t.border)
      .when(item.more && full === undefined, (box) => box.child(h_flex().child(
        button(`whole-${item.id}`, `Show ${item.more.toLocaleString?.() ?? item.more} earlier characters`, (cx) => on.whole(item.id, cx), { variant: "quiet" }))))
      .child(codeText(output))))
    .when(!output && item.state === "ok", (el) => el.child(div().px(10).pb(7).text_size(12).text_color(t.muted).child("No output")))));
}
