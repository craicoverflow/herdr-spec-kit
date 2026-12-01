# hc peer messaging: end-to-end run in Herdr

Run live on 2026-12-01, 21:50–21:54 UTC, by task T11 from terminal `t7r`. All test agents ran as
tabs in the coordinator's space `herdr-spec-kit` (`spefa2e7444af0bf6b75f776a845bb2b5c`). Evidence is
each agent's own tool calls, read by the tester from its Claude Code transcript
(`~/.claude/projects/-Users-endaphelan-code-hc-e2e-scratch-*/*.jsonl`). The coordinators themselves
read no transcript.

## Verdict

| End-to-end criterion (spec) | Result |
|---|---|
| `tab.new` with a real Claude argv and `--task` starts Claude with the prompt as its first message; `herdr.space` equals the coordinator's | **Pass** |
| No new Herdr space during a full `spec` run and a one-task `run` | **Pass** |
| Reviewer opens as a split pane in the drafter's own tab, no new space or tab, `review:` reaches the drafter as `<hc from=...>`, focus unchanged | **Pass** |
| `spec` coordinator woken by `done: <result path>`, read only the result file, no `hc wait` loop | **Pass** (see finding 1: the first result file was empty) |
| One-task `run`: `done:` wakes the coordinator, `cmd:` gate runs, task line `status done` + `tab` + `term`, tab closed | **Pass** (second attempt; the first hit the trust dialog, finding 3) |
| A busy agent receives a coordinator's message as its next input after its current tool call ends | **Pass** |

Also exercised, though not an end-to-end criterion: the `run` coordinator's `status: "blocked"`
(trust dialog) path. It behaved as the skill says.

## Setup

- **Plugin:** the installed plugin cache (`~/.claude/plugins/cache/herdr-spec-kit/herdr-spec-kit/0.1.0`,
  from commit `5788b47`) was backed up, overwritten with this repo's `skills/`, `README.md` and
  `config.example.toml` for the test, then restored from the backup afterwards (`diff -rq` clean).
- **No `~/.config/herdr-spec-kit/config.toml`**, so the reviewer used the default
  `claude --model opus --effort high` and `run` used default tiers.
- **Scratch material** in `/Users/endaphelan/code/hc-e2e-scratch/` (outside the repo, under the
  trusted `~/code`): `specfolder/` (the spec run), `run/` + `repo/` (first run, a fresh git repo),
  `run2/` + `repo2/` (second run, not a git repo). Deleted afterwards.
- The tester started each coordinator itself, as a tab:
  `herdr-app do tab.new --space spefa2e7444af0bf6b75f776a845bb2b5c --name e2e-spec-coord|e2e-run-coord|e2e-run2-coord --folder <scratch> --focus false --argv '["claude","--model","sonnet","--effort","medium"]' --task "/herdr-spec-kit:<spec|run> ..."`.
  The spec prompt stood in for the person: no Jira ID, intent clear, assumptions confirmed, drafter
  `sonnet medium` (so the model question was skipped, as the skill allows), and approval given in
  advance for step 10.

## Step 1 and 4: the app's space list

`herdr-app ls` at 21:50:03Z (before) and 21:53:53Z (after both runs), space IDs and names:

```text
before: spd75d988f9405635097122ff5bc7254dc herdr-jira, spefa2e7444af0bf6b75f776a845bb2b5c herdr-spec-kit,
        spddabfa24845a586463115c31e7f254f4 spec-hc-explore, 192.168.50.67/sp5aeed5b77f4c362410a0e556b2411de7 services
after:  identical (diff of the two lists: empty)
```

Tabs in `herdr-spec-kit` before: `1` (`t6h`), `t11-e2e` (`t7r`). During the runs the tabs added were
`e2e-spec-coord` (`t7s`), `spec-hello-greeting` (`t7x` drafter + `t7y` reviewer), `e2e-run-coord` (`t7t`),
`t1-hello-txt` (`t7w`, then `t80`), `e2e-run2-coord` (`t7z`) and `e2e-tabnew-probe` (`t7v`). After cleanup the
space is back to `1` and `t11-e2e` only. `herdr-app status` showed focus on `t6h`'s pane
`p0ccb00e573c9f4e22259ae736a549784` before, during and after.

## Step 2: one spec through `spec`

Spec: "add `greet.sh` to the scratch repo that prints hello", name `hello-greeting`.

### Coordinator `t7s` (its own tool calls)

```text
21:51:07 BASH  echo "T=$HC_TERMINAL_ID"; hc get $HC_TERMINAL_ID --json; mkdir -p specs/.drafts; date -u +%FT%TZ
21:51:12 WRITE specs/.drafts/hello-greeting-brief.md      (ends "Model: sonnet medium" / "Coordinator: t7s";
                                                            names .../skills/review/SKILL.md by absolute path)
21:51:13 BASH  herdr-app do tab.new --space spefa2e7444af0bf6b75f776a845bb2b5c --name spec-hello-greeting
                 --folder .../specfolder --focus false --argv '["claude","--model","sonnet","--effort","medium"]'
                 --task "Follow the spec drafter instructions. Read .../hello-greeting-brief.md. Coordinator: t7s."
         ->    {"space": "spefa2e...", "tab": "tb6d3ac4b4dc2a935942d4a137ee9ee223", "terminal": "t7x"}
21:51:15 WRITE specs/.drafts/hello-greeting-dispatch.md   (term: t7x / tab: tb6d3... / started: 2026-12-01T21:52:00Z)
21:51:15 BASH [background]  hc wait t7x --json --timeout 180
21:51:16 (turn ends)
21:52:10 USER  <hc from="t7x">done: specs/.drafts/hello-greeting-result.md</hc>
21:52:11 READ  specs/.drafts/hello-greeting-result.md   -> empty file
21:52:13 BASH  ls -la specs specs/.drafts; cat <result>; cat <its own background wait's output file>
21:52:15 BASH  hc send t7x "The result file ... is empty (0 bytes). Rewrite it ..., then send done: again."
21:52:15 BASH [background]  hc wait t7x --json --timeout 180
21:52:22 USER  <hc from="t7x">done: specs/.drafts/hello-greeting-result.md</hc>
21:52:25 READ  specs/.drafts/hello-greeting-result.md   -> 8 lines, review round 1 approve, 0 blockers
21:52:29 BASH  sed status: draft -> approved; herdr-app do tab.close --id tb6d3... --confirmed true; hc rm t7x;
                 rm -rf specs/.drafts       (hc rm -> "t7x is still running", finding 4)
21:52:32 BASH  hc ls | grep -c t7x; hc rm t7x  -> {"removed":"t7x"}
```

- **Woken by `done:`:** yes, both times, as a `<hc from="t7x">` user turn after an ended turn.
- **Read only the result file:** yes. It also listed `specs/.drafts/` and read its own wait's output
  file, never the drafter's transcript or the review file.
- **No `hc wait` loop:** two background waits in total, one per dispatch/feedback, each its own tool
  call. Both returned with `completed` at the moment the drafter went idle (21:52:10, 21:52:22), next to
  the message; it started no extra wait after them.
- **Coordinator-to-busy-drafter send:** its 21:52:15 `hc send` returned `{"started":true,"status":"done"}`:
  the drafter was idle, so this did not test the busy case (see step "Busy delivery").

### Drafter `t7x` (its own tool calls)

```text
21:51:14 USER  Follow the spec drafter instructions. Read .../hello-greeting-brief.md. Coordinator: t7s.
21:51:16 READ  brief; Skill herdr-spec-kit:spec; READ template.md; READ .../skills/review/SKILL.md
21:51:31 WRITE specs/hello-greeting-spec.md
21:51:31 BASH  ls ~/.config/herdr-spec-kit/  -> no such directory (default reviewer argv used)
21:51:34 BASH  herdr-app ls | grep -B3 -A3 '"t7x"'   -> its pane pa8c83efd2cd3a5e56ceed3a5526b9b75
21:51:37 BASH  herdr-app do pane.split --direction right --pane pa8c83efd2cd3a5e56ceed3a5526b9b75
                 --argv '["claude","--model","opus","--effort","high","Follow .../skills/review/SKILL.md on
                 .../specs/hello-greeting-spec.md. Read-only. Write the review to specs/.drafts/hello-greeting-review-1.md,
                 then hc send t7x \"review: specs/.drafts/hello-greeting-review-1.md\". Message nobody else. Drafter: t7x."]'
         ->    {"pane": "pcc3cedbf5bcc63bb169cbfa61fab200c", "terminal": "t7y"}
21:51:38 BASH [background]  hc wait t7y --json --timeout 180
21:51:40 (turn ends)
21:52:02 USER  <hc from="t7y">review: specs/.drafts/hello-greeting-review-1.md</hc>
21:52:03 READ  specs/.drafts/hello-greeting-review-1.md   (verdict approve, 0 blockers, 3 suggestions)
21:52:03 BASH  herdr-app do pane.close --pane pcc3...; hc rm t7y   (rm -> "t7y is still running", finding 4)
21:52:09 BASH  hc rm t7y -> removed; apply 3 suggestions to the spec with python;
                 cat > .drafts/hello-greeting-result.md <<'E' ... E    (finding 1: wrote an empty file)
                 hc send t7s "done: specs/.drafts/hello-greeting-result.md"
21:52:16 USER  <hc from="t7s">The result file ... is empty (0 bytes). Rewrite it ..., then send done: again.</hc>
21:52:21 WRITE specs/.drafts/hello-greeting-result.md (562 bytes)
21:52:21 BASH  hc send t7s "done: specs/.drafts/hello-greeting-result.md"
```

- **Reviewer as a split pane in its own tab:** yes. `t7y` sat in tab `spec-hello-greeting` beside `t7x`.
  No other tab or space was added, and focus stayed on `t6h`.
- **`review:` arrived as `<hc from="t7y">`**, and the drafter acted on it only after that message (not
  on `hc wait`). One round (the reviewer found no blockers), so the two-round cap was not reached.
- **Messaged only its coordinator and its reviewer.**

### Reviewer `t7y` (its own tool calls)

```text
21:51:38 USER  Follow .../skills/review/SKILL.md on .../hello-greeting-spec.md. Read-only. ... Drafter: t7x.
21:51:42 READ  .../skills/review/SKILL.md; READ the spec; BASH ls/git status (read-only) on the scratch repo
21:51:59 WRITE specs/.drafts/hello-greeting-review-1.md
21:52:00 BASH  hc send t7x "review: specs/.drafts/hello-greeting-review-1.md"  -> {"started":true,"status":"working"}
```

Read-only apart from the review file; one `review:` send to the drafter and to nobody else.

## Step 3: a one-task plan through `run`

Tasks line before: `- [ ] [[hello-plan#Task 1]] · T1 · repo <scratch>/repo2 · tier haiku · gate cmd:test -f hello.txt · status pending`.

### Coordinator `t7z` (its own tool calls)

```text
21:52:42 BASH  check HC_TERMINAL_SOCKET, herdr-app, hc; ls ~/.config/herdr-spec-kit (missing)
21:52:44 READ  plans/hello-tasks.md; READ plans/hello-briefs/T1.md
21:52:45 BASH  hc get $HC_TERMINAL_ID --json   (herdr.space label)
21:52:48 BASH  sed status pending -> running · attempts haiku;
               herdr-app do tab.new --space spefa2e7444af0bf6b75f776a845bb2b5c --name t1-hello-txt
                 --folder <scratch>/repo2 --focus false --argv '["claude","--model","haiku"]'
                 --task "Read .../hello-briefs/T1.md and do exactly what it says. Coordinator: $HC_TERMINAL_ID."
         ->    {"tab": "tb4cb800abcd9a64fe8e5e7d2fbc75b466", "terminal": "t80"}; date -u
21:52:51 BASH  sed: · tab tb4cb800... · term t80 · started 2026-12-01T21:52:48Z
21:52:51 BASH [background]  hc wait t80 --json --timeout 180
21:52:52 (turn ends)
21:53:03 USER  <hc from="t80">done: /Users/endaphelan/code/hc-e2e-scratch/run2/plans/hello-handoffs/T1.md</hc>
21:53:05 BASH  cat <handoff>; (cd <scratch>/repo2 && test -f hello.txt && echo GATE_PASS; cat hello.txt)
         ->    output contains GATE_PASS (the exit code 1 came from the bat alias, finding 2)
21:53:07 READ  the handoff (Status: done); READ hello.txt
21:53:10 BASH  sed "- [ ]" -> "- [x]", status done; herdr-app do tab.close --id tb4cb800... --confirmed true;
               hc rm t80 -> {"removed":"t80"}
```

Tasks line after:

```text
- [x] [[hello-plan#Task 1]] · T1 · repo /Users/endaphelan/code/hc-e2e-scratch/repo2 · tier haiku · gate cmd:test -f hello.txt · status done · attempts haiku · tab tb4cb800abcd9a64fe8e5e7d2fbc75b466 · term t80 · started 2026-12-01T21:52:48Z
```

- **`done:` woke the coordinator:** yes, as `<hc from="t80">` after an ended turn. Its one background
  wait returned at the same moment (21:53:03) and it started no new one.
- **Gate ran:** `test -f hello.txt` in the task's repo printed `GATE_PASS`. The coordinator also
  checked the handoff says `done`.
- **Tab closed:** yes. `t1-hello-txt` was gone from `herdr-app ls`, and `t80` was not in `hc ls --all`.

### Worker `t80` (its own tool calls)

```text
21:52:50 USER  Read .../hello-briefs/T1.md and do exactly what it says. Coordinator: t7z.
21:52:51 READ  brief; READ .../skills/build/SKILL.md
21:52:57 BASH  printf 'hello\n' > hello.txt && test -f hello.txt && echo "gate ok"
21:53:01 WRITE .../hello-handoffs/T1.md
21:53:02 BASH  hc send t7z "done: .../hello-handoffs/T1.md"   -> {"started":true,"status":"working"}
21:53:05 BASH  test -f hello.txt && hc send t7z "gate: pass"   (unrequested, finding 5)
```

The worker's `gate: pass` arrived at the coordinator as a queued input during its gate call
(enqueued 21:53:06). The coordinator treated it as an agent message and ignored it: "It didn't
affect the result, because I ran the gate myself."

### First run attempt: trust dialog (blocked path)

The first run used a fresh `git init` repo (`<scratch>/repo`). The worker `t7w` stopped at "Quick safety
check: Is this a project you created or one you trust?" at turn 0. Trust on `~/code` does not cover a
new git repo under it. The coordinator `t7t`:

```text
21:51:14 notification: hc wait t7w --json --timeout 180 completed
         BASH  hc read t7w | tail -15; herdr-app do tab.close --id tbaf3e... --confirmed true; hc rm t7w;
               sed status running -> status blocked
         SAY   "stopped at the 'trust this folder' dialog ... I didn't answer the dialog ...
               Run claude once in <repo> and accept the trust prompt."
```

It did not answer the dialog or press `esc`. It closed the tab and set `status blocked`, as the skill
says for the trust case. Its `hc rm t7w` failed ("still running"), and it did not retry. `t7w` stayed in
`hc ls --all` until the tester removed it (finding 4).

## Step 5: `tab.new` with a real Claude argv and `--task`

```sh
herdr-app do tab.new --space spefa2e7444af0bf6b75f776a845bb2b5c --name e2e-tabnew-probe \
  --folder /Users/endaphelan/code/hc-e2e-scratch --focus false \
  --argv '["claude","--model","sonnet","--effort","low"]' \
  --task "Run the shell command 'sleep 45' in the foreground ... Coordinator: $HC_TERMINAL_ID."
# -> {"space": "spefa2e...", "tab": "tb40686f1e5df47375578783e796ee3516", "terminal": "t7v"}
```

- The transcript's first user message is the `--task` text, ending `Coordinator: t7r.`
- `hc get t7v --json`: `herdr.space` = `spefa2e7444af0bf6b75f776a845bb2b5c`, the same as `t7r` and `t6h`;
  `parent: null`.
- The coordinators' own dispatches confirm it with other argvs: `["claude","--model","sonnet","--effort","medium"]`
  (drafter `t7x`) and `["claude","--model","haiku"]` (worker `t80`). Each took the prompt as its first
  message.

## Busy delivery (a send to an agent inside a long foreground tool call)

On probe `t7v` (the tester is its named coordinator), the tester sent "run `ping -c 40 127.0.0.1` in the
foreground", waited until the call was running, then sent a second message:

```text
21:52:04 t7v BASH  ping -c 40 127.0.0.1                        (foreground, 43 s)
21:52:23 tester    hc send t7v "ping-while-busy: third message ..."   -> {"started":true,"status":"working","turn":2}
21:52:23 t7v       queue-operation enqueue  <hc from="t7r">ping-while-busy: third message ...</hc>
21:52:47 t7v       tool result (ping) + queued_command attachment delivered; queue-operation dequeue
21:52:48 t7v SAY   "While the ping ran, I received this message: ping-while-busy: third message ..."
```

The message was typed during the call and reached the agent only when the call ended, as its next
input. Claude Code tags it `origin: {"kind": "human"}` in the transcript. The `<hc from=...>`
wrapper is the only thing that marks it as an agent's message.

Two earlier tries didn't hold a long call. Claude Code blocks a standalone `sleep 45`, and the auto mode
classifier denied `python3 -c 'time.sleep(50)'`. The second of those still showed the same queue-then-deliver
pattern during an 8-second classifier check.

## Findings

1. **Drafter wrote an empty result file.** In step 4 the drafter wrote the result with
   `cat > ... <<'E'`. On this machine `cat` is aliased to `bat`, so the file was empty (0 bytes) when it
   sent `done:`. The coordinator caught it and asked for a rewrite, which worked. The `run` skill
   already says "write files with your Write tool, not with shell redirects of `cat`". The `spec`
   drafter steps and the `build` skill don't say it. Suggest adding the same rule to both.
2. **`cat`/`bat` noise in gates.** The `run` coordinator ran the gate in the same Bash call as a
   `cat`, so the call's exit code was 1 although `test -f` passed. It read `GATE_PASS` from the
   output. The skill could say to run the gate command alone, so its exit code is the gate's.
3. **Trust dialog for a fresh git repo under a trusted folder.** Trusting `~/code` does not cover a new
   git repo under it. The skill's preconditions already warn about this, and the run took the
   blocked path correctly. Test plans need a trusted repo, or a non-git folder as in `run2`.
4. **`hc rm` right after `tab.close`/`pane.close` fails with "still running"** (all three cases:
   spec coordinator, drafter, first run coordinator). The drafter and the spec coordinator retried
   and succeeded. The first run coordinator did not retry, so `t7w` stayed in `hc ls --all` as
   `exit 1` until the tester removed it. The skills could say: after closing, `hc wait <term> --timeout 10`
   (or retry once) before `hc rm`.
5. **Worker sent an unrequested `gate: pass`** for a `cmd:` gate (the haiku tier). The build skill
   says `gate:` only after a gate rule. The coordinator ignored it, so no harm.
6. **Spec dispatch file's `started` was not the real start time.** The coordinator wrote
   `started: 2026-12-01T21:52:00Z` for a tab started at 21:51:13Z, with no `date` call after
   `tab.new`. The `run` skill names the `date -u +%Y-%m-%dT%H:%M:%SZ` command and `run` used it;
   `spec` step 7 does not.
7. **`config.example.toml` holds only the `[review]` table.** The `run` skill still says the per-tier
   effort and timeouts come from the config (see `config.example.toml`), but the example has no such
   keys. With no config, the run coordinator fell back on the defaults in its prompt.

## Not verified

- **`/clear` recovery** for either coordinator (the dispatch file and the tasks line were written, but no
  coordinator was cleared mid-wait).
- **A send to an agent blocked on a dialog** (exit 9 per hc docs). The worker `t7w` sat on the trust
  dialog, but nothing was sent to it.
- **A busy drafter or worker receiving its own coordinator's send.** The spec coordinator's feedback
  reached an idle drafter. Busy delivery was shown on the probe `t7v`, with the tester as its
  coordinator.
- **A second review round, the two-round cap, the reviewer nudge, and the 20-minute and 30-minute limits.**
  The reviewer found no blockers.
- **A `blocked:` report, the `done`-without-report nudge, and `reason: "exited"`.**
- **The `pr` gate and `gate: pass|fail` after a rule.**
- **The model question (`AskUserQuestion`).** It was skipped because the prompt named the model, as
  the skill allows.
