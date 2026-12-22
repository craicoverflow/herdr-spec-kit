# Code review

Two callers ask for this. A prompt with a `hsk submit --findings` command is a person's request: follow
only `## Review requested by the person`. Otherwise a builder worker asks: the rest of this file.

A builder worker asks for this. Your prompt carries the request lines `effort: low|medium` (with a
reason), `spec:`, `plan:`, `tasks:` and `brief:`. The builder chose the effort and started you on it.
Read-only: never edit code.

1. **Read the intent first.** Read the spec, the plan, the tasks file and the brief before any code,
   so you know what is meant to be built. A path marked `unknown`: look in `specs/` and `plans/` of
   the repo and of its parent folder. If you still find none, say so and use the brief alone.
2. Review the change against that intent: each acceptance criterion is met, nothing out of scope was
   built, tests cover the behaviour, and the change breaks nothing else.
3. Output under about 30 lines:

   ```text
   review: <task or branch>
   Blockers (must fix before the task is done)
     1. <file:line>: <what is wrong, and what would fix it>
   Suggestions (optional)
     1. <where>: <what would make it better>
   Verdict: approve | fix blockers first
   ```

4. Pipe it to the `hsk submit` command your prompt gives (or write it to the path it names, from Bash
   with a heredoc if you have no Write tool), then end your turn. Message nobody. Leave no background
   command or timer running.

## Reviewer model and effort

Effort for a review is only `low` or `medium`, from the request's `effort:` line. The caller applies
it when it starts you (`hsk argv --role code-review --effort <level>`); nothing in config holds it.

- **`agent` argv (the Cursor CLI):** the effort is the model ID's suffix: `-none`, `-low` or
  `-medium` is swapped for `-<level>` (`gpt-5.6-sol-low`). Never `--effort`.
- **`claude` argv:** `--effort <level>`.
- **No `effort:` line:** the configured argv as it is.
- Any other level is invalid: report it as a blocker and review at the configured default.


## Review requested by the person

- **Read-only:** never edit files, never push, never post to GitHub.
- **What you review:** your prompt names the task ID, the `base` and `head` commit SHAs and these
  commands. Read the change through them, so you review exactly those commits:

  ```sh
  hsk diff <file> T<n> --files                                    # every changed file
  hsk diff <file> T<n> --path <path> --base <sha> --head <sha>    # one file's patch
  ```

  Use the `base` and `head` from your prompt. `--files` shows the task as it is now: if its SHAs
  differ, newer commits exist and are not part of this review. A `text` with `truncated: true` is cut:
  say in `summary` what you could not read.
- **Result:** one JSON object with every key below, and no prose around it.

  ```json
  {
    "verdict": "approve" | "fix",
    "summary": "...",
    "findings": [
      {"severity": "blocker" | "suggestion", "path": "..." | null, "line": <positive int> | null,
       "side": "new" | "old", "text": "..."}
    ]
  }
  ```

  `path` is as `--files` lists it, or `null` for the change as a whole. `line` counts in the file at
  `head` (`side: "new"`) or at `base` (`side: "old"`), or is `null`. `text` says what is wrong and what
  would fix it. No findings: `"findings": []`.
- **Hand in:** pipe the JSON to the `hsk submit --findings --out <path>` command your prompt names,
  through a quoted heredoc. If it is refused, fix what its one line names and submit again. Then end
  your turn. Message nobody. Leave no background command or timer running.
