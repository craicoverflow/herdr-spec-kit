# The `pr` gate: a machine-local definition of done

A task with `gate pr` is done when a rule you write on your own machine says it is. The kit ships
the contract for that rule, not the rule itself. Your definition of done stays out of the repo.

## Where the rule lives

```text
~/.config/herdr-spec-kit/gates/pr.md
```

The file is plain text, in Markdown if you like. Name it `pr.md`. The kit does not read a YAML
file. Nothing is loaded from a `pr.yaml`, so a file with that name does nothing.

If the file is missing, the run skill does not invent a rule. It marks the task `waiting` and tells you.

## What the run skill does with it

When a task's agent reports `done:` and its handoff names a PR URL, the run skill:

1. Records the URL as `pr <url>` in the tasks file.
2. Reads `gates/pr.md` and replaces every `{pr}` with the URL.
3. Sends the text to the same agent with `hc send`.
4. Waits for the agent to reply with `gate: pass` or `gate: fail <why>`.
5. Treats that reply as a claim, and checks the PR state itself where it can (for example with `gh pr view`).

The wait is bounded by `[gates.pr] timeout_minutes` in `~/.config/herdr-spec-kit/config.toml`
(default 120). If the agent does not reply in time, the attempt fails and the run skill sends it to
triage, with no same-agent retry.

The agent sends one report for the gate: `gate: pass`, or `gate: fail <why>`. If your rule asks the agent to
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
