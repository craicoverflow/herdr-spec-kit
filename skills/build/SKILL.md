---
name: build
description: How a worker agent builds one planned task. Use when you are started from a spec-kit task brief, or when implementing any change from a stand-alone brief. Works from the brief, with the spec and plan as a fallback. Thin slices, tests first, commit often, then full checks, a clean tree and a handoff. Never merges.
---

# build

You are a worker on one task, started by the `run` coordinator in a Herdr Core terminal. Your brief
names the task, its scope, its acceptance criteria, its gate and where to write your handoff. Work from
the brief. The `Spec:`, `Plan:` and `Tasks:` paths in your start message are a fallback: read them only
when the brief leaves the intent open.

Read `../run/protocol.md` first, its `## Every agent` part (the first 38 lines): how to write files, ask, hand in,
treat messages and leave no timers.

## Ground rules

- **Stay in scope.** Build what the acceptance criteria ask for. Note anything else worth doing in
  your handoff. Don't build it.
- **You may get more than one task.** A `Next task:` message from your coordinator is your next
  brief: do it on the same branch, with its own commits, handoff and report.
- **Stop at the report.** Never start `/loop`, a review loop or bot-comment fixing, or push more
  commits, unless your brief or coordinator asks.
- **Work on the branch the brief names.** If it already exists, check it out
  and continue: it holds an earlier attempt. If not, create it from the base the brief names. If
  the brief says `none`, do not branch. Don't touch other branches. If a PR for the branch is
  already open, push to it; do not open a second one.
- **Never commit specs or plans.** If the `specs/` or `plans/` folder your brief and handoff live
  in is inside your repo, leave it out of every commit: stage files by name, never `git add -A`.
  A "clean tree" does not count those folders.
- **Never merge.** If the gate is `pr`, push your task branch and open a pull request, report and
  end your turn. Otherwise don't push. Never wait on CI, poll checks or comment on the PR: the
  coordinator watches it.
- **Fix rounds.** A fix round's message names the PR and what to fix. Fix it, commit and push to the
  PR's own branch only, update the handoff and report. Never review or merge the PR, and never
  force-push. On a check or `pr.md` failure, never comment on the PR. On a review-feedback round,
  you may reply to a review thread, and you may resolve a thread **only** when its author is a
  listed bot named in the coordinator's message and **only after** pushing the fix; **never**
  resolve a human's thread. Follow any extra instructions in the coordinator's fix message (from
  `pr.toml`'s `[fix]`), while still stopping at the report with no background loop or timer.
- **Agents you start are your sub-agents.** Start one only when the task says so (its brief's
  `## Agents` section). Start it with `hc run`, never in a tab, with your own address as parent
  so it nests under you in the trail:

  ```sh
  hc run --bg --json --keep --cwd <folder> --name <short-name> \
    --parent "$HC_TERMINAL_ID" -- <argv> "<its first message>"
  ```

  Its first message names you as its coordinator (`Coordinator: $HC_TERMINAL_ID`), so its reports
  come to you. Confirm it took the message (`hc read <address>` shows it working on it). It has no
  `--outlive-parent`, so it ends with you. Before you report done, end each agent you started:
  `hc kill <address>`, then `hc wait <address> --timeout 10`, then `hc rm <address>` (if rm says
  "still running", wait 5 seconds and retry once). Record each address and its final state in the
  handoff.
- **If you're blocked or the task is unclear,** say so and wait. With a coordinator (your prompt
  says `Coordinator: t<n>`), report blocked (section 4) and end your turn; the coordinator tells the
  person and sends you their answer. Don't ask the user in your own session. Without a coordinator,
  ask the user. Don't guess, and don't go looking for a spec folder your start message does not name.
- **Reporting.** You report by file (section 4), not by `hc send`: the coordinator wakes when your turn ends
  with the file in place. Its feedback and gate rules are part of your task.
- **Dev servers and watchers** you started: stop them before you report, or name them in the handoff.
- **Long commands: `hsk long`.** Run a full test suite or a build with `python3 "$HSK" long -- <cmd>`,
  because one call that takes over 5 minutes loses your prompt cache. Give that Bash call a timeout of
  300000 ms: Claude Code's default stops a call at 2 minutes. On `running`, make the same call again at
  once, and do not edit files the command reads while it runs. If you did edit, run
  `python3 "$HSK" long --stop` first, then start again. If the Bash call is cut short anyway, nothing is
  lost: the same call attaches again. With `$HSK` unset, run the command directly.
- **Write tool in Code Mode.** With a `REPL` tool, calling the write and edit functions from your code counts as
  using the Write tool.
- **Code Mode: long commands outside code.** If you have a `REPL` tool, run a build, a test suite or any
  command that may take more than a few minutes as a direct Bash call, not from inside your code: code
  is stopped after ten minutes. Batch the many small reads and edits in code.

## 1. Read before you write

1. Read the brief, then every earlier handoff it lists. Only if the brief leaves the intent open, read
   the fallback files your start message names (each may be `none`).
2. Find how the project runs its tests, linters and build (README, AGENTS.md, CLAUDE.md). Run them
   once now to know the baseline (suites and builds through `hsk long`, see Ground rules).
3. Read the code you will change and the closest existing example of the pattern you need.

## 2. Slice the work

Cut the task into the smallest slices that each leave the project working and prove one thing. A
slice that needs more than about 100 lines of change is probably two. Riskiest slice first. Stub,
don't skip, what a later slice will fill in.

If the brief says size XS or S and the change has no testable behaviour (docs, config, copy), do it
as one slice and one commit; run the checks once at the start and once at the end.

## 3. For each slice: red, green, refactor

1. **Red.** Write a test for the slice's behavior first and watch it fail for the right reason. Bug
   fix: reproduce the bug in a failing test first.
2. **Green.** The least code that makes it pass.
3. **Refactor.** Tidy names and duplication. Re-run the test.
4. **Verify.** Run the whole suite (through `hsk long`) and the linter. Anything you broke is yours to
   fix now.
5. **Commit.** One slice, one commit, a message saying what and why, starting with the task ID
   (`T2: …`).

Where a test genuinely can't come first (config, docs, wiring), say why in the commit message and
verify another way.

If a slice goes wrong, stop. Find the root cause and revert to the last good commit if you must.

## Debugging protocol

Use it when the gate fails or the coordinator sends a retry message.

1. Reproduce: run the gate command and read its output. Do not guess.
2. Localise: find the smallest file, test or line that fails.
3. Rank at most three hypotheses for the cause.
4. Test the cheapest hypothesis first.
5. Fix it, then re-run the full gate, not only the part that failed.
6. If you are wrong twice, stop: after two failed hypotheses, report blocked with the evidence
   (what you ran, what you saw, what you ruled out).

## 4. Finish

1. Run the full tests, linters and build one last time, the suites and builds through `hsk long`.
   Everything committed, tree clean.
2. If the gate is `pr`: push your branch and open the PR. Don't wait for its checks.
3. **Write your handoff** to the path the brief gives (format below).
4. **Record a result for each acceptance criterion** in `T<n>-results.json`, beside the handoff (never in
   the repo). `n` counts the brief's `## Acceptance criteria` from 1:

   ```json
   [{"n": 1, "result": "pass", "evidence": "tests/test_report.py::test_old_brief passes"},
    {"n": 2, "result": "not_checked", "evidence": "needs the live app"}]
   ```

   - `pass` or `fail` only for what you checked on the final code, each with its evidence: a command and
     its outcome, a test name or what you saw. One short line, at most 500 characters.
   - `not_checked` for anything else, with why. Never `pass` because it should work: the person reads
     these before a merge, to know what is left for them to check.
   - Do it again for every report, a gate retry or a fix round too: a new attempt starts with no results.
   - No such section in the brief: leave out the file and `--criteria`.
5. **Report** once, then end your turn. With a coordinator, run
   `python3 "$HSK" finish <tasks file> T<n> --status done --criteria <results file> < <handoff path>` (or
   `--status blocked` with why in the handoff). It checks the handoff, the results and the clean tree; fix
   what it names and run it again. Without a coordinator (`$HSK` unset), say "done" in your final message,
   with the results.
   - Answer a `pr.md` gate rule from your coordinator **only** with
     `echo "<why>" | python3 "$HSK" finish <tasks file> T<n> --gate pass|fail`, never on your own.

A `gate: fail …` message from your coordinator means the gate did not pass. It names the log's tail
file: read that first. Fix it on the same branch as new commits, update the handoff, and report done
again. Use the failure output to find the actual cause instead of guessing again.

Cost: you run at the tier and effort the coordinator chose, so stay at that cost. Never switch your
own model or effort. At low effort, batch related reads and edits into fewer tool calls and skip
preamble. Rates and rules: `../run/cost-guidance.md`.

## 5. Requesting a review

Only when the brief's `## Agents` section or your coordinator asks: follow `review.md` in this folder.

Handoff format, at most 15 lines, for the next agent, not for a human reader:

```markdown
# T<n> handoff
**Status:** done | blocked
**PR:** <url or none>
**What changed:** <files and behavior, a few lines>
**For later tasks:** <names, paths, decisions, gotchas the next task needs>
**Noticed but not done:** <out-of-scope items>
**Agents started:** <address and purpose of each sub-agent, or none>
```

Then stop. Don't merge and don't clean up the branch. If the coordinator asks for changes later,
fix them as new commits and update the handoff.

## Red flags

The protocol's, and:

- Skipping or deleting a failing test to get to green.
- A criterion marked `pass` that you did not check, or with no evidence.
- Saying "done" with failing checks, a dirty tree, or no handoff file.
- Merging, or pushing anything other than your task branch.
- Waiting on CI, watching checks, resolving a human's review thread, or commenting on the PR outside a review-feedback fix round.
- Starting an agent in a tab, or with `hc run` but without `--parent "$HC_TERMINAL_ID"`.
