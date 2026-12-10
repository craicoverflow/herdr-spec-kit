# Spike results: driving Claude Code agents with `hc`

Status: COMPLETE for experiments 1 to 7, after the user trusted the repo. Cleanup (8) is done and verified.

## Run history and cwd

- Run 1: cwd = repo (`<repo>`), untrusted. Blocked on "trust this folder".
- Run 2: cwd = `~`. The coordinator said this was trusted. It was not: same dialog ("This is your home folder, so Yes lasts for this session only."). Esc exited Claude. Nothing answered.
- Run 3 (final): cwd = repo, after the user trusted it. No dialog. Experiments 2 to 7 ran here.

Finding for the coordinator: a fresh, untrusted cwd (repo or home) goes to `status: {state: "blocked", kind: "permission", msg: "trust this folder"}`. `hc wait` returns at once with `reason: "status"`. Pressing esc on that dialog exits Claude (`reason: "exited"`, exit 0), so it is not a safe back-out. A coordinator must pre-trust its work dirs.

## Results table

| Question | Answer | Evidence |
|---|---|---|
| `--model` flag | Yes. Alias (`fable`, `opus`, `sonnet`, `haiku`) or full name. | `claude --help \| grep -A4 -- '--model'` |
| Effort flag | Yes: `--effort <level>`, `low, medium, high, xhigh, max`. No separate thinking flag in help. | `claude --help \| grep -A4 -- '--effort'` |
| Start on a model | Works. spike-a (haiku) and spike-b (`--model sonnet --effort medium`). Status bar confirmed "Haiku 5.5" and "Sonnet 5.5 with medium effort". Handoff files confirmed `claude-haiku-5-5` and `claude-sonnet-5-5`. | `hc read <t>`, handoff-1.md, handoff-6.md |
| Agent kind | `hc ls --json`: `agent: "claude-code"`. `hc get --json`: `agent: "claude"` right after start. | `hc ls --json` |
| Idle/working/blocked/done | `status` object in `hc get --json` (`{app, state}`, plus `kind` and `msg` when blocked). Top-level `status` in `hc ls --json` is a string: `idle`, `working`, `blocked`, `done`. | `hc get`, `hc ls` |
| Ready for a prompt | Yes, after about 10 s: `status: idle` (turn 0). Before that `status` is null. | `hc get` at t+0 and t+10 s |
| Passing the first prompt | Works: `hc run ... claude --model haiku "Reply with the word ready."` (spike-c) ran and replied `ready`, turn 1, `done`. | Experiment 7 |
| Send and wait | Works: `hc send` returned `{"started":true,"status":"idle","turn":0}`. Then `hc wait` returned `reason: "status"`, `status: "done"`, turn 1. | Experiment 3 |
| Wait on an idle/done agent | Returns at once with the current state. Does not hang. | Experiment 4 |
| Send then wait, race | Mostly reliable, but see the race note below. | Experiment 4 |
| Read brief outside cwd | Yes, no dialog. Brief in scratch dir was read, and handoff written there with no prompt. Auto mode showed "Allowed by auto mode". | Experiment 3, screen |
| Write outside cwd | Yes, same as above (`<scratch dir>` scratch dir). | handoff-1.md |
| Permission prompt (touch in ~/Library) | No prompt. Auto mode approved it; the file was created. Blocked detection was not exercised. | Experiment 5 |
| Kill and remove | `hc kill` gives `reason: "killed"`, `state: "finished"`, `exit_code: 129`. `hc rm` gives `{"removed":...}`. | Cleanup |

## Raw JSON

Start (run 3, spike-a):

```
{"address":"t6r","agent":"claude","cwd":"<repo>","name":"spike-a","state":"live","turn":0}
```

`hc get` at t+10 s, idle:

```
{"status":{"app":"claude-code","state":"idle"},"turn":0,"reason":null,"reported":true,"state":"live"}
```

`hc ls --json` entry, idle:

```
{"address":"t6r","agent":"claude-code","name":"spike-a","state":"live","status":"idle","turn":0}
```

`hc send` (brief-1), returned at once:

```
{"started":true,"status":"done","turn":1}
```

`hc wait` after brief-1 finished (run 3, spike-a):

```
{"children":[],"ended":true,"exit_code":null,"reason":"status","signal":null,"status":"done","terminal":"t6r","turn":2}
```

`hc wait` on idle agent with timeout 20 (returned at once):

```
{"children":[],"ended":true,"exit_code":null,"reason":"status","signal":null,"status":"done","terminal":"t6r","turn":2}
```

`hc wait` during the first send, odd early return:

```
{"children":[],"ended":false,"exit_code":null,"reason":"message","signal":null,"status":"working","terminal":"t6r","turn":0}
```

Blocked (run 1 and run 2, untrusted cwd):

```
{"children":[],"ended":true,"exit_code":null,"reason":"status","signal":null,"status":"blocked","terminal":"t6n","turn":0}
```

Esc on trust dialog (run 2):

```
{"status":null,"reason":"exited","state":"finished","exit_code":0}
```

Kill (run 3, spike-c):

```
{"address":"t6t",...,"exit_code":129,"reason":"killed","state":"finished",...}
{"removed":"t6t"}
```

Dialog text (run 1 and 2):

```
 Accessing workspace:
 ...
 Quick safety check: Is this a project you created or one you trust? ...
 ❯ No, exit
   Yes, I trust this folder
 Enter to confirm · Esc to cancel
```

## Race note

The first `hc wait` right after `hc send` (spike-a, turn 0) returned at once with `reason: "message"` and `status: "working"`, `ended: false`. That came from the send itself, not the finished turn. The second `hc wait` then returned `reason: "status"`, `status: "done"`. Brief-2 used `hc send` then `hc wait` with no problem (`started: true`, turn 2 to 3). Rule: after a send, wait until `reason == "status"` and `status == "done"` and `turn` has advanced past the send's `turn`. Do not stop at the first return with `reason: "message"`.

## Answers for the coordinator design

(a) Start on a model: `hc run --bg --no-notify --no-parent --name spike-<x> --cwd <trusted-repo> --json claude --model <alias-or-full-name>`. Returns address JSON. Verified with haiku and sonnet.

(b) Effort: `claude --effort <low|medium|high|xhigh|max>` as a launch flag. Verified: sonnet with medium shows "medium effort" in the status bar. No settings key was needed.

(c) Send the task: `hc send <t> "<text>"`, returning `started: true`. Or pass the first prompt to `hc run` (spike-c), which works too.

(d) Ready for input: wait for `status: "idle"` (about 10 s after start). Use `hc send --if idle` as a guard. Do not send while `status` is null or `blocked`.

(e) `hc wait` signals: `reason: "status"` with `status` `done` (turn finished), `idle` (ready), or `blocked` (dialog). `reason: "message"` is an early return after a send, so do not treat it as finished. `reason: "exited"` with `exit_code` means the program ended. Timeout: documented as "checks in, leaving it running". Not observed.

(f) Reading a brief outside the cwd: no dialog. Auto mode approved the read and the write to the scratch dir. Session was in auto mode, so behaviour may differ in other modes.

(g) Wait-after-send: reliable if the wait is for `status == done` with the turn advanced (see race note). Not reliable if it returns on `reason: "message"`.

(h) Surprising:
- A fresh untrusted cwd, even home, blocks at "trust this folder". The coordinator must pre-trust its dirs.
- Esc on the trust dialog exits Claude, so `hc keys esc` is not a back-out.
- Auto mode (on in this session) auto-approved a write to `~/Library` with no dialog, so experiment 5 could not produce a blocked state. The file was created and then removed.
- The first `hc wait` after `hc send` can return early with `reason: "message"`.
- The brief files first came out empty: in this shell `cat` is aliased to `bat`, which failed. Write briefs with the Write tool or `/bin/cat`.
- Another terminal (t6q) appeared during the run. It was not mine and was not touched.

## Addendum: ephemeral space per task

`herdr-app do space.new --name <n> --folder <repo> --argv '["claude","--model","haiku"]' --task "<first message>" --focus false`
returned `{"space": "...", "tab": "...", "terminal": "t6w"}`. The terminal started the agent with the
task as its first message, `hc wait <terminal>` returned `reason: "status"`, `status: "done"` at
turn 1, and `herdr-app do space.close --id <space> --confirmed true` returned `{"ok": true}`. The
space was gone from `herdr-app ls` `spaces`; the app keeps a line in its `recent` list for it.

## Review-report probes (2026-12)

Date: 2026-12-07. Claude Code: 2.1.337. Workers: Haiku 5.5 (`claude-haiku-5-5`) in a scratch git repo, started with
`hc run --bg --json --keep --cwd <scratch> --parent "$HC_TERMINAL_ID" -- /home/enda/.local/bin/claude --model haiku --session-id <uuid>`.
Transcripts: `~/.claude/projects/<cwd-slug>/<uuid>.jsonl`. Every agent was killed, waited and `hc rm`-ed.

Findings that affect later tasks, before the per-probe results:

- `hc send` run from inside an hc terminal (where `$HC_TERMINAL_ID` is set) wraps the text as `<hc from="t3">...</hc>`.
  Claude then sees a normal prompt, not a slash command: `/effort high` sent that way was answered by the model
  ("I can't change the reasoning effort setting from inside a conversation") and did nothing. It works only when sent
  without the wrapper: `env -u HC_TERMINAL_ID hc send <t> "/effort high"`.
- `hc send --if idle` is refused once a turn has finished: the status is `done`, not `idle`
  (`{"error":{"kind":"status_mismatch","message":"t10 is done, not idle"}}`). A worker that has just finished a turn
  stays `done` until its next turn. Use plain `hc send` (it still refuses a `blocked` terminal) or check `status` yourself.
- `/effort <level>` run in the TUI is saved as the default for new sessions (`~/.claude/settings.json`,
  `modelSettings.<model>.effortLevel`). After V1 the Haiku entry read `high`; it was restored to `medium` by hand.

### V1: `/effort` through `hc send` changes the next request's effort and keeps the cache

Command: `hc send --wait t10 "Reply with just the word one."`, then `env -u HC_TERMINAL_ID hc send t10 "/effort high"`,
then `hc send --wait t10 "Reply with just the word three."`, then `env -u HC_TERMINAL_ID hc send t10 "/clear"`,
then `hc send --wait t10 "Reply with just the word four."`.

Evidence (transcript `a2ce5def-...jsonl`, assistant entries; `effort` field, cache tokens):

```text
08:06:31 req QjK1wF effort medium  cache_read 18843  cache_creation 21367  'one'
08:07:08 req 7XBijo effort medium  cache_read 40255  cache_creation 224    'two'
         user entry: "<command-name>/effort</command-name> ... Set effort level to high (saved as your default for new sessions)"
08:07:27 req kcAxbj effort high    cache_read 40482  cache_creation 227    'three'
```

After `/clear` the next request ("four", new transcript, see V3) read `effort: high`, `cache_read_input_tokens` 21745.
Through the wrapped `hc send` (with `$HC_TERMINAL_ID` set) the effort did not change (the model replied instead).
The effort switch itself kept the cache (read 40482 > 0 on the first request after it).

Result: pass, with the caveat above: the command must be sent without `$HC_TERMINAL_ID` (`env -u HC_TERMINAL_ID`). The effort persists across `/clear`.

### V2: `/clear` and `/effort` with `--disable-slash-commands`

Command: worker started with `claude --model haiku --disable-slash-commands --session-id <uuid>`, then
`env -u HC_TERMINAL_ID hc send t11 "/effort low"` and `... "/clear"`.

Evidence (`hc read t11`):

```text
∷ Unknown command: /effort
∷ Args from unknown skill: low
...
∷ Unknown command: /clear
```

All later requests stayed at `effort high` in the one transcript (`03260218-...jsonl`): nothing changed and nothing was cleared.

Result: fail. With `--disable-slash-commands` neither `/clear` nor `/effort` works, so a worker that needs to be reused must not use that flag.

### V3: where requests go after `/clear`

Command: `claude --session-id a2ce5def-e914-42e4-8e3f-ef3b5be34b25`, then `/clear`, then a prompt.

Evidence: the next request was written to a new file, `122a9232-d86b-4c28-8f42-f7ed6b749ad9.jsonl`, in the same project folder;
the original `a2ce5def-...jsonl` received nothing after the `/clear`. The new file's first records carry the new `sessionId` and a link back:

```text
{"type":"derived-from","v":1,"sessionId":"122a9232-...","sessions":[{"type":"claude_code_session","id":"a2ce5def-e914-42e4-8e3f-ef3b5be34b25","via":"clear"}]}
```

To find the current transcript: list `<project folder>/*.jsonl` for a file whose `derived-from` record names the previous session id with `"via":"clear"`
(follow the chain after each `/clear`), or take the newest file in the folder when only one worker runs there.

Result: pass (answer: a new file, found through its `derived-from` record).

### V4: advisor usage in the transcript

Command: worker started with `claude --model haiku --settings '{"advisorModel":"opus"}' --session-id <uuid>`, prompted:
"Before answering, call your advisor tool for advice ... relay the advice verbatim and say whether you actually called an advisor".

Evidence: the screen showed `Advising using Opus 5.5` and `Advisor has reviewed the conversation`. The transcript has an
`attachment` of type `advisor_tool` (`"available":true,"model":"claude-opus-5-5"`), an assistant content block
`server_tool_use` named `advisor`, then an `advisor_tool_result` block. Usage is not a separate transcript entry: it sits in the
assistant entry's `message.usage.iterations` array, one element per call, the advisor's with `"type":"advisor_message","model":"claude-opus-5-5"`:

```text
iterations: [ {type: message, input_tokens: 2, output_tokens: 116, ...},
              {type: advisor_message, model: claude-opus-5-5, input_tokens: 43258, output_tokens: 867, cache_read 0, ...},
              {type: message, input_tokens: 2, output_tokens: 672, ...} ]
```

The top-level `usage.input_tokens`/`output_tokens` (4 / 788) cover only the worker's own `message` iterations, so a cost
counter that reads only the top level misses the advisor's 43258 input and 867 output tokens. Every assistant entry also has an
`advisorModel` field. It read `claude-opus-5-5` in the workers started without `--settings` too, so on this install the advisor is on by default.
`claude --help` does not list `--advisor`, so that flag was not probed.

Result: pass (the advisor runs; its usage is in `usage.iterations`, entries with `type: advisor_message`).

### V5: `CLAUDE_CODE_PROMPT_CACHE_TTL`

Command: `hc run ... -- env CLAUDE_CODE_PROMPT_CACHE_TTL=1h claude --model haiku ...` and, as the control, `=5m`. Claude Code 2.1.337.

Evidence (first request, `usage.cache_creation`):

```text
TTL=1h: cache_creation_input_tokens 18474  {'ephemeral_1h_input_tokens': 18474, 'ephemeral_5m_input_tokens': 0}
TTL=5m: cache_creation_input_tokens 40344  {'ephemeral_1h_input_tokens': 0, 'ephemeral_5m_input_tokens': 40344}
```

Workers started with no variable (V1) also wrote `ephemeral_1h_input_tokens` (21367), so on this login the 1-hour TTL is already the default
and the variable's visible effect here is only that `5m` switches writes to the 5-minute bucket.

Result: pass (`=1h` shows `ephemeral_1h`), with the caveat that the default on this install is already 1h, so the setting is not shown to be needed.

## Token-efficiency probes (2026-12-08)

Date: 2026-12-08. Claude Code 2.1.339, hc 0.1.18, Haiku 5.5, on a Claude Pro login. Every child was started with
`hc run --bg --json --no-notify --parent "$HC_TERMINAL_ID" --cwd <trusted folder> -- env ... <absolute claude path>
--model haiku --session-id <uuid> ...`, with prompts that change nothing, then killed, waited and `hc rm`-ed. Probe
spend: about $0.08 at API list price. Numbers are prompt tokens per request (input + cache read + cache write),
from the transcripts.

Findings that affect the kit, before the per-probe results:

- `env claude ...` under `hc run` exits 127 when `claude` is not on the hc core's PATH. Use the absolute path.
  `hsk argv` does.
- An agent started by `hc run` may not have `hc` on its PATH either: in probe 2 the parent's own `hc read` failed
  with `hc: command not found`. `hsk argv` passes the coordinator's `PATH` in the agent's env.
- `/effort <level>` sent to a probe child is saved as the default for new sessions
  (`modelSettings.<model>.effortLevel` in `~/.claude/settings.json`), as V1 found. Probe 1 moved the Haiku entry
  from `high` to `low`, and later probes then started at `low`. The person has to restore it by hand.

### Probe 1: interactive starting context per lean setting

Two requests per child (`one`, then `two`):

| Setting | Request 1 | Request 2 |
|---|---|---|
| default | 40.8k | 54.6k |
| connectors off (`ENABLE_CLAUDEAI_MCP_SERVERS=false`, `"disableClaudeAiConnectors": true`) | 40.8k | 52.2k |
| … plus `SLASH_COMMAND_TOOL_CHAR_BUDGET=1500` | 35.0k | 44.6k |
| … plus `--exclude-dynamic-system-prompt-sections` | 35.0k | 44.6k |
| connectors off, exclude, `--disable-slash-commands` | 34.4k | 43.3k |

Then, on the fourth child (budget and exclude), `env -u HC_TERMINAL_ID hc send <t> "/effort low"` and `"/clear"`,
then a prompt: the next request had `effort: low` and went to a new transcript with a `derived-from` record
(`via: clear`), 30.5k tokens.

Result: pass. Connectors off saves 2.4k from request 2 on, here (the report's "up to 15k" was not seen on this
login); the skill-list budget saves 5.8k on request 1 and 7.6k more on request 2: together −10k per request. The
exclude flag does not change the size (it moves per-user sections, as documented). `/clear` and `/effort` still
work under the budget. Request 2 still grows by about 9.6k: plugin and user MCP servers registering late, which
only `--strict-mcp-config` (opt-in) drops.

### Probe 2: exit notes on `hc kill`

A Haiku parent (`p2-parent`) with two children, `sleep 300` with notes and `sleep 300` with `--no-notify`. After
`hc kill` of the first, the parent's next input was `<hc>t20 p2-notify exited (signal 1). Read: hc read t20</hc>`,
and the parent took a turn on it (it went looking for `hc`: tokens spent for nothing). After `hc kill` of the
`--no-notify` child, nothing arrived.

Result: `hc kill` types an exit note into a Claude parent; `--no-notify` stops it. Reviewers and triage, which are
always waited on, start with `--no-notify`.

### Probe 3: `hc wait` on a Claude child and a file report

A child told to write a file with its Write tool and end its turn, with no `hc send`. `hc wait <t> --json` returned
at once with `status: idle`, turn 0, while the child was starting (the prompt given in argv is not a "launch task"
to hc), and kept doing so; once the turn ran, it returned `status: done`, turn 1, and the file was already there.

Result: pass. File reports work: a wait returns at the turn end with the file written. A wait loop must treat
startup `idle` at turn 0 as "not yet", and pause before waiting again (it does not block).

### Probe 5: `enabledPlugins` in `--settings`

`--settings '{"enabledPlugins":{"agent-skills@addy-agent-skills":false}}'`: asked whether any `agent-skills:` skill
was listed, the child said no (default: yes), and request 1 fell from 40.9k to 38.3k.

Result: pass. A plugin can be turned off for one session from `--settings`. Not used by default: the kit cannot
know which of the person's plugins an agent needs.

### Probe 6: `bashOutputMaxChars`

`--settings '{"bashOutputMaxChars":8000}'`. A failing command printing 30k characters, then its marker line: the
tool result was 8,012 characters, `Exit code 1` and the head only. The marker at the end was cut, and the child said
it could not see the last line. A passing command with 30k of output went to a file with a 2 KB preview (head).

Result: fail for the kit's purpose. With the cap set, a failing suite's summary at the end is not shown, which is
what a worker needs most. The kit does not set `bashOutputMaxChars` (report §5.4 departs here).

### Probe 7: a `Stop` hook through `--settings`

`--settings` with a `Stop` hook that writes its input to a file. The hook ran at the turn end. Its input has
`session_id`, `transcript_path`, `permission_mode`, `effort`, `last_assistant_message`, `background_tasks: []` and
`session_crons: []`.

Result: pass. A hook could check `background_tasks` at a report. Not used yet: the spec agent and the planner end
turns with a legitimate background wait on their reviewer, so a blanket check would block them. The no-timers rule
is in every agent file and in the output of `hsk done` and `hsk finish`.

### Probe 8: `claude --resume <id> --effort <level>` instead of `/effort`

A Haiku child started with `--effort medium` and a `Stop` hook (probe 7) was told "Remember the word PLUM. Reply
with just ok.", then killed, waited and removed. A second child was started with `--resume <first session id>
--effort low` and asked which word it was told to remember. `~/.claude/settings.json` was read before and after;
no `/effort` was sent.

Evidence: the second child answered `PLUM`. Both `Stop` hook inputs have the same `session_id` and
`transcript_path`; the first has `effort: {"level": "medium"}`, the second `{"level": "low"}`. Both requests are
in the one transcript (cache read 23,650 then 27,911 tokens, so the resumed request also read the cache).
`modelSettings` in `settings.json` was the same before and after (Haiku `high`). Spend: under $0.02.

Result: pass. Ending an agent and resuming its session with `--effort` changes the effort, keeps the context and
the session id, and leaves the person's settings alone. Step 2 of the ladder does this, resuming the last session
of the agent's `/clear` chain; a hand-over to a task at another effort starts a fresh agent instead.

### Check: `hcio.py` against the real `hc`

`hcio.start` (`hc run --bg --json --cwd --name --parent --keep --no-notify -- argv`), `hcio.send`
(`hc send <term> --json -- <text>`), `hcio.screen` (`hc read <term> --lines 5`, plain text) and `hcio.end`
(`hc kill`, `hc wait --timeout 10`, `hc rm`) were run on `hc` 0.1.18 with a `bash` child that reads one line.
The child got the text, the screen showed it, and after `end` the terminal was gone. No Claude child, no spend.
`hc get` gives no status object for a plain shell, so the status and turn logic is tested only against the fake
`hc` in `tests/fake_hc.py`, built from probes 2 and 3.

Not checked live: `herdr-app` (not installed here). `hcio.own_pane` assumes `herdr-app ls --json` lists panes
with their `terminal` and `id`; that shape is a guess, marked `[verify]` in the code.

## Autonomous-runs probes (2026-12)

Date: 2026-12-10. gh 2.106.0, hc 0.1.18, on a fine-grained personal access token for `<user>` on `<host>`.
Read-only `gh api graphql` queries only: no writes on any forge, no model spend. Org, repo, host, login names
and commit hashes are scrubbed.

Findings that affect the kit, before the per-probe results:

- `isMergeQueueEnabled` is a `PullRequest` field, not a `Ref` field. The `Ref` type has `branchProtectionRule`
  and `rules`; the `Repository` type has `mergeQueue(branch:)`. Read the queue flag from the task's PR, or
  `Repository.mergeQueue(branch:)` (null when there is no queue).
- A fine-grained token can be denied parts of a query. GraphQL then returns `FORBIDDEN` in `errors` and nulls the
  field, or the whole `repository` when the denied field is a direct child. Query each optional field on its own,
  so one denial does not hide the rest.
- `gh event listen` takes a pull request URL only. It cannot wait on `main` commits.

### P1: GitHub branch rules and merge queue

```sh
gh auth status
gh api graphql -f query='{__type(name:"Ref"){fields{name}}}'          # also Repository, PullRequest
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){
  pullRequests(last:1){nodes{number isMergeQueueEnabled baseRefName}} }}'
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){ mergeQueue(branch:"main"){id} }}'
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){
  ref(qualifiedName:"refs/heads/main"){branchProtectionRule{dismissesStaleReviews}} }}'
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){
  branchProtectionRules(first:5){nodes{dismissesStaleReviews}} }}'
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){
  ref(qualifiedName:"refs/heads/main"){rules(first:10){nodes{type}}} }}'
```

```text
✓ Logged in to <host> account <user> (...)   Token: github_pat_****
Ref fields: branchProtectionRule, rules (no isMergeQueueEnabled)
PullRequest fields: isInMergeQueue, isMergeQueueEnabled, mergeQueue, mergeQueueEntry
{"data":{"repository":{"pullRequests":{"nodes":[{"number":31,"isMergeQueueEnabled":false,"baseRefName":"main"}]}}}}
{"data":{"repository":{"mergeQueue":null}}}
{"data":{"repository":{"ref":{"branchProtectionRule":null}}}}
{"data":{"repository":null},"errors":[{"type":"FORBIDDEN","path":["repository","branchProtectionRules"],
  "message":"Resource not accessible by personal access token"}]}
{"data":{"repository":{"ref":{"rules":{"nodes":[]}}}}}
```

`isMergeQueueEnabled` came back (on the PR). `dismissesStaleReviews` did not: `Repository.branchProtectionRules`
was denied to this token, and `Ref.branchProtectionRule` was null because `main` has no classic rule here. The
enqueue half: not run (needs a user-chosen merge-queue repo).

Result: fail (`dismissesStaleReviews` unreadable on this login; enqueue not run).
Fallback: `[approval] cleared_by_push` counts as `true` when unreadable, and `[merge] method = "queue"` in
`pr.toml` declares a merge queue when `isMergeQueueEnabled` is unreadable.

### P2: `main` commit rollup and `gh event listen`

```sh
gh api graphql -f query='query{repository(owner:"<org>",name:"<repo>"){ object(expression:"main"){
  ... on Commit { history(first:10){ nodes{ abbreviatedOid statusCheckRollup{ state contexts(first:20){
  totalCount nodes{ __typename ... on CheckRun{name conclusion} ... on StatusContext{context state} } } } } } } } }}'
# then the same over the head 5 commits of the login's 30 most recently pushed repositories
gh api graphql -f query='... statusCheckRollup{ contexts(first:5){ totalCount checkRunCount statusContextCount } } ...'
gh event --help
gh event listen --help
```

```text
<sha> rollup: null            (5 of 10 commits on main had no rollup)
<sha> rollup: FAILURE  contexts: [{"__typename":"CheckRun","name":"claude-review","conclusion":"FAILURE"}]
across 30 repositories: CheckRun nodes only; no StatusContext node on any head commit
one <repo>: contexts.nodes = [null] + FORBIDDEN "Resource not accessible by personal access token"
  -> {"checkRunCount":1,"statusContextCount":0}: a CheckRun whose check suite this token cannot read
gh event: "listen: Wait for events on a specific resource", "subscription: Manage event subscriptions (preview)"
  "This is a preview, available on `<host>` to accounts enabled for event subscriptions."
gh event listen: "--resource" takes a pull request URL; events: review.submitted, state.changed, head.changed,
  merge_conflict, check_suite.status.changed. "--timeout" exits 8 when reached. Events can repeat.
```

`CheckRun` nodes came back. `StatusContext`: not run (no commit with both kinds found). `checkRunCount` and
`statusContextCount` on the connection give the counts even when a node is denied. `gh event listen` exists here
(preview); no listener was started.

Result: not run (no commit with both kinds found).
Fallback: GraphQL polling is authoritative; `gh event listen` is only an optional sleep-breaker behind
`[run] use_gh_events = true`.

### P3: non-Claude CLIs in `hc`

```sh
command -v agy
command -v agent
agy --help
agy --version
```

```text
~/.local/bin/agy
(agent: nothing)
agy 1.5.28
  -i, --prompt-interactive   Run an initial prompt interactively and continue the session
  -p, --print, --prompt      Run a single prompt non-interactively and print the response
  --model, --effort (none|low|medium|high|xhigh|max), --mode (accept-edits, auto, plan),
  --settings (JSON, inline or a file path, never saved), --disable-slash-commands (print mode only),
  --dangerously-skip-permissions, -c/--continue, -r/--conversation/--resume <id>
```

`agy` has an interactive first-prompt flag (`-i "<prompt>"`), so `hc run ... -- agy -i "<first message>"` should
start it with its brief. It was not started under `hc`: no model tokens spent.

Result: pass for `agy` (help only, not run under `hc`); not run (`agent` not installed).
Fallback: `hsk drive` in its own `hc run --bg --keep --outlive-parent` terminal works for every CLI.
