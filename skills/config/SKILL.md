---
name: config
description: Set up or change the machine-local herdr-spec-kit settings in ~/.config/herdr-spec-kit/config.toml: the model and effort for each tier, the spec reviewer command, and the timeouts. Run with no arguments for an interactive session, or with one `key = value` to set a single key (for example `timeout_minutes = 120`). Use when the person asks to configure, check or change the spec-kit settings. In Claude Code, invoke it as `/herdr-spec-kit:config`, because `/config` is Claude Code's own command.
---

# config

Edits `~/.config/herdr-spec-kit/config.toml`. That file is machine-local: it is never committed, and it
holds no secrets. The `run` and `spec` skills read it. Changing it does not change any spec, plan or task.

## Keys

| Key | Meaning | Default |
|---|---|---|
| `tiers.haiku.model` | Model the `run` skill uses for the trivial tier | `haiku` |
| `tiers.sonnet.model` | Model for the standard tier | `sonnet` |
| `tiers.sonnet.effort` | Effort for the standard tier | `medium` |
| `tiers.opus.model` | Model for the complex tier | `opus` |
| `tiers.opus.effort` | Effort for the complex tier | `medium` |
| `review.argv` | Command that starts the spec reviewer (the prompt is appended last) | `["claude","--model","opus","--effort","high"]` |
| `agent_timeout_minutes` | How long one task attempt may run before it fails and escalates | `60` |
| `gates.pr.timeout_minutes` | How long the `run` skill waits for a `pr` gate rule to report | `120` |

Haiku has no effort setting, so there is no `tiers.haiku.effort`. Setting it is refused.

## With no arguments: interactive session

1. Read the file. If it does not exist, say so and start from the defaults above.
2. Show the current values as one table.
3. Ask, with `AskUserQuestion` (or a numbered list outside Claude Code), one question per group:
   - **Tier models:** for each of haiku, sonnet and opus, the model to use. Offer the default first, marked
     "(Recommended)", and free text for any other model ID, for example one for the Cursor CLI.
   - **Effort:** for sonnet and opus, one of `low`, `medium`, `high`, `xhigh`, `max`. Offer `medium` first, marked
     "(Recommended)".
   - **Reviewer command:** keep the current value, or type a new argv (a TOML array of strings).
   - **Timeouts:** keep the current values, or type new minutes.
4. Show the full set of changes as a before and after list and ask for confirmation.
5. Write the file (step 6 below).

## With an argument: set one key

`/config <key> = <value>` (or `/config <key> <value>`) sets one key and nothing else.

1. Resolve the key. A full dotted path (`tiers.sonnet.effort`) always works. A bare leaf name
   (`timeout_minutes`) works when exactly one key has that leaf name. If it matches several, list them and
   ask which one. If it matches none, list the keys above and stop.
2. Validate the value:
   - minutes: a positive whole number;
   - effort: one of `low`, `medium`, `high`, `xhigh`, `max`;
   - a model: any non-empty string;
   - `review.argv`: a TOML array of strings, and the first item must start an interactive agent.
   - `tiers.haiku.effort`: refused.
3. Show the old and new value, write the file (step 6), and confirm.

## Step 6: write the file

Read the file first, so existing values are kept. Then write the whole file with the **Write tool** (never a
shell redirect or `cat`: in this person's shell `cat` is an alias for `bat`, and a redirect has written empty
files before). Use this layout, with every key set explicitly:

```toml
# Machine-local herdr-spec-kit settings. Written by the config skill. Never commit this file.

agent_timeout_minutes = 60

[tiers.haiku]
model = "haiku"

[tiers.sonnet]
model = "sonnet"
effort = "medium"

[tiers.opus]
model = "opus"
effort = "medium"

[review]
argv = ["claude", "--model", "opus", "--effort", "high"]

[gates.pr]
timeout_minutes = 120
```

Top-level keys such as `agent_timeout_minutes` must come before the first table. After a `[table]`
header, a key belongs to that table, so writing it lower down would change its meaning.

Create the folder first with `mkdir -p ~/.config/herdr-spec-kit` (a Bash call). Comments in the file are
rewritten each time, so keep any notes the person wants in the repo docs, not in this file.

## Red flags

- Writing the file with a shell redirect or `cat`.
- Setting a key the `run` or `spec` skill does not read.
- Setting `tiers.haiku.effort`.
- Printing a value that looks like a token or key. None should be in this file. If one is there, say so and
  leave it alone.
- Committing the file, or copying it into the repo.
