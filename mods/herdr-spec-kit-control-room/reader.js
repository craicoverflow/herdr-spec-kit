// The reader modal: a task's brief, handoff and diff, and the run's spec, in Herdr's read-only code
// view. The files are read, and `hsk diff` run, on the run's own machine.

import { div } from "gpui-kit";
import { v_flex, Editor, EditorState } from "gpui-base";
import { readTextFile, theme, settings, fonts, closeOverlay } from "herdr";
import { ask } from "./kit.js";
import { ICONS, colors, iconButton, tab } from "./controls.js";
import { UI_FONT, codeFont } from "./style.js";

const LONGEST = 400000; // characters of one document

let installed; // fonts(), listed once: it is not free

async function load(doc, machine) {
  if (doc.kind !== "diff") {
    const text = await readTextFile(doc.path, { on: machine });
    if (text == null) throw new Error("This file is no longer there.");
    return text;
  }
  const diff = await ask(machine, "diff", doc.tasksFile, doc.id);
  if (!diff) throw new Error("herdr-spec-kit is not installed on that machine.");
  if (diff.why) throw new Error(`No diff: ${diff.why}.`);
  return diff.truncated ? `${diff.text}\n… (diff truncated)` : diff.text;
}

/** Reads `doc` of `machine` into `view`: `code` once read, else `error` says why not. */
export function openDoc(view, doc, machine, cx) {
  view.code?.release();
  view.code = null;
  view.error = null;
  view.doc = doc;
  cx.spawn(async (cx) => {
    try {
      const value = await load(doc, machine);
      if (view.doc !== doc) return; // another was opened meanwhile
      const { syntax } = colors();
      view.code = EditorState.new({
        language: doc.kind === "diff" ? "diff" : "markdown",
        readonly: true,
        value: value.slice(0, LONGEST),
        // A key left out keeps the editor's dark-theme colour.
        syntax: {
          ...syntax, strong: syntax.keyword, emphasis: syntax.keyword,
          quote: syntax.comment, list: syntax.variable,
        },
      });
      view.opened?.(view.code);
    } catch (e) {
      if (view.doc !== doc) return;
      view.error = String(e?.message ?? e);
    }
    cx.notify();
  });
  cx.notify();
}

/** What openDoc() read into `view`. */
export function docBody(view) {
  return view.code
    ? Editor.new(view.code).font_family(codeFont(settings(), installed ??= fonts())).text_size(settings().font_size)
      .flex_1().min_h(0)
    : div().p(16).font_family(UI_FONT).text_size(12).text_color(theme().muted).child(view.error ?? "Reading…");
}

export function reader(view) {
  const { reader: { title, docs, machine }, overlay } = view.part;
  const t = theme();
  const open = view.doc?.kind;
  return v_flex().size_full().min_h(0).bg(t.background).font_family(UI_FONT)
    .child(div().flex().flex_none().items_center().gap(8).w_full().px(12).py(6).text_size(12)
      .border_b(1).border_color(t.border)
      .child(div().min_w(0).truncate().font_weight(600).text_color(t.foreground).child(title))
      .child(div().flex_1())
      .children(docs.map((doc) => tab(`tab-${doc.kind}`, doc.label, doc.kind === open,
        (_e, cx) => openDoc(view, doc, machine, cx))))
      .child(iconButton("close", ICONS.close, "Close (Esc)", () => closeOverlay(overlay))))
    .child(docBody(view));
}
