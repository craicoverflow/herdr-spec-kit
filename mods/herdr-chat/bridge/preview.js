// What an edit would do to its file: worked out here because only the bridge can read it.

import { readFileSync } from "node:fs";
import { diffLines, hunks } from "../diff.js";

/** Diff rows for an edit in Claude Code's words: tool is "Write", "MultiEdit" or any other for one edit. */
export function editPreview(tool, input, read = (path) => readFileSync(path, "utf8")) {
  let before = null;
  try {
    before = read(input.file_path);
  } catch { /* a new file */ }
  if (tool === "Write") return hunks(diffLines(before ?? "", input.content ?? ""));
  let after = before ?? "";
  for (const e of tool === "MultiEdit" ? input.edits ?? [] : [input]) {
    if (e.old_string && !after.includes(e.old_string)) return hunks(diffLines(e.old_string, e.new_string ?? ""));
    // A function, so "$&" in the new text is not read as a pattern.
    after = e.replace_all ? after.split(e.old_string).join(e.new_string) : after.replace(e.old_string, () => e.new_string);
  }
  return hunks(diffLines(before ?? "", after));
}
