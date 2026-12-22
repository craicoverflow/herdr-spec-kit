# Requesting a code review

For a worker whose brief's `## Agents` section or coordinator asks for a review.

You pick the review's effort yourself: `low` or `medium`, nothing else (never in config). Choose from
what you know of your task: `low` for a small, mechanical or well-covered change, `medium` for
logic-heavy, cross-module or risky work. Say why in one line. Write the request below to a file,
then start the reviewer as your own sub-agent (SKILL.md, Ground rules), with `--no-notify` because you wait on
it anyway:

Run `python3 "$HSK" busy on` first, and `python3 "$HSK" busy off` once the reviewer is ended (also when
it fails): while you wait, possibly across ended turns, the coordinator then neither nudges you nor
counts a turn end as a silent finish.

```sh
sh=$(python3 "$HSK" argv --role code-review --run "$HSK_RUN" --task T<n> --effort <low|medium> \
    --prompt-file <request file> --print sh) &&
  name=$(printf 'review-t<n>-%s' "$HSK_RUN" | tr 'A-Z' 'a-z' | tr -c 'a-z0-9_.-' '-' | cut -c1-32 | sed 's/[-.]*$//') &&
  eval "hc run --bg --json --keep --no-notify --cwd <repo> --name $name --parent $HC_TERMINAL_ID -- $sh"
```

`hsk argv` reads `[review] argv` from the config and applies the effort the reviewer CLI's way (the
model-ID suffix for the Cursor `agent` CLI, `--effort` for `claude`; `../review/code.md`). `$HSK` and `$HSK_RUN` are set in your environment. The request is in this shape:

```text
Follow <absolute path>/skills/review/code.md on <repo or branch/PR>. Read-only.
effort: <low|medium>
effort reason: <one line, from this task's complexity>
spec: <path to specs/<name>-spec.md, or unknown>
plan: <path to plans/<name>-plan.md, or unknown>
tasks: <path to plans/<name>-tasks.md, or unknown>
brief: <absolute path of your brief>
Read the spec, plan and tasks files first so you know what is meant to be implemented, then review
against them. Write the review with python3 "$HSK" submit --out <path> (the review on stdin), then
end your turn. Message nobody.
```

Fill `spec:`, `plan:` and `tasks:` from the `Spec:`, `Plan:` and `Tasks:` lines of the message that
started you: the coordinator always sends them (a brief itself never names them). Copy `none` as
`none` (a task with no spec). Write `unknown` only if that message lacks the lines; the reviewer
then looks in the repo and its parent folder.

Wait as in `../run/hc-wait.md` (the review file is the report), for at most 20 minutes, then end the
reviewer and run `python3 "$HSK" busy off`. Fix what you agree with as new commits; say in the handoff what you did not take and why.
