# Live end-to-end runs (T29)

Run on 2026-12-07 with Claude Code 2.1.337 and `hc` (Herdr Core), on a throwaway git repo with no remote
(a tiny `calc.py` and a unit test), with the tasks file and briefs written by hand in a temp folder
(`tasks.py lint` passed). The coordinator logic was the `run` skill's, driven by hand with `tasks.py` and
`hc`. Workers were Haiku 5.5 at medium effort, except two Sonnet agents (one 4c worker, the spec review round 2
reviewer) and one Sonnet triage agent. Worker spend per the ledger was about $0.32, of which $0.24 was the Sonnet
4c attempt.

Limits of this setup, which apply to every run below:

- `herdr-app` is not installed, so nothing ran in tabs or panes, and nothing that needs `pane.split` or `tab.new`
  was run. Agents were started as `hc run --bg` children, as the run skill does.
- No GitHub repo was created and nothing was pushed. The `pr` gate run used a stub `gh` (run 3).
- `~/.config/herdr-spec-kit/` was not touched: the `pr` rule and the `[[review.rounds]]` config lived in a temp
  folder, and the ledger, review log and status-line files went to a temp `XDG_STATE_HOME`.
- The coordinator was the test driver, not a Claude coordinator session. A bash terminal stood in as the
  `Coordinator:` address for run 2 and the reviews, so `done:` and `review:` messages landed in a shell (`command
  not found`, harmless). Run 3 used the driver's own terminal, because a worker acts only on messages from its
  `Coordinator:` terminal (see run 3).
- The throwaway repo sat in a folder Claude Code already trusted, so no trust dialog appeared.

## Run 1: Long wait outliving the prompt cache

Result: pass

What ran: T1 (Haiku, medium): one Bash call, `time.sleep(330)`, with a 400000 ms tool timeout, then a file.
Gate `cmd:test -f waited.txt`. `hc wait` timeout was 300 s per call and the agent finished in 5.5 minutes.

What happened: the worker made the 330 s call in the foreground and finished. The gate passed. `tasks cost`
wrote a ledger line with `cache_write_5m: 0`, `cache_write_1h: 2330` and `cache_read: 313565`, and the
requests made after the sleep (5.5 minutes later) still read the cache (`cache_read` 61978 tokens on the first one,
`cache_creation` 255): there was no rebuild.

Finding: this Claude Code writes the 1-hour cache by default (`prompt_cache.ttl` is `"1h"` in the status-line
payload), so a 5.5 minute wait does not outlive it. A wait that outlives the cache would need more than an hour. That
was not run, so the claim "a wait longer than the cache gets a cold rebuild" is still untested. The ledger shows
both the 5 minute and the 1 hour write columns, so a rebuild would be visible.

Fix made: the ledger line for T1 held only 5 of the 10 requests, and $0.003 against $0.015 on the status line.
`started` is set after the agent has been confirmed running, and `tasks cost` counts only requests at or after
`started`, so the first requests (reading the brief) fell outside it. The run skill now takes the time before
`hc run` and records that as `started` (`$START`). Runs 2 and 3 used it: their ledger lines cover all requests.

Status-line fields (checked in this run): the raw payload has `effort.level` (right), `fast_mode` (right) and a
`prompt_cache` object with `warm`, `ttl`, `expires_at`, `misses`. `statusline.py` now prefers `prompt_cache.warm`
for `cache warm|cold`; the test fixture is a trimmed live payload.

## Run 2: Ladder v2 (steps 2, 3, 4a and 4c)

Result: pass (4c was forced, see below)

What ran: T7 (Haiku medium): add `neg(a)`; the gate (`cmd:python3 check_t7.py`, outside the repo) wants three
things the brief does not give: a ticket id in the docstring, and an exact CHANGELOG line. The brief says a
separate gate checks house rules and tells the worker not to look for it or run it. (A first try, T6, passed
at once, because the brief named the gate and Haiku ran it and read its message. T2 passed first time too, by
reading the repo's conventions.)

What happened:

1. Attempt 1 (`haiku:medium`): gate failed on the docstring rule (exit 5). Step 2: the coordinator ran `tasks cost`, sent
   `env -u HC_TERMINAL_ID hc send <term> "/effort high"` (the status line showed `Haiku 5.5:high` at once, and the
   same agent kept its context), then the debugging-protocol message with the gate log path, and recorded
   `attempts=+haiku:high started=$START triage=`. Attempt 2 fixed the docstring and reported `done:`.
2. Gate failed again, on the CHANGELOG rule. Step 3: triage agent (Sonnet, low, read-only, following
   `triage.md`) wrote `T7-triage.md` with first line `class: brief` ("the brief never mentions CHANGELOG.md or the
   ticket id"). It was correct: the brief was deliberately thin. Step 4a: `tasks set triage=brief`, `tasks cost`
   (the ledger line carries `triage: brief`), `status=blocked`; `tasks next` said `blocked`.
3. Step 4c was then forced, to test its mechanics, although the triage class was `brief`: end the agent, `tasks reset`
   (it reset to the base commit and kept the failed work on `e2e/T7-failed-1`), then a new Sonnet worker at the
   same effort (`high`) with one `--settings` JSON that held `statusLine` and `"advisorModel":"opus"`, and the retry
   context (gate log, handoff, triage file, reset text). It fixed both rules, the gate passed, and the ledger line
   for `attempts` `haiku:medium>haiku:high>sonnet:high` cost $0.244.

Not covered: a natural `capability` triage class (I could not make Haiku fail a fair brief), and an advisor call:
the setting was accepted, but the Sonnet worker never called the advisor (no `advisor_message` in its transcript),
so the advisor's usage line was not seen.

Findings, not fixed: the ledger `advisor` field comes from the task line's `advisor` segment, and the 4c recipe
in the run skill does not set it, so a 4c attempt shows `advisor: null` even with the setting on. An `hc wait` made
a second or two after `hc run` can return `status: idle, turn: 0`; hc-wait.md already treats any state it does
not list as "wait again".

## Run 3: The `pr` gate

Result: pass (with a stub `gh`; no real PR)

What ran: T8 (Haiku, gate `pr`): add `sq(a)`, commit, write a stand-in PR URL in the handoff (the repo has no remote, so no
push). The rule was `examples/gates/pr.md` with each `gh` replaced by the absolute path of a stub `gh` script (no
network, logs each call, `gh pr checks --watch` printing "pending" for 90 s, then both checks `pass`), kept in a temp
folder because the real path, `~/.config/herdr-spec-kit/gates/pr.md`, is user config. The coordinator did what the run
skill says: read the URL from the handoff, `tasks set pr=<url>`, replaced `{pr}` and `hc send` it to the same agent.

What happened: after `done:`, the worker ran `gh pr checks --watch` (90 s), `gh pr checks` and `gh pr view`
stub calls, reported `gate: pass`, and the coordinator confirmed with the stub `gh pr view`. `hc wait` showed
`working` for the whole rule, then `reason: message` (the `gate: pass`), then `done`. So a rule that runs 90 s
does not confuse `hc wait`; a rule that runs for hours between messages is still untested.

A first try (T3) failed for reasons of my setup, and shows two rules working as designed: the worker ignored
the rule when it came from a terminal that was not its `Coordinator:`, and again when the brief told it not to run
`gh` or push. The brief of T8 says what the rule will ask, and the worker's `Coordinator:` is the terminal that
sends the rule.

Fixes made: the first paragraph of `examples/gates/pr.md` ("This is an example ... copy it ...") was sent to the
agent with the rest, and the Haiku worker's reply spent words on not copying the file. The example no longer has it
(`docs/extending-gates.md` already says it is an example). The run skill's `pr` step no longer says the long-running
rule is untested, and says to start the message with `Follow <kit>/skills/build/SKILL.md.`.

Not covered: a real GitHub PR and real CI, the fail-fix-push loop of the rule, and a rule that runs for an hour.

## Run 4: Spec review with two `[[review.rounds]]` entries

Result: pass (reviewers started with `hc run`, not `pane.split`)

What ran: a deliberately thin throwaway spec, `reviewers.py` with a temp config with `[[review.rounds]]`: round 1
`haiku-low` (Haiku, effort low), round 2 `sonnet-low` (Sonnet, effort low). For each round: `reviewers.py info`
(the labels and programs, and that round 3 reuses the last entry), `reviewers.py argv` for the argv with the
prompt in place, the reviewer started as an `hc run` child, then triage, a spec edit, and `reviewers.py record`.

What happened: round 1 (Haiku) returned six blockers and two suggestions in the output format; round 2 (Sonnet), on the
fixed spec and a prompt with the `Changed since the last round` sentence, returned no blockers and verdict `approve`.
Each reviewer wrote its file and sent `review: <path>` to the drafter address. The two rounds differed in label and
model, and `record` moved the review and triage files out of `.drafts/` and wrote two lines to the review log with
the labels and the accept/reject counts.

Not covered: the drafter agent itself (I played it), and `herdr-app do pane.split`, which needs `herdr-app`.
A non-Claude reviewer (`agent`, `codex`, `agy`) was not run either.

Slip, cleaned up: my first `record` call ran without the temp `XDG_STATE_HOME` and wrote one line and one
folder to the real `~/.local/state/herdr-spec-kit/reviews/`; I moved them to the temp state, and the other lines
there are untouched.

## Run 5: The `verify` gate, pass and fail

Result: pass

What ran: two done tasks, T4 with `verify cmd:true` and T5 with `verify cmd:false`; `tasks.py verify` on each.

What happened: T4: exit 0, `verified` recorded, and it left `verify_pending`. T5: exit 5, `verify failed for T5
(exit 1)` with the log path `T5-verify.log`, no `verified`, and `tasks next` kept T5 in `verify_pending`
(so `wait`, never `complete`). Nothing was rolled back. A pass after a fix, on a task set to `blocked`, was not
run.

## Summary

| Run | Result | Not covered |
|---|---|---|
| 1 long wait | pass | a wait longer than the 1 hour cache; a cold rebuild |
| 2 ladder v2 | pass (4c forced) | natural `capability` class; an advisor call |
| 3 `pr` gate | pass (stub `gh`) | a real PR and CI; the fix-and-push loop; an hour-long rule |
| 4 review rounds | pass (`hc run`, not `pane.split`) | the drafter; non-Claude reviewers |
| 5 `verify` | pass | a re-verify after a fix |
