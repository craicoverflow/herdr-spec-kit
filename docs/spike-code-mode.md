# Spike: Claude Code Code Mode for kit workers

Status: implemented as an opt-in in 0.18.0 (`[workers] code_mode`, the `code on|off` task segment); see
[run.md](run.md#code-mode-for-workers). Issue #28.

Date: 2026-12-09. Claude Code 2.1.341 (native build), hc 0.1.18, Claude Pro login (banner:
`Claude Pro`; transcripts: `api-request-route` `provider: anthropic`, `credential: login`). Models: Haiku 5.5
(`claude-haiku-5-5`) at `--effort low`, Sonnet 5.5 (`claude-sonnet-5-5`) at `--effort medium`.

Method. Every child was started with `hc run --bg --json --no-notify --parent "$HC_TERMINAL_ID" --cwd <dir>
--name cm-<x> -- <argv>` and ended with `hc kill`, `hc wait --timeout 10`, `hc rm`. The argv is the kit's lean
worker argv from `hsk.py argv --role worker` (env `ENABLE_CLAUDEAI_MCP_SERVERS=false`,
`SLASH_COMMAND_TOOL_CHAR_BUDGET=1500`, `CLAUDE_CODE_PROMPT_CACHE_TTL=5m`, `--tools
Bash,Read,Edit,Write,Glob,Grep,ToolSearch`, `--session-id`, `--settings '{"disableClaudeAiConnectors":true}'`,
`--exclude-dynamic-system-prompt-sections`, prompt last), with the absolute claude path and `~/.local/bin` on the
child's `PATH`. "Code Mode on" means `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` in the env prefix and `REPL` appended
to `--tools`, unless a probe says otherwise. Tokens and costs come from the transcripts: one row per `requestId`;
entries with `model: "<synthetic>"` are tool calls made from inside code and carry no usage, so they are counted
as inner calls, not requests. Prices are the kit's own table (`skills/run/scripts/tasks.py` `price_of`, checked
2026-12-08): Haiku 5.5 $0.10 in / $0.50 out, cache read 0.1x; Sonnet 5.5 $2 / $10, cache read 0.05x; cache write
1.25x input (5-minute TTL). No request went over Haiku's 100k long-prompt threshold. Total spike spend: about
**$0.75** at API list price (probe 7: $0.739; probes 5, 6 and 8: about $0.01).

## Findings that affect the kit

- **Code Mode never starts with the kit's lean `--tools` list.** The banner says `isn't available: this launch's
  tool options ... leave it out`. The kit must append `REPL` to the worker's `--tools` when Code Mode is on.
- **Cost and speed depend on how the worker would otherwise edit.** When a worker may batch edits through the
  shell, Code Mode loses or breaks even. When it must use the Write/Edit tools (as the build skill requires:
  `cat` may be an alias that writes an empty file through a redirect), Code Mode halves the cost and the wall
  time on a 40-file change: Haiku −53% $, −52% wall (3 runs per arm); Sonnet −65% $, −67% wall (1 run per arm).
- **Fixed overhead: about +2.8k prompt tokens per request** with the lean list (Haiku: 10,620 → 13,400 on request
  1). On a small task, that overhead goes unrecovered (Haiku +12% $, n=2).
- **Quality was the same.** All 20 probe-7 runs passed the suite and a hidden check (signature, keyword-only
  arguments, discount before tax, rounding, unchanged `bulk_total`, all 30 extra modules). Both arms committed
  `__pycache__/*.pyc` in some runs (the fixture had no `.gitignore`).
- **The consent dialog is invisible to `hc`.** While it is open, `hc get` reports `status: null`,
  `reported: false`, turn 0: not `blocked`, so the kit's wait loop would treat it as startup idle and wait forever.
  Its default choice is **No**: a stray Enter starts without Code Mode. Consent is per user and stored once in
  `~/.claude.json` as `codeModeCaveatsAcceptedV1: true` and `codeModeAutoModeCaveatAcceptedV1: true`.
- **Resume does not refuse (2.1.341, unlike the docs).** Resuming a Code Mode session without the variable answers
  from the old context and moves the session to the ordinary tools for good. A kit resume must carry the variable
  and `REPL` exactly as the start did, or it silently drops Code Mode for that session.
- **Background code is not offered under `--tools`** (as documented). Each piece of code a worker runs must
  finish within ten minutes, test runs included.
- **The `haiku` and `sonnet` aliases work** on this login (the transcript records `claude-haiku-5-5`), but the docs
  advise full IDs because aliases can pick older models on other providers.
- Children start in **auto mode** (`⏵⏵ auto mode on`, transcript `permissionMode: auto`). No permission prompt or
  countdown appeared in any Code Mode run.

## Probe 1: consent

A Haiku child with Code Mode on (no `--tools`), before any edit to `~/.claude.json`. Screen (`hc read`):

```
  Code Mode (experimental)
  In Code Mode, Claude works by writing and running JavaScript that calls its tools, instead of calling them one at a time.
  ...
  A session that is resumed where Code Mode is off or unavailable moves to the ordinary tools and stays on them. ...
  Sessions start in the same permission mode as without Code Mode, which can be auto mode where it's available. In auto
  mode, the safety check reads each piece of JavaScript once, before it runs. ...
  ❯ No, start without it
    Yes, turn on Code Mode
  enter to confirm · esc to start without it
```

`hc get --json`: `"status": null`, `"reported": false`, `"turn": 0`, not `blocked`. Answered with
`hc keys <t> down enter`; the banner then read `⚠ Code Mode (experimental) is on`, and the status became
`{"app":"claude-code","state":"idle"}`, turn 0. Diff of `~/.claude.json` before/after (beyond Claude Code's usual
startup bookkeeping: counters, caches, `projects.<repo>.last*`): two keys added, both `true`:

```
"codeModeAutoModeCaveatAcceptedV1": true,
"codeModeCaveatsAcceptedV1": true,
```

Every later child (about 30) started with no dialog. I did not need to write the keys by hand.

Result: pass. The dialog can be answered with `hc keys`, but `hc` cannot see that it is waiting.

## Probe 2: the kit's lean `--tools`

Worker argv from `hsk argv` plus the env var:

```
⚠ Code Mode (experimental) isn't available: this launch's tool options (--restricted, --tools, --disallowedTools or a deny rule) leave it out. Starting with the ordinary tools.
```

The same argv with `--tools Bash,Read,Edit,Write,Glob,Grep,ToolSearch,REPL`: `⚠ Code Mode (experimental) is on`.

Result: pass. `REPL` in `--tools` is required.

## Probe 3: ways to turn it on

With `REPL` in `--tools`: (a) `env ... CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude ...`: `is on`; (b) no env var,
`--settings '{"disableClaudeAiConnectors":true,"env":{"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE":"1"}}'`: `is on`.

Result: pass, both work. A `0` anywhere (the person's settings, managed settings) wins over a `1` (docs; not
probed).

## Probe 4: model alias

Banners with `REPL` in `--tools`: `--model haiku` gives `Haiku 5.5 ... Code Mode is on`; `--model sonnet` gives
`Sonnet 5.5 ... is on`; `--model claude-sonnet-5-5` and `claude-haiku-5-5` give `is on`. Transcripts of
`--model haiku` sessions (probe 5) record `"model": "claude-haiku-5-5"`. The `sonnet` alias was not run through a
request, so its transcript model was not checked.

Result: pass on this login. The kit should still pass full IDs (docs: aliases can select older models on some
providers, and then Code Mode does not start).

## Probe 5: prompt size

Lean worker flags, Haiku (alias), prompt `one` in argv, then `hc send` `two`. Prompt tokens per request
(input + cache read + cache write):

| Setting | Request 1 | Request 2 | Request 3 |
|---|---|---|---|
| Code Mode off (lean list) | 10,620 | 11,730 | 12,373 (it ran one Bash call) |
| Code Mode on (lean list + `REPL`) | 13,400 | 14,402 | – |
| Code Mode on, `--model claude-haiku-5-5` | 13,400 | 14,512 | – |
| Code Mode on, no `--tools` at all (probe 8) | 23,783 | – | – |

Probe 7 shows the same gap on request 1 in every run: 10,754 to 10,756 off, 13,532 to 13,536 on (Haiku); 10,090 off,
12,786 on (Sonnet). Overhead ≈ **+2,780 tokens per request (+26% on request 1)**. Cost of that overhead per
request: Haiku 2,780 × $0.10 × 0.1 / 1M ≈ $0.00003 read, × 1.25 ≈ $0.00035 written; Sonnet 2,780 × $2 × 0.05 /
1M ≈ $0.0003 read, × 1.25 ≈ $0.007 written.

Result: pass (measured). Code Mode adds a fixed ~2.8k to every request.

## Probe 6: resume

1. Code Mode session (`--effort medium`): "Remember the word PLUM. Reply with just ok." → `ok`. Killed.
2. `--resume <id> --effort low` with the env var and `REPL`: banner `is on`, answer `PLUM`.
3. The same resume **without** the env var (`REPL` still in `--tools`, and again with the plain lean list): no
   refusal. The screen showed:
   ```
   ∷ This session was in Code Mode (experimental), which is off here. Before its next reply, it moves to the ordinary tools and stays on them. To keep Code Mode, exit now and run:
     CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude --resume
   ```
   and it answered `PLUM`. Request size after the move: 19,134 tokens (13,833 before it).
4. A session started without Code Mode ("Remember PEAR"), resumed with the variable and `REPL`:
   `∷ Code Mode is on, but this session isn't using it, so it continues with the ordinary tools. New sessions use
   Code Mode.`; answer `PEAR`.

Not tested: resuming the demoted session (step 3) again with the variable set. Per the notice, it stays on the
ordinary tools.

Result: partial. The documented refusal did not happen on 2.1.341: the session is silently demoted instead. A
resume must use the same Code Mode setting as the start.

## Probe 7: real task, A/B

**Fixture.** A Python package `shop` (unittest; pytest is not installed) with `calc_total(items, tax)` used in 8
modules (plain, aliased `as total_of` and module-qualified `pricing.calc_total` imports), 4 test files and a
README, plus a bug: `format_price` gives `$1234.5` (2 failing tests). The brief (kit shape: Scope, Details,
Acceptance criteria, Verification, Boundaries, Handoff) asks for `order_total(items, *, tax_rate=0.0,
discount=0.0)` (discount before tax, rounded to 2 places), every caller moved to it, `bulk_total` moved to
`discount=0.1` without changing its results, a new discount test, the README updated, `format_price` fixed, a
commit, and a `DONE <sha>` reply. Three variants:

- **base**: the fixture above.
- **big**: base plus 30 caller modules `shop/ext/region_NN.py` (three import styles) and 30 tests that print a line
  each (39 files to change).
- **rules**: big, plus the kit's usual repo rule in the brief: "Write and change files with your Write and Edit
  tools, never a shell redirect, `sed` or a script."

Each run used a fresh copy of the fixture, the prompt in argv ("You are a kit worker. Read your brief at <path> and
carry it out in the git repo at <fixture>"), and a wait for the turn end. A scoring script then ran the suite,
`git grep calc_total` and hidden checks. No run stopped early, so no follow-up `hc send` was needed. Runs went one
at a time, the arms alternating.

Trust dialog: with `--cwd` set to the fixture (its own git repo under `.spike-code-mode/`), Claude Code showed
"Quick safety check: Is this a project you created or one you trust?", and `hc` reported `blocked`, turn 0.
Workaround: start every worker in the trusted repo root and give it the fixture path. Both arms had the same
setup.

### Summary table

Means per arm. Prompt tokens = input + cache read + cache write, summed over requests. Δ = Code Mode on vs off.

| Fixture | Model | Arm | n | Wall s | Requests | Prompt tok | Output tok | $ / run | Pass |
|---|---|---|---|---|---|---|---|---|---|
| base | Haiku 5.5 low | off | 2 | 20.2 | 6.0 | 92,563 | 3,889 | 0.0041 | 2/2 |
| base | Haiku 5.5 low | on | 2 | 21.8 | 6.5 | 121,124 | 4,143 | 0.0046 | 2/2 |
| | | **Δ** | | **+8%** | +0.5 | +31% | +7% | **+12%** | |
| base | Sonnet 5.5 med | off | 2 | 21.4 | 5.5 | 81,335 | 2,874 | 0.0820 | 2/2 |
| base | Sonnet 5.5 med | on | 2 | 20.1 | 5.0 | 83,820 | 2,436 | 0.0677 | 2/2 |
| | | **Δ** | | **−6%** | −0.5 | +3% | −15% | **−17%** | |
| big | Haiku 5.5 low | off | 2 | 31.6 | 8.5 | 163,089 | 5,961 | 0.0065 | 2/2 |
| big | Haiku 5.5 low | on | 2 | 47.3 | 11.0 | 283,459 | 9,290 | 0.0102 | 2/2 |
| | | **Δ** | | **+50%** | +2.5 | +74% | +56% | **+57%** | |
| rules | Haiku 5.5 low | off | 3 | 77.5 | 9.7 | 274,250 | 18,895 | 0.0163 | 3/3 |
| rules | Haiku 5.5 low | on | 3 | 37.0 | 10.0 | 226,357 | 6,995 | 0.0077 | 3/3 |
| | | **Δ** | | **−52%** | +0.3 | −17% | −63% | **−53%** | |
| rules | Sonnet 5.5 med | off | 1 | 79.0 | 7 | 160,338 | 13,967 | 0.2353 | 1/1 |
| rules | Sonnet 5.5 med | on | 1 | 26.2 | 5 | 100,175 | 3,472 | 0.0818 | 1/1 |
| | | **Δ** | | **−67%** | −2 | −38% | −75% | **−65%** | |

### Per run

| Run | Wall s | Req | Input | Cache read | Cache write | Output | $ | Top-level calls | Inner calls (errors) | Tests / hidden |
|---|---|---|---|---|---|---|---|---|---|---|
| base off Haiku 1 | 17.9 | 5 | 10 | 64,545 | 9,950 | 3,361 | 0.0036 | Read 1, Bash 3 | – | pass / pass |
| base off Haiku 2 | 22.6 | 7 | 14 | 99,092 | 11,515 | 4,418 | 0.0046 | Read 1, Bash 5 | – | pass / pass |
| base on Haiku 1 | 24.0 | 7 | 14 | 122,134 | 12,181 | 4,571 | 0.0050 | REPL 6 | 37 (0) | pass / pass |
| base on Haiku 2 | 19.5 | 6 | 12 | 97,999 | 9,908 | 3,716 | 0.0041 | REPL 5 | 30 (1) | pass / pass |
| base off Sonnet 1 | 20.6 | 5 | 10 | 52,077 | 16,844 | 2,738 | 0.0747 | Bash 4 | – | pass / pass |
| base off Sonnet 2 | 22.2 | 6 | 12 | 72,982 | 20,745 | 3,011 | 0.0893 | Read 1, Bash 4 | – | pass / pass |
| base on Sonnet 1 | 21.4 | 5 | 10 | 63,784 | 19,788 | 2,558 | 0.0814 | REPL 4 | 20 (0) | pass / pass |
| base on Sonnet 2 | 18.8 | 5 | 10 | 74,724 | 9,325 | 2,314 | 0.0539 | REPL 4 | 25 (0) | pass / pass |
| big off Haiku 1 | 36.5 | 9 | 18 | 158,577 | 17,340 | 7,161 | 0.0073 | Bash 8 | – | pass / pass |
| big off Haiku 2 | 26.7 | 8 | 16 | 134,219 | 16,009 | 4,761 | 0.0057 | Bash 7 | – | pass / pass |
| big on Haiku 1 | 41.3 | 10 | 20 | 225,688 | 21,238 | 8,429 | 0.0091 | REPL 9 | 93 (0) | pass / pass |
| big on Haiku 2 | 53.3 | 12 | 24 | 294,622 | 25,326 | 10,151 | 0.0112 | REPL 11 | 128 (1) | pass / pass |
| rules off Haiku 1 | 78.3 | 10 | 20 | 261,990 | 34,344 | 18,998 | 0.0164 | Bash 7, Read 40, Write 40 | – | pass / pass |
| rules off Haiku 2 | 80.3 | 10 | 20 | 253,230 | 36,374 | 19,417 | 0.0168 | Bash 6, Read 27, Edit 62 | – | pass / pass |
| rules off Haiku 3 | 74.0 | 9 | 18 | 200,312 | 36,442 | 18,272 | 0.0157 | Read 41, Bash 5, Write 40, Grep 1 | – | pass / pass |
| rules on Haiku 1 | 33.6 | 8 | 16 | 158,092 | 16,444 | 6,384 | 0.0068 | REPL 7 | 117 (15) | pass / pass |
| rules on Haiku 2 | 40.2 | 12 | 24 | 263,257 | 17,767 | 7,607 | 0.0087 | REPL 11 | 121 (0) | pass / pass |
| rules on Haiku 3 | 37.1 | 10 | 20 | 206,445 | 17,008 | 6,995 | 0.0077 | REPL 9 | 108 (0) | pass / pass |
| rules off Sonnet 1 | 79.0 | 7 | 14 | 127,168 | 33,156 | 13,967 | 0.2353 | Bash 5, Read 40, Write 35, Edit 10 | – | pass / pass |
| rules on Sonnet 1 | 26.2 | 5 | 10 | 84,719 | 15,446 | 3,472 | 0.0818 | REPL 4 | 126 (0) | pass / pass |

Wall time runs from `hc run` to the turn end seen by `hc wait`, startup included. Two top-level REPL results were
errors (one each in the two big-on runs), each followed by a corrected script. Inner errors are failed tool calls
inside code: rules-on Haiku 1 had 15 failed `edit()` calls (an array passed as `old_string`), which the script
caught and handled in its next piece of code.

The cost arithmetic for the two rules Sonnet runs (Sonnet 5.5 $2 / $10, read 0.05x, write 1.25x):
- on: 10 × 2 + 84,719 × 2 × 0.05 + 15,446 × 2 × 1.25 + 3,472 × 10 = 20 + 8,472 + 38,615 + 34,720 = 81,827 µ$ =
  **$0.0818**
- off: 14 × 2 + 127,168 × 0.1 + 33,156 × 2.5 + 13,967 × 10 = 28 + 12,717 + 82,890 + 139,670 = 235,305 µ$ =
  **$0.2353**

The cost arithmetic for rules on Haiku 1 ($0.10 / $0.50, read 0.1x): 16 × 0.1 + 158,092 × 0.01 + 16,444 × 0.125 +
6,384 × 0.5 = 1.6 + 1,581 + 2,056 + 3,192 = 6,830 µ$ = **$0.0068**.

### What drives the numbers

- With the shell allowed (base, big), the off arm already batches: it reads every file with one `for f in ...; do
  cat; done` and rewrites them with heredocs, in 3 to 8 Bash calls. Code Mode does the same work with more, smaller
  pieces of code, and it pays the +2.8k per request on top. On big, it also wrote more code (output +56%).
- With the Write/Edit rule (rules), the off arm emits each file's whole content as tool-call input: 40 Writes or
  62 Edits, in parallel batches, and output tokens triple (~19k on Haiku). Code Mode makes the same 108 to 126
  Read/Edit calls from inside loops of a few lines (`for (const f of files) await edit(f, ...)`): output falls to
  ~7k on Haiku and ~3.5k on Sonnet. Output is the dearest token kind (5x input on Haiku and Sonnet), so cost and
  wall time follow it.
- Cache writes were also lower in rules-on (16 to 18k vs 33 to 36k): fewer large tool inputs are re-sent as new
  cached context.
- The Sonnet base result (−17%) comes from cache-write variance (on 19,788 then 9,325; off 16,844 then 20,745),
  not from fewer requests. Treat base as neutral.

### Visibility for a person watching

Edits made from code show in the pane as ordinary `● Update(shop/report.py)` blocks with their diff. Shell commands
made from code collapse to `Ran 2 shell commands`, so the command text and its output are not on screen (Ctrl+O
in the pane shows the code; `hc read` cannot). Without Code Mode, the pane shows each Bash command, heredocs
included. A person watching sees what changed, but less of what ran.

### Not shown by this fixture

- Long test output: the suite printed 30 short lines. Code Mode can return only the summary line to the model,
  which should help a worker with noisy suites; not measured.
- Tasks with few tool calls (one-file fixes, docs edits): expected to lose by the fixed +2.8k per request, as base
  Haiku did.
- Larger multi-file changes on the shell-allowed path: big already lost to shell batching; a bigger repo may not
  change that.
- Tasks that need reasoning between calls (debugging): Code Mode's batching gives less there; not tested.
- Ten-minute limit per piece of code: no long build or suite was run.
- Opus 5.5 and Fable 5.2 workers: not run. Sonnet rules: one run per arm only.

Result: pass. Code Mode is correct and wins clearly only when the worker must edit with its tools.

## Probe 8: unattended behaviour

- Permission mode: every child started in auto mode (`⏵⏵ auto mode on (shift+tab to cycle)`; transcript
  `{"type":"permission-mode","permissionMode":"auto"}`), from the person's settings (`autoMode` set, no
  `defaultMode`). Code Mode does not change it.
- No permission prompt and no countdown ("will automatically block this request in 1:59") appeared in any of the
  13 Code Mode task runs, which made 20 to 128 inner calls each.
- Startup dialogs that would hang a worker: the Code Mode consent dialog (status `null`, not `blocked`; probe 1),
  shown once per user, and the folder trust dialog (status `blocked`), shown when `--cwd` is an untrusted repo. That
  second one is not specific to Code Mode.
- Background code, asked of a Code Mode child (it answered from its tool definition; nothing was run): with the
  lean `--tools` list, "No. The REPL tool has no background option. Its parameters are code, description, and
  timeout", with no mention of detaching. With no `--tools`: the same parameters, plus "A script still running
  after about 30 seconds is detached and keeps running while later scripts run." This matches the docs: a
  `--tools` launch waits for code and stops it after ten minutes. The model's own description is weak evidence;
  the limit itself was not probed.

Result: partial. Nothing hangs once consent and trust are settled, but kit workers get no background code.

## Recommendation

**Offer Code Mode for workers as an opt-in, off by default.** It is correct (20/20 runs passed every check), and
it cuts cost and wall time by about half on the task shape where it helps: many edits that must go through the
Write/Edit tools, which the build skill requires. Elsewhere it is neutral or worse: +12% on a small Haiku task,
+57% on a 40-file change when the worker may use the shell, and +2.8k tokens on every request. The kit cannot
tell in advance which shape a task has, the feature is experimental, and consent needs a person once, so it should
not be on by default. A per-run or per-task switch fits better than a global one. The planner could set it on
tasks whose brief forbids shell edits and touches many files.

Kit changes it would need:

1. **Config key**, e.g. `code_mode = false` (default), with a per-task override in the tasks file. Workers only. The
   coordinator, the spec agent and reviewers stay off: they make few tool calls.
2. **`adapters.py`**: when on and the program is `claude`, append `REPL` to the role's `--tools` list (`role_tools`).
   Without it, Code Mode does not start (probe 2).
3. **Turning it on**: add `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1` to the env prefix the kit already builds (or
   `"env":{"CLAUDE_CODE_EXPERIMENTAL_CODE_MODE":"1"}` in the one `--settings` JSON; both work, probe 3). Use the
   env prefix: it shows in `hc get` argv. Never write it to the person's settings.
4. **Full model IDs** when on: `claude-haiku-5-5`, `claude-sonnet-5-5`, `claude-opus-5-5`, `claude-fable-5-2`, not
   aliases (probe 4; docs). Refuse or switch off Code Mode for any other model.
5. **Consent**: before the first Code Mode launch, `hsk` reads `~/.claude.json` and checks
   `codeModeCaveatsAcceptedV1 == true`. If it is missing, it does not launch with Code Mode. It tells the person
   to run `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude` once and pick "Yes, turn on Code Mode" (or falls back to
   off). The kit should not write `~/.claude.json` itself or press keys in a worker's pane: the dialog is
   invisible to `hc` (status `null`), and its default answer is No.
6. **Start check**: after launch, read the pane (`hc read --lines`) for `Code Mode (experimental) is on` vs `isn't
   available: <reason>` and record which, so a run that silently fell back to ordinary tools is visible in the
   tasks file and its costs are not misread.
7. **Resume rule**: a resume (ladder step 2, `--resume <id> --effort <level>`) must carry the same env var and the
   same `--tools` (with `REPL`) as the start. On 2.1.341 a resume without it does not fail: it demotes the session
   to ordinary tools for good (probe 6). Record the Code Mode flag per session alongside the session id.
8. **Cost**: `usage`/cost code must skip transcript entries with `model: "<synthetic>"` (inner calls), or request
   counts are inflated (44 "requests" vs 7 real in one run). Token totals are unaffected: those entries carry no
   usage.
9. **Ten-minute limit**: tell Code Mode workers in the build skill to run long suites as a direct Bash call, not
   from inside code. Under `--tools`, code stops at ten minutes and cannot move to the background. Unverified in
   practice.
10. **Watching**: say in the docs that shell commands run from code collapse to "Ran N shell commands" in the
    pane.

Not tested: Opus and Fable workers; more than one Sonnet run on the rules fixture; long or noisy test output; the
ten-minute limit; `hsk`'s real launch and wait path (this spike used its own `hc` wrapper with the kit's argv);
resuming a demoted session with Code Mode on again; Code Mode under a `0` in the person's settings or managed
settings.
