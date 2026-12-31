// The small pieces every part of the chat draws with. Colours come from style.js, for the theme shown now.

import { div, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { fonts, settings, theme } from "herdr";
import { RADIUS_MD, RADIUS_SM, codeFont, palette } from "./style.js";
import { languageForPath, tokenizeLine } from "./highlight.js";

export const icon = (name, color, size = 14) => svg(`mods/herdr-chat/icons/${name}.svg`).size(size).flex_none().text_color(color);

let last = null;
/** The palette for the current theme, built once: a build costs ~1.5 ms. */
export function colors() {
  const t = theme();
  const key = Object.entries(t).join();
  if (last?.key !== key) last = { key, p: { ...palette(t), t } };
  return last.p;
}

let code = null;
export const codeFamily = () => (code ??= codeFont(settings(), fonts()));

/** A text button. variant: "primary", "secondary" or "quiet". off: shown but not pressable. */
export function button(id, label, onClick, { variant = "secondary", off = false, tooltip, before } = {}) {
  const p = colors();
  const look = p.button[variant];
  const text = off ? p.button.disabled.text : look.text;
  return h_flex().id(id).flex_none().items_center().justify_center().gap(5).h(26).px(10).rounded(RADIUS_MD).text_size(12.5).text_color(text)
    .border(1).border_color(off ? p.button.disabled.border : look.border ?? (look.fill ?? "#00000000"))
    .when(look.fill && !off, (el) => el.bg(look.fill))
    .when(tooltip, (el) => el.tooltip(tooltip))
    .when(!off, (el) => el.cursor_pointer().hover((s) => s.bg(look.hover)).active((s) => s.bg(look.pressed))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((_e, cx) => { cx.stop_propagation(); onClick(cx); }))
    .when(before, (el) => el.child(icon(before, text, 13)))
    .child(div().whitespace_nowrap().child(label));
}

export function iconButton(id, name, tooltip, onClick, { off = false, variant = "quiet", size = 26 } = {}) {
  const p = colors();
  const look = p.button[variant];
  return h_flex().id(id).flex_none().size(size).items_center().justify_center().rounded(RADIUS_MD).tooltip(tooltip)
    .when(look.fill && !off, (el) => el.bg(look.fill))
    .when(!off, (el) => el.cursor_pointer().hover((s) => s.bg(look.hover)).active((s) => s.bg(look.pressed))
      .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
      .on_click((_e, cx) => { cx.stop_propagation(); onClick(cx); }))
    .child(icon(name, off ? p.button.disabled.text : look.text));
}

/** Diff rows (diff.js) with line numbers and syntax colours. */
export function diffLines(rows, path) {
  const p = colors();
  const lang = languageForPath(path);
  const looks = { add: ["+", p.addMark, p.addBg], del: ["−", p.delMark, p.delBg], ctx: [" ", p.contextText, null] };
  const number = (n) => div().flex_none().w(34).text_color(p.gutterNum).child(n == null ? "" : String(n));
  return v_flex().w_full().font_family(codeFamily()).text_size(12).children(rows.map((row) => {
    if (row.kind === "gap") return div().w_full().h(18).px(8).bg(p.hunkBg).text_color(p.hunkText).child("⋯");
    const [mark, color, tint] = looks[row.kind];
    const plain = row.kind === "ctx" ? p.contextText : p.syntax.plain;
    return h_flex().w_full().h(18).px(8).items_center().overflow_hidden()
      .when(tint, (el) => el.bg(tint))
      .child(number(row.old)).child(number(row.new))
      .child(div().flex_none().w(14).text_color(color).child(mark))
      .child(h_flex().flex_none().children(tokenizeLine(row.text, lang).map((s) =>
        div().flex_none().whitespace_nowrap().text_color(s.kind === "plain" ? plain : p.syntax[s.kind]).child(s.text))));
  }));
}

/** Text as it is, in the code font, wrapping. */
export function codeText(text, color) {
  const p = colors();
  return v_flex().w_full().font_family(codeFamily()).text_size(12).line_height("18px").text_color(color ?? p.contextText)
    .children(text.split("\n").map((l) => div().w_full().min_h(18).whitespace_normal().child(l || " ")));
}

/** A bordered box for code and diffs. */
export const frame = (child) => {
  const { t } = colors();
  return div().w_full().rounded(RADIUS_MD).border(1).border_color(t.border).bg(t.surface).overflow_hidden().child(child);
};

/** A trigger whose list opens above or below it. open: whether it shows. items: [{value, name, about}]. onShut: a
 *  press beside it. */
export function menu(id, trigger, { open, items, current, onPick, onShut, anchor = "bottom_left" }, Popup) {
  const p = colors(), { t } = p;
  return Popup.new(id, trigger).anchor(anchor).when(open, (el) => el.content(
    div().py(6).child(v_flex().id(`${id}-list`).w(290).max_h(360).overflow_y_scroll().p(4).rounded(RADIUS_MD).border(1).border_color(t.border).bg(t.popover).shadow_lg()
      .on_mouse_down_out((_e, cx) => onShut(cx))
      .children(items.map((item, i) => v_flex().id(`${id}-${i}`).px(8).py(5).rounded(RADIUS_SM).cursor_pointer()
        .when(item.value === current, (row) => row.bg(p.pressed))
        .hover((s) => s.bg(p.hover))
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        .on_click((_e, cx) => { cx.stop_propagation(); onPick(item.value, cx); })
        .child(div().text_size(12.5).text_color(t.foreground).truncate().child(item.name))
        .when(item.about, (row) => row.child(div().text_size(11.5).text_color(t.muted).whitespace_normal().child(item.about))))))));
}
