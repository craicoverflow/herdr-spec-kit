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
