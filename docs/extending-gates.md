# The `pr` gate: a machine-local definition of done

A task with `gate pr` is done when its PR's CI checks pass. `hsk watch` follows the checks without
an agent, so plain CI gating needs no rule file at all.

You can add an optional rule, `pr.md`, for what CI cannot check: say, "the description says what
changed and why". It runs once, after the checks are green (and any bots and review feedback configured
in `pr.toml` are clean), in a fresh agent started by `hsk pr-rule`. It is never a CI wait or a bot-review
wait: waiting on review bots and routing review comments to fix rounds belong in `pr.toml`, not `pr.md`.
The kit ships the contract for that rule, not the rule itself. Your rule stays out of the repo.

## Where the rule lives

Three places, highest precedence first. The run skill uses the first one that exists:

1. **Session override**: one file for one run. Name it with `gate_override: <path>` in the tasks file header, or
   pass `--gate-file <path>` to `tasks.py gate-rule` (the flag wins over the header). A relative path is read
   from the tasks file's folder; `~` works.
2. **Folder override**: `~/.config/herdr-spec-kit/gates/folders/<repo path>/pr.md`, where `<repo path>` is the
   task's repo (the `repo` value in the tasks file, resolved to an absolute path) relative to your home folder.
   The nearest folder up wins, so a rule can cover one repo or a whole folder of them.
3. **Machine default**: `~/.config/herdr-spec-kit/gates/pr.md`.

```text
~/.config/herdr-spec-kit/gates/pr.md                                    machine default
~/.config/herdr-spec-kit/gates/folders/code/example.com/org/pr.md       every repo under ~/code/example.com/org
~/.config/herdr-spec-kit/gates/folders/code/example.com/org/app/pr.md   only ~/code/example.com/org/app
```

(`XDG_CONFIG_HOME` replaces `~/.config` when set. A repo outside your home folder uses its absolute path
without the leading slash.) The folder key is the repo path because the tasks file already records `repo`, so
the lookup needs nothing new in the tasks file and mirrors the `~/code/<host>/<org>/<repo>` layout.

A session override looks like this in the tasks file header:

```text
---
type: tasks
status: approved
gate_override: ~/rules/release-day.md
---
```

`tasks.py gate-rule <tasks-file> T<n>` prints which file applies, as `{source, path}` with `source` one of
`session`, `folder`, `machine` or `none`.

Each file is plain text, in Markdown if you like. Name it `pr.md` (a session override can have any name). The
kit does not read a YAML file. Nothing is loaded from a `pr.yaml`, so a file with that name does nothing.

If no file exists, there is no extra check: green checks finish the task. A session override that names a
missing file is reported as missing, never replaced by a weaker rule.

## What the run skill does with it

1. The worker pushes and opens the PR, then ends. `hsk settle` records the URL as `pr <url>` and sets
   the task `waiting`.
2. `hsk watch` polls the PR's checks. When they are all green and a `pr.md` applies, it stops with
   `pr_rule_ready`. With no `pr.md`, the task is done.
3. `hsk pr-rule <tasks-file> T<n>` checks out the task's branch, starts one fresh agent and sends it
   the rule, with every `{pr}` replaced by the URL. The message tells it the checks are already
   green, and not to wait, poll, comment or merge. While it runs, the task is `running`, so nothing
   else uses that repo.
4. The agent answers once with `hsk finish <tasks> T<n> --gate pass|fail`, the reason on stdin.
   `hsk pr-rule` then ends the agent and puts the repo back on its branch.

What `hsk pr-rule` prints:

| Event | When | Task after |
|---|---|---|
| `checks_passed` | the rule passed | `done` |
| `pr_rule_failed` | the rule failed, timed out or the agent exited, with nothing pushed | `waiting`, stage `fix_needed` |
| `fix_pushed` | the agent pushed a commit | `waiting`; `hsk watch` follows the new commit's checks |
| `repo_busy` | another task is running in the same repo | unchanged; `hsk watch` offers it again later |
| `merged` | the PR was merged during the turn | `done` |
| `blocked` | the PR is not on the task's branch (an adopted or fork PR) | `blocked`; you handle it |

The turn is capped by `[gates.pr] timeout_minutes` in `~/.config/herdr-spec-kit/config.toml`
(default 120). Keep the rule short: one read of the PR, one answer.

## A sample rule

Copy this to `~/.config/herdr-spec-kit/gates/pr.md` and change it to your own check:

```text
The CI checks on {pr} have already passed. Check this once, by reading the PR:

- The description says what changed and why.
- No unrelated files are changed.

Read it with `gh pr view {pr}` and `gh pr diff {pr} --name-only`.

If both hold, report: gate: pass
If not, report: gate: fail <one line why>
```

A fuller example for GitHub's `gh`, to copy as is, is [examples/gates/pr.md](../examples/gates/pr.md). The kit never loads it.

## Rules for writing one

- Keep `{pr}` in the text. The run skill fills it in. Leave it out and the agent has no PR to check.
- Say how to check each condition, with a command the agent can run. A rule that only says "it is ready"
  gets an agent guessing.
- End with the two exact reply forms, `gate: pass` and `gate: fail <why>`. The run skill looks for them.
- Check something CI cannot. Do not ask the agent to wait for checks, wait for a review bot, poll, comment
  on or merge the PR: checks and bot reviews are already handled by `hsk watch` and `pr.toml` before the rule runs.
- Do not put a secret or a token in the rule. It is read by an agent and sent to its terminal.
- Keep the rule on your machine. It can hold employer-specific commands and endpoints, so it does not belong in
  this repo.

## pr.toml: the PR policy

`pr.md` is a check an agent runs once. `pr.toml` is settings that `hsk watch`, `hsk fix` and `hsk merge`
read themselves, with no agent and no tokens while waiting: which checks must pass, which review bots must
review each head SHA (`[approval] bots`, `[timing] bot_review`, `[approval.rerequest."<bot>"]`), whose review
comments route to a fix round (`[approval] feedback`), CI host log hints (`[ci."<host>"]`), post-clean and
post-merge hooks (`[hooks] on_ready`, `on_merged`), extra machine-local `hsk fix` instructions (`[fix]`),
whether an approval is needed, how the kit merges, and how long each wait may take. With no `pr.toml`,
every key has its default.

It is found the same way as `pr.md`, with the name `pr.toml`:

1. **Session**: `gate_override` or `--gate-file`, used only when the path ends in `.toml`. A `.md`
   override does not hide a folder `pr.toml`, and a `.toml` one does not hide a folder `pr.md`.
2. **Folder**: `~/.config/herdr-spec-kit/gates/folders/<repo path>/pr.toml`, the nearest folder up.
3. **Machine**: `~/.config/herdr-spec-kit/gates/pr.toml`.

`tasks.py gate-rule <tasks-file> T<n> --toml` prints which file applies, as `{source, path}`. A session
file that is missing is reported as missing, never replaced by a weaker file.

How it differs from `pr.md`:

- It is TOML, read by the kit's scripts. `pr.md` is text, read by an agent.
- It is read on every poll, so an edit applies at once. An unknown key or a bad value stops `hsk watch`,
  `tasks next` and `hsk merge` with the key named. Nothing falls back to a looser default.
- It can only tighten merge authority. The task line's `merge` says who may merge (omitted means
  `never`); `[merge] policy` can lower that, never raise it.
- The two work together: `pr.toml` decides which checks, review bots and review feedback count (waiting at zero tokens and routing feedback to `hsk fix`), then `pr.md` runs once on the clean, green PR.

Every key, with its default, is in [examples/gates/pr.toml](../examples/gates/pr.toml). Some keys are read
but not acted on yet; the example marks them.

## Related

- The tier and timeout settings are in `~/.config/herdr-spec-kit/config.toml`. Use the `config` skill to set them.
- `config.example.toml` lists every key.
