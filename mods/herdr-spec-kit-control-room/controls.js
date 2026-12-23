// The control room's buttons, tabs and icon buttons. Colours come from style.js, read while drawing.
// Hover, press and focus change at once: nothing here is eased.
//
// Each is a Button (keyboard focus, Enter and Space) around a face that takes the mouse. The face
// stops the mouse-down, so a click never moves the keyboard off the room or a terminal, and a button
// that then disappears cannot take the keyboard with it.

import { div, svg } from "gpui-kit";
import { Button } from "gpui-base";
import { settings, theme } from "herdr";
import { ICON_SIZE, RADIUS_MD, palette } from "./style.js";

const DIR = "mods/herdr-spec-kit-control-room/icons";
export const ICONS = {
  menu: `${DIR}/menu.svg`,
  close: `${DIR}/close.svg`,
  chevronDown: `${DIR}/chevron-down.svg`,
};

let last = null; // {key, p}

/** The palette for the current theme, built once: a build costs ~1.5 ms, and the engine interrupts long scripts. */
export function colors() {
  const t = theme(), set = settings();
  const key = `${set?.dark} ${Object.entries(t).join()}`;
  if (last?.key !== key) last = { key, p: palette(t, set) };
  return last.p;
}

/** `color` fully transparent: keeps a border's space without drawing it. */
const clear = (color) => `${color.slice(0, 7)}00`;

/** The focus ring: the element's own border, recoloured. Give it `border(1)`. */
export function focusStyle(el, p) {
  return el.focus((s) => s.border_color(p.focusRing));
}

/** A variant's resting fill, border and text, and its hover and pressed fills. */
function lookOf(p, variant, off) {
  const look = p.button[variant] ?? p.button.secondary;
  const none = clear(p.button.disabled.border);
  if (off) {
    return { text: p.button.disabled.text, border: variant === "quiet" ? none : p.button.disabled.border };
  }
  return { ...look, border: variant === "primary" ? look.fill : look.border ?? none };
}

// `face` is the drawn, clickable part; `look` as lookOf's. The wrapper holds the tooltip, so a
// disabled control still has one, and keeps a focused button's Enter from the room's own Enter.
function control(p, id, face, look, onClick, { off = false, tooltip, label, selected } = {}) {
  const button = Button.new(id).flex().rounded(RADIUS_MD).border(1).border_color(look.border)
    .disabled(off)
    .when(label, (el) => el.accessibility_label(label))
    .when(selected !== undefined, (el) => el.selected(selected))
    .when(!off, (el) => focusStyle(el, p).on_click(onClick))
    .child(face.id(`${id}-face`).rounded(RADIUS_MD - 1).text_color(look.text)
      .when(look.fill, (el) => el.bg(look.fill))
      .when(!off, (el) => el.cursor_pointer()
        .hover((s) => s.bg(look.hover))
        .active((s) => s.bg(look.pressed))
        .on_mouse_down("left", (_e, cx) => cx.stop_propagation())
        // Both have the handler: the face for the mouse, the Button for the keys. Only one may run.
        .on_click((e, cx) => {
          cx.stop_propagation();
          onClick(e, cx);
        })));
  return div().flex_none()
    .when(tooltip, (el) => el.tooltip(tooltip))
    .on_key_down((e, cx) => {
      if (e.key === "enter") cx.stop_propagation();
    })
    .child(button);
}

const padded = () => div().flex().items_center().justify_center().gap(4).px(10).py(3);

/** A text button. `variant`: "primary", "secondary" or "quiet". */
export function button(id, label, tooltip, onClick, off = false, variant = "secondary") {
  const p = colors();
  return control(p, id, padded().child(label), lookOf(p, variant, off), onClick, { off, tooltip });
}

/** One of a row of tabs. The active one is filled, bolder and underlined. opts: {tooltip, off}. */
export function tab(id, label, active, onClick, { tooltip, off = false } = {}) {
  const p = colors();
  const rest = active ? p.tab.active : p.tab.inactive;
  const look = {
    text: off ? p.button.disabled.text : rest.text,
    border: clear(rest.fill),
    fill: rest.fill,
    hover: active ? rest.fill : p.button.quiet.hover,
    pressed: p.button.quiet.pressed,
  };
  const face = div().flex().flex_col().items_center().px(10).pt(3).gap(1)
    .when(active, (el) => el.font_weight(600))
    .child(label)
    .child(div().w_full().h(2).bg(active ? p.focusRing : clear(p.focusRing)));
  return control(p, id, face, look, onClick, { off, tooltip, selected: active });
}

/** A square button holding one of ICONS. `tooltip` also names it to screen readers.
 *  opts: {off, variant: "quiet" (default) or "secondary", size}. */
export function iconButton(id, iconPath, tooltip, onClick, { off = false, variant = "quiet", size = 24 } = {}) {
  const p = colors();
  const look = lookOf(p, variant, off);
  const face = div().flex().items_center().justify_center().size(size)
    .child(svg(iconPath).size(ICON_SIZE).flex_none().text_color(look.text));
  return control(p, id, face, look, onClick, { off, tooltip, label: tooltip });
}

/** A button that opens a list: its label and a chevron. opts: {tooltip, off}. */
export function dropdownTrigger(id, label, onClick, { tooltip, off = false } = {}) {
  const p = colors();
  const look = lookOf(p, "secondary", off);
  const face = padded().child(label)
    .child(svg(ICONS.chevronDown).size(ICON_SIZE).flex_none().text_color(look.text));
  return control(p, id, face, look, onClick, { off, tooltip });
}
