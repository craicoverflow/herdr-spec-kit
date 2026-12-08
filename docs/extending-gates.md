# The `pr` gate: a machine-local definition of done

A task with `gate pr` is done when a rule you write on your own machine says it is. The kit ships
the contract for that rule, not the rule itself. Your definition of done stays out of the repo.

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

If no file exists, the run skill does not invent a rule. It marks the task `waiting` and tells you. A session
override that names a missing file does the same: it never falls back to a weaker rule.

## What the run skill does with it

When a task's agent reports done and its handoff names a PR URL, `hsk settle`:

1. Records the URL as `pr <url>` in the tasks file.
2. Reads the rule file chosen by the lookup above and replaces every `{pr}` with the URL.
3. Sends the text to the same agent with `hc send`.

Then `hsk wait` waits for the agent's answer, `hsk finish <tasks> T<n> --gate pass|fail` with the
reason on stdin, which writes `T<n>-gate.md` beside the handoff. The coordinator treats it as a claim,
checks the PR state itself where it can (for example with `gh pr view`), and runs
`hsk settle --gate-result pass|fail`.

The wait is bounded by `[gates.pr] timeout_minutes` in `~/.config/herdr-spec-kit/config.toml`
(default 120). If the agent does not reply in time, the attempt fails and the run skill sends it to
triage, with no same-agent retry.

The agent gives one answer for the gate: pass, or fail and why. If your rule asks the agent to
keep checking for a long time, that is a long-running rule. A rule that ran 90 seconds against a stub `gh` showed as
`working` in `hc wait` the whole time (see [e2e-review-report.md](e2e-review-report.md)); a rule that runs for an hour
is untested, so keep the rule short, or split it up.

## A sample rule

Copy this to `~/.config/herdr-spec-kit/gates/pr.md` and change it to your own definition of done:

```text
The PR at {pr} is ready when all of these hold:

- Every review comment is resolved, or answered with a reason. Check this on GitHub.
- The CI checks on the PR are green.
- The PR has an approving review from a reviewer on the team.

Check the last two with `gh pr view {pr} --json reviewDecision,statusCheckRollup` (the decision must be
`APPROVED`, and every check must be `SUCCESS`), and fix anything that fails. Loop until they hold, or
until you cannot make progress.

When the PR is ready, reply with exactly:  gate: pass
If you cannot get there, reply with:       gate: fail <one line why>
```

A fuller example for GitHub's `gh`, to copy as is, is [examples/gates/pr.md](../examples/gates/pr.md). The kit never loads it.

## Rules for writing one

- Keep `{pr}` in the text. The run skill fills it in. Leave it out and the agent has no PR to check.
- Say how to check each condition, with a command the agent can run. A rule that only says "it is ready"
  gets an agent guessing.
- End with the two exact reply forms, `gate: pass` and `gate: fail <why>`. The run skill looks for them.
- Do not put a secret or a token in the rule. It is read by an agent and sent to its terminal.
- Keep the rule on your machine. It can hold employer-specific commands and endpoints, so it does not belong in
  this repo.

## Related

- The tier and timeout settings are in `~/.config/herdr-spec-kit/config.toml`. Use the `config` skill to set them.
- `config.example.toml` lists every key.
