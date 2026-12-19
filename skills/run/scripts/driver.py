"""The kit's post-push commands: what happens to a task after its worker pushed and `hsk watch` found an
event. Standard library only. hsk.py exposes each one as a subcommand.

    pr_rule   run the optional pr.md rule once, on a PR whose checks are already green
    fix       one worker pushes fix commits to the same PR after its checks (or pr.md turn) failed,
              within a round cap, and never on an approved PR a push would clear without --yes
    merge     the only way the kit merges: refuses `never` and `ask` without --yes, re-checks the PR on the
              forge (open, head = the watched green SHA, [checks], [approval], [merge] when), then enqueues
              on a merge-queue branch or runs gh pr merge --<method> --match-head-commit <sha>
    pause     write plans/.<prefix>.pause: tick and drive then do nothing
    stop      pause, end every live terminal of the run, block its running tasks and restore their repos
    resume    lift the pause; with a task ID, unblock it the right way for where it is: done after the
              merge, waiting on an open PR, pending only with no PR at all
    tick      look at the run once (live workers, open PRs), take one deterministic step, record it and exit;
              inside Herdr or outside it (cron, a systemd --user timer), so no coordinator session has to stay up

The helpers (launch, restore, task-line writes) live in hsk.py; hsk.py registers itself as the module
`hsk` before it imports this one, so both share one copy.
"""

import contextlib
import fcntl
import io
import json
import os
import shlex
import subprocess
import time
import urllib.parse

import forges
import hsk
import ledger
import tasks
import watch

PR_RULE_MESSAGE = ("CI checks on {pr} are already green; do not wait, poll, comment or merge. Evaluate this rule "
                   "once:\n{rule}\nReport once with python3 \"$HSK\" finish {tasks} {tid} --gate pass|fail (reason on "
                   "stdin), then end your turn.")


RESUME_FRESH_SECONDS = 300
CI_LOG_LINES = 40
FIX_MESSAGE = ("Follow {kit}/skills/build/SKILL.md. Fix round {round} of {allowed} on PR {pr}: {what}. Brief: {brief}. "
               "Handoff: {handoff}. Failure: {tail}.{details} {rules} Update the handoff, then "
               "report with python3 \"$HSK\" finish {tasks} {tid} --status done < <handoff file>. Task: {tid}. "
               "Coordinator: {me}.{custom}{note}")
REQUEST_MESSAGE = ("Follow {kit}/skills/build/SKILL.md. Change round {round} on PR {pr} (the person's request). "
                   "Brief: {brief}. Handoff: {handoff}. "
                   "The person's request, word for word:\n{request}\n"
                   "{rules} Update the handoff, then report with "
                   "python3 \"$HSK\" finish {tasks} {tid} --status done < <handoff file>. "
                   "Task: {tid}. Coordinator: {me}.{custom}")

# A finding in a review body has no thread to reply on: the round answers it on the PR itself.
BODY_REPLY = ("A finding in a review body, with no thread, needs a reply on the PR: post one PR comment that links the "
              "review and says what you changed or why not. Post it even when the round changes nothing; a round "
              "that only replies reports done without a push.")


def log(key, tid, by="pr-rule", **record):
    watch.log_event(key, dict({"task": tid, "by": by}, **record))


def snapshot(pr):
    forge = forges.forge_for(pr)
    if forge is None:
        raise hsk.Fail("no forge adapter for %s" % pr)
    try:
        return forge.pr(pr)
    except forges.ForgeError as e:
        raise hsk.Fail("cannot read %s: %s" % (pr, e))


def repo_busy(tf, t):
    repo = tf.repo_abs(t.get("repo"))
    return any(o.get("status") == "running" and tf.repo_abs(o.get("repo")) == repo for o in tf.tasks())


def wait_gate(cfg, term, gate_file, sent_ts, session, tasks_path, tid):
    """The agent's gate report, the way `hsk wait` reads one: {event: gate_pass|gate_fail, text}, or the
    wait's own event (timeout, exited, silent, dialog). Capped by [gates.pr] timeout_minutes."""
    deadline = sent_ts + 60 * (cfg.get("gates", "pr", "timeout_minutes") or 120)

    def report():
        if not hsk.marker_since(hsk.submit_marker(gate_file), sent_ts):
            return None
        text = hsk.read_text(gate_file).strip()
        return {"event": "gate_pass" if text.startswith("gate: pass") else "gate_fail", "text": text}
    nudge = ("No gate report received. Run python3 \"$HSK\" finish %s %s --gate pass|fail with the reason on stdin, "
             "then end your turn." % (tasks_path, tid))
    return hsk.hcio.wait_report(term, deadline, 0, report, nudge, None, busy_key=session)


def gate_why(r):
    if r.get("event") in ("gate_pass", "gate_fail"):
        text = r.get("text") or ""
        for head in ("gate: pass", "gate: fail"):
            if text.startswith(head):
                text = text[len(head):]
        return text.strip() or r["event"]
    return r.get("event") or "no report"


def pr_rule(path, tid, cfg):
    """One fresh agent, one qualitative turn on an already-green PR, its result recorded. Returns the event.
    Synchronous: start, wait, collect. hsk tick runs the start and the collect on separate ticks."""
    r = pr_rule_start(path, tid, cfg)
    if r[0] == "event":
        return r[1]
    _, term, session, start_ts, res, info = r
    tf, t = hsk.load(path, tid)
    o = tf.obj(t)
    if res == "dialog":
        got = {"event": "dialog", "kind": info.get("kind"), "msg": info.get("msg")}
    else:
        got = wait_gate(cfg, term, gate_path(tf, t), start_ts, session, o["tasks"], tid)
    return pr_rule_collect(path, tid, got)


def gate_path(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), "%s-gate.md" % t.id)


def pr_rule_start(path, tid, cfg):
    """Start the pr.md agent: ("event", ev) when it does not run, else ("started", term, session, start_ts, res,
    info). The task is running with the agent's term; the sidecar holds stage pr_rule_running, the agent's term,
    the head SHA before the turn and the time the turn started."""
    ev = budget_gate(path, cfg)
    if ev:
        return ("event", dict(ev, task=tid))
    tf, t = hsk.load(path, tid)
    key = hsk.run_key(tf)
    pr = t.get("pr")
    if not pr:
        raise hsk.Fail("%s has no pr" % tid)
    if t.get("status") != "waiting":
        raise hsk.Fail("%s is %s, not waiting" % (tid, t.get("status")))
    code, rule = hsk.call_tasks(tasks.cmd_gate_rule, tf, tid, None)
    if not rule.get("path"):
        raise hsk.Fail("no pr gate rule for %s (%s)" % (tid, rule.get("missing") or "none found"))
    snap = snapshot(pr)
    branch = tf.branch_name(t)
    if snap.get("head_ref") != branch:
        # A watched or adopted PR: the kit pushes only to its own branch.
        hsk.tset(path, tid, status="blocked")
        why = "the PR is on %s, not the task's branch %s" % (snap.get("head_ref"), branch)
        log(key, tid, status="blocked", was="waiting", why="foreign_branch")
        return ("event", {"event": "blocked", "task": tid, "pr": pr, "why": why,
                          "say": "%s is on branch %s, not %s: the kit does not push to it. Handle its pr.md check "
                                 "yourself." % (pr, snap.get("head_ref"), branch)})
    w = watch.read_sidecar(tf, t)
    if repo_busy(tf, t):
        w["stage"] = "pr_rule"
        watch.write_sidecar(tf, t, w)
        return ("event", {"event": "repo_busy", "task": tid})

    try:
        hsk.call_tasks(tasks.cmd_branch, tf, tid, "")
    except tasks.Refused as e:
        hsk.tset(path, tid, status="blocked")
        return ("event", {"event": "blocked", "task": tid, "why": "git refused the branch: %s" % e})
    o = tf.obj(t)
    head_before = snap.get("head_sha")
    gate_file = gate_path(tf, t)
    for f in (gate_file, hsk.submit_marker(gate_file)):
        if os.path.exists(f):
            os.unlink(f)
    text = hsk.read_text(rule["path"]).replace("{pr}", pr).strip()
    message = PR_RULE_MESSAGE.format(pr=pr, rule=text, tasks=o["tasks"], tid=tid)
    tier, effort = t.get("tier") or o["worker_tier"], t.get("effort") or o["effort"]
    r = hsk.launch(path, tf, t, o, cfg, tier, effort, None, message)
    if r[0] == "event":
        # It did not start: launch blocked the task and restored the repo.
        return ("event", r[1])
    _, term, session, start, start_ts, res, info = r
    token = tier + (":" + effort if effort else "")
    hsk.tset(path, tid, status="running", attempts="+" + token, owner=hsk.owner(), term=term, tab="",
             started=start, session=session)
    w = watch.read_sidecar(tf, t)
    w.update(stage="pr_rule_running", term=term, pr_rule_head=head_before, pr_rule_since=start_ts, pr_rule_turn=0)
    w.pop("pr_rule_nudged", None)
    watch.write_sidecar(tf, t, w)
    log(key, tid, status="running", was="waiting", stage="pr_rule_running", term=term)
    return ("started", term, session, start_ts, res, info)


def pr_rule_poll(path, tid, cfg):
    """One look at a running pr.md agent, without waiting: its result (as wait_gate gives it), or None while it
    works. A silent turn end gets the one nudge, then counts as silent."""
    tf, t = hsk.load(path, tid)
    o = tf.obj(t)
    w = watch.read_sidecar(tf, t)
    term = t.get("term") or w.get("term")
    since = w.get("pr_rule_since") or 0
    gate_file = gate_path(tf, t)
    if hsk.marker_since(hsk.submit_marker(gate_file), since):
        text = hsk.read_text(gate_file).strip()
        return {"event": "gate_pass" if text.startswith("gate: pass") else "gate_fail", "text": text}
    live, s, kind, msg, turn = hsk.hcio.state(term)
    if not live:
        return {"event": "exited"}
    if s == "blocked":
        return {"event": "dialog", "kind": kind, "msg": msg}
    if time.time() >= since + 60 * (cfg.get("gates", "pr", "timeout_minutes") or 120):
        return {"event": "timeout"}
    if s in ("done", "idle") and turn > int(w.get("pr_rule_turn") or 0):
        if w.get("pr_rule_nudged"):
            return {"event": "silent", "turn": turn}
        w["pr_rule_turn"] = hsk.hcio.send(term, "No gate report received. Run python3 \"$HSK\" finish %s %s --gate "
                                                "pass|fail with the reason on stdin, then end your turn."
                                          % (o["tasks"], tid))
        w["pr_rule_nudged"] = True
        watch.write_sidecar(tf, t, w)
    return None


def pr_rule_running(tf, t):
    return watch.read_sidecar(tf, t).get("stage") == "pr_rule_running"


def pr_rule_collect(path, tid, got):
    """End the pr.md agent and record its result; keep the task's Herdr worktree until `merged`."""
    tf, t = hsk.load(path, tid)
    w = watch.read_sidecar(tf, t)
    term = t.get("term") or w.get("term")
    head_before = w.get("pr_rule_head")
    for k in ("term", "pr_rule_head", "pr_rule_since", "pr_rule_turn", "pr_rule_nudged"):
        w.pop(k, None)
    watch.write_sidecar(tf, t, w)
    if term:
        hsk.hcio.end(term)
    hsk.tset(path, tid, term="")
    if not tasks.task_worktree(tf, t):
        hsk.restore(path, tid)
    return settle(path, tid, got, head_before)


def settle(path, tid, got, head_before):
    """Record the turn's result on the task line, the sidecar and the ledger."""
    tf, t = hsk.load(path, tid)
    key = hsk.run_key(tf)
    pr = t.get("pr")
    try:
        snap = snapshot(pr)
    except hsk.Fail:
        snap = {}
    w = watch.read_sidecar(tf, t)
    recheck = w.pop("rule_recheck", None)
    n = len([a for a in (t.get("attempts") or "").split(">") if a])
    moved = bool(snap.get("head_sha")) and bool(head_before) and snap["head_sha"] != head_before

    def write_cost(result):
        hsk.cost(path, tid, result)
        w["cost_recorded_attempt"] = n

    if t.get("merged") or snap.get("state") == "MERGED":
        if t.get("status") != "done":
            hsk.tset(path, tid, status="done")
        log(key, tid, status="done", was=t.get("status"), why="merged_during_pr_rule")
        watch.write_sidecar(tf, t, w)
        return {"event": "merged", "task": tid}
    if got.get("event") == "gate_pass":
        write_cost("pass")
        hsk.tset(path, tid, status="done")
        w["stage"] = "done"
        w.pop("stage_event", None)
        watch.write_sidecar(tf, t, w)
        if moved:
            watch.mark_kit_push(tf, t)
        log(key, tid, status="done", was="running", stage="done", why="pr_rule_passed", sha=snap.get("head_sha"))
        return {"event": "checks_passed", "task": tid}
    why = gate_why(got)
    if moved:
        w["fix_rounds"] = int(w.get("fix_rounds") or 0) + 1
        w["stage"] = "checks"
        w.pop("stage_event", None)
        watch.write_sidecar(tf, t, w)
        watch.mark_kit_push(tf, t)
        hsk.tset(path, tid, status="waiting")
        log(key, tid, status="waiting", was="running", stage="checks", why="fix_pushed", sha=snap.get("head_sha"))
        return {"event": "fix_pushed", "task": tid}
    hsk.write_text(os.path.join(os.path.dirname(tf.handoff_path(t)), "%s-gate.tail.log" % tid), why + "\n")
    write_cost("fail")
    event = {"event": "pr_rule_failed", "task": tid, "why": why}
    w["stage"] = "fix_needed"
    w["stage_event"] = dict(event, pr=pr)
    watch.write_sidecar(tf, t, w)
    if recheck:
        # The re-check after a fix round that needed no push: the fix did not satisfy the rule.
        hsk.tset(path, tid, status="blocked")
        log(key, tid, status="blocked", was="running", stage="fix_needed", why="pr_rule_still_failed")
        return {"event": "blocked", "task": tid, "pr": pr, "why": why,
                "say": "%s's fix round %s changed %s without a push, and its pr.md rule still fails: %s"
                       % (tid, w.get("fix_rounds"), pr, why)}
    hsk.tset(path, tid, status="waiting")
    log(key, tid, status="waiting", was="running", stage="fix_needed", why="pr_rule_failed")
    return event


# hsk fix.

def attempt_count(t):
    return len([a for a in (t.get("attempts") or "").split(">") if a])


def write_cost(path, tid, w, result):
    """A cost line for the task's latest attempt, recorded in the sidecar so it is written once."""
    hsk.cost(path, tid, result)
    tf, t = hsk.load(path, tid)
    w["cost_recorded_attempt"] = attempt_count(t)


def ci_spec_for(ci_table, url):
    if not ci_table or not url:
        return None
    parsed = urllib.parse.urlsplit(url)
    host = (parsed.hostname or "").lower()
    netloc = (parsed.netloc or "").lower()
    for key, spec in ci_table.items():
        k = key.lower()
        if k and (k == host or k == netloc):
            return spec
    return None


def run_ci_log(cmd, cwd, values):
    """Run pr.toml's `[ci."<host>"] log` with shell-quoted placeholders (60s cap). Returns output text."""
    for k, v in values.items():
        cmd = cmd.replace("{%s}" % k, shlex.quote(str(v or "")))
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=WHEN_TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return "(ci log timed out after %ds)" % WHEN_TIMEOUT
    except OSError as e:
        return "(ci log failed: %s)" % e
    text = (p.stdout or "") + (("\n" + p.stderr) if p.returncode != 0 and p.stderr else "")
    text = text.strip()
    if p.returncode != 0 and not text:
        return "(ci log exited %d)" % p.returncode
    return text


def failed_tail(tf, t, forge, pr, event, ci_table=None, cwd=None):
    """Write the failed checks (names, URLs, GitHub Actions failed-job logs, and matching `[ci."<host>"]`
    hints and logs) to T<n>-gate.log, and its trimmed tail to T<n>-gate.tail.log. Returns (tail_path,
    ci_notes_for_message)."""
    handoffs = os.path.dirname(tf.handoff_path(t))
    log_path = os.path.join(handoffs, "%s-gate.log" % t.id)
    sha = event.get("sha") or ""
    lines = ["Failed checks on %s at %s:" % (pr, event.get("sha"))]
    runs = []
    notes = []
    seen_hints, seen_logs = set(), set()
    for c in event.get("failed") or []:
        name, url = c.get("name"), c.get("url")
        lines.append("- %s: %s" % (name, url or "no url"))
        run = forge.run_id(url)
        if run and run not in runs:
            runs.append(run)
        spec = ci_spec_for(ci_table, url)
        if not spec:
            continue
        vals = {"url": url or "", "name": name or "", "head_sha": sha}
        if spec.get("hint"):
            hint = spec["hint"]
            for k, v in vals.items():
                hint = hint.replace("{%s}" % k, v)
            hint_line = "CI hint (%s): %s" % (name or "check", hint)
            if hint_line not in seen_hints:
                seen_hints.add(hint_line)
                notes.append(hint_line)
                lines.append("  " + hint_line)
        if spec.get("log"):
            log_key = (spec["log"], url or "", name or "")
            if log_key not in seen_logs:
                seen_logs.add(log_key)
                text = run_ci_log(spec["log"], cwd, vals)
                lines += ["", "# ci log (%s)" % (name or url), text.rstrip("\n")]
                last_n = "\n".join(text.splitlines()[-CI_LOG_LINES:]).strip()
                if last_n:
                    notes.append("CI log (%s):\n%s" % (name or "check", last_n))
    for run in runs:
        try:
            text = forge.failed_log(run, pr)
        except forges.ForgeError as e:
            text = "(no log: %s)" % e
        lines += ["", "# gh run view %s --log-failed" % run, text.rstrip("\n")]
    hsk.write_text(log_path, "\n".join(lines) + "\n")
    return tasks.write_tail(log_path), notes


def feedback_tail(tf, t, pr, event):
    """Write unresolved review threads and bot CHANGES_REQUESTED bodies to T<n>-gate.log and T<n>-gate.tail.log,
    and return (tail_path, summary_text_for_message)."""
    handoffs = os.path.dirname(tf.handoff_path(t))
    log_path = os.path.join(handoffs, "%s-gate.log" % t.id)
    items = []
    for th in event.get("threads") or []:
        who = "%s (bot)" % (th.get("author") or "bot") if th.get("bot") else (th.get("author") or "reviewer")
        path = th.get("path") or "?"
        loc = "%s:%s" % (path, th["line"]) if th.get("line") is not None else path
        url = th.get("url") or "no url"
        body = (th.get("body") or "").strip()
        items.append("- %s at %s (%s): %s" % (who, loc, url, body))
    for rv in event.get("reviews") or []:
        who = rv.get("author") or "bot"
        url = " (%s)" % rv["url"] if rv.get("url") else ""
        body = (rv.get("body") or "").strip() or "(changes requested)"
        level = ", %s" % rv["bot_assessment"] if rv.get("bot_assessment") else ""
        items.append("- %s (review body, no thread%s)%s: %s" % (who, level, url, body))
    body_text = "\n".join(["Review feedback on %s at %s:" % (pr, event.get("sha"))] + items)
    hsk.write_text(log_path, body_text + "\n")
    tail = os.path.join(handoffs, "%s-gate.tail.log" % t.id)
    hsk.write_text(tail, body_text + "\n")
    return tail, "Review feedback:\n" + "\n".join(items)


def fix_instructions(tf, settings, toml_path, kind_ev, values):
    """Custom [fix] instructions from pr.toml (inline and file-based), with placeholders expanded."""
    table = (settings or {}).get("fix") or {}
    pairs = [("instructions", table.get("instructions")), ("instructions_file", table.get("instructions_file"))]
    if kind_ev == "feedback_found":
        pairs += [("feedback_instructions", table.get("feedback_instructions")),
                  ("feedback_instructions_file", table.get("feedback_instructions_file"))]
    elif kind_ev == "checks_failed":
        pairs += [("checks_instructions", table.get("checks_instructions")),
                  ("checks_instructions_file", table.get("checks_instructions_file"))]
    base_dir = os.path.dirname(toml_path) if toml_path else tf.dir
    blocks = []
    for key, val in pairs:
        if not val:
            continue
        if key.endswith("_file"):
            p = os.path.expanduser(val)
            if not os.path.isabs(p):
                p = os.path.join(base_dir, p)
            try:
                with open(p, encoding="utf-8") as f:
                    text = f.read()
            except OSError as e:
                raise hsk.Fail("cannot read [fix] %s %s: %s" % (key, p, e.strerror))
        else:
            text = val
        for k, v in values.items():
            text = text.replace("{%s}" % k, str(v or ""))
        if text.strip():
            blocks.append(text.strip())
    return blocks


def fresh_session(session):
    """The last session of `session`'s /clear chain, if its transcript was written in the last 5 minutes."""
    if not session:
        return None
    latest = tasks.session_chain(session)[-1]
    found = tasks.find_transcript(latest)
    try:
        if found and time.time() - os.path.getmtime(found) < RESUME_FRESH_SECONDS:
            return latest
    except OSError:
        pass
    return None


def fix(path, tid, cfg, yes=False, note=None, request=None):
    """One fix round on a pushed PR whose checks or pr.md turn failed, or a person-requested change to an
    open PR (`request`, verbatim). `note`: the person's words for a fix round, passed in unedited. Returns
    the event."""
    if request is not None:
        if not request.strip():
            raise hsk.Fail("--request cannot be empty")
        if note:
            raise hsk.Fail("give --request or --note, not both")
    ev = budget_gate(path, cfg)
    if ev:
        return dict(ev, task=tid)
    tf, t = hsk.load(path, tid)
    key = hsk.run_key(tf)
    pr = t.get("pr")
    if not pr:
        raise hsk.Fail("%s has no pr" % tid)
    if t.get("merged"):
        raise hsk.Fail("%s's PR %s is already merged; add a new task with tasks.py add instead" % (tid, pr))
    status = t.get("status")
    if status not in ("waiting", "blocked", "done"):
        raise hsk.Fail("%s is %s, not waiting, blocked or done" % (tid, status))
    forge = forges.forge_for(pr)
    snap = snapshot(pr)
    if request is not None:
        if snap.get("state") == "MERGED":
            raise hsk.Fail("%s's PR %s is already merged; add a new task with tasks.py add instead" % (tid, pr))
        if snap.get("state") != "OPEN":
            raise hsk.Fail("%s's PR %s is %s, not OPEN" % (tid, pr, snap.get("state") or "unknown"))
    branch = tf.branch_name(t)
    if snap.get("head_ref") != branch:
        # A watched or adopted PR: the kit pushes only to its own branch, never to a new one.
        hsk.tset(path, tid, status="blocked")
        log(key, tid, by="fix", status="blocked", was=status, why="foreign_branch")
        return {"event": "blocked", "task": tid, "pr": pr,
                "why": "the PR is on %s, not the task's branch %s" % (snap.get("head_ref"), branch),
                "say": "%s is on branch %s, not %s: the kit does not push to it. Fix it yourself."
                       % (pr, snap.get("head_ref"), branch)}
    settings, _, toml_path = tasks.pr_toml(tf, t)
    w = watch.read_sidecar(tf, t)
    if (request is None and not yes and settings["checks"]["on_fail"] == "ask"
            and (w.get("stage_event") or {}).get("event") != "pr_rule_failed"):
        raise hsk.Fail('pr.toml says ask before a fix round (on_fail = "ask"); run hsk fix %s --yes only on the '
                       "person's yes" % tid)
    if not yes and watch.push_guarded(snap, forge, pr, settings["approval"]):
        raise hsk.Fail("%s is approved and a push clears the approval; run hsk fix %s --yes only on the person's yes"
                       % (pr, tid))
    event = w.get("stage_event") or {}
    repo_abs = tf.repo_abs(t.get("repo")) or tf.dir
    repo_cwd = repo_abs if os.path.isdir(repo_abs) else tf.dir
    sha = snap.get("head_sha") or "" if request is not None else (event.get("sha") or snap.get("head_sha") or "")
    custom_blocks = fix_instructions(tf, settings, toml_path,
                                     "person_request" if request is not None else event.get("event"), {
        "pr": pr, "head_sha": sha, "branch": branch, "task": tid, "repo": repo_abs, "tasks_file": tf.path})
    rounds = int(w.get("fix_rounds") or 0)
    allowed = watch.fix_cap(settings, w)
    if request is None and rounds >= allowed and not yes:
        hsk.tset(path, tid, status="blocked")
        log(key, tid, by="fix", status="blocked", was=status, why="fix_round_cap", rounds=rounds)
        return {"event": "blocked", "task": tid, "pr": pr, "why": "fix_round_cap",
                "say": "%s used its %d fix rounds on %s. On the person's yes, hsk fix %s --yes grants one more."
                       % (tid, allowed, pr, tid)}
    if repo_busy(tf, t):
        # Checked before a --yes is spent, so a retry later does not grant a second round.
        if request is None:
            w["stage"] = "fix_needed"
            watch.write_sidecar(tf, t, w)
        return {"event": "repo_busy", "task": tid}
    prev_stage, prev_stage_event = w.get("stage"), w.get("stage_event")
    prev_extra = int(w.get("extra_fix_rounds") or 0)
    prev_req = int(w.get("request_rounds") or 0)
    grant_extra = request is not None or rounds >= allowed
    if grant_extra:
        allowed += 1
    if status in ("blocked", "done"):
        hsk.tset(path, tid, status="waiting")
        tf, t = hsk.load(path, tid)

    handoffs = os.path.dirname(tf.handoff_path(t))
    tail = os.path.join(handoffs, "%s-gate.tail.log" % tid)
    details = ""
    rules = ("Fix the cause, then commit and push to %s only, the PR's own branch. Never comment on, review or merge "
             "the PR, and never force-push." % branch)
    if request is not None:
        if attempt_count(t) > 0 and w.get("cost_recorded_attempt") != attempt_count(t):
            write_cost(path, tid, w, "pass")
        rules = ("Make the requested changes, then commit and push to %s only, the PR's own branch. Never comment on, "
                 "review or merge the PR, and never force-push." % branch)
    elif event.get("event") == "checks_failed":
        new_tail, ci_notes = failed_tail(tf, t, forge, pr, event, settings.get("ci"), repo_cwd)
        tail = new_tail or tail
        if ci_notes:
            details = "\n" + "\n".join(ci_notes)
        if w.get("cost_recorded_attempt") != attempt_count(t) and w.get("fail_cost_sha") != event.get("sha"):
            write_cost(path, tid, w, "fail")
            w["fail_cost_sha"] = event.get("sha")
        what = "its checks failed (%s)" % ", ".join(c.get("name") or "?" for c in event.get("failed") or [])
    elif event.get("event") == "feedback_found":
        tail, fb_text = feedback_tail(tf, t, pr, event)
        details = "\n" + fb_text
        if w.get("cost_recorded_attempt") != attempt_count(t) and w.get("fail_cost_sha") != event.get("sha"):
            write_cost(path, tid, w, "fail")
            w["fail_cost_sha"] = event.get("sha")
        nt, nr = len(event.get("threads") or []), len(event.get("reviews") or [])
        parts = []
        if nt:
            parts.append("%d review thread%s" % (nt, "" if nt == 1 else "s"))
        if nr:
            parts.append("%d review%s requesting changes" % (nr, "" if nr == 1 else "s"))
        what = "review feedback (%s)" % (" and ".join(parts) or "comments")
        bots = settings["approval"]["bots"]
        body = (" " + BODY_REPLY) if nr else ""
        if bots:
            rules = ("Address the review feedback, then commit and push to %s only, the PR's own branch. You may "
                     "reply to a review thread. You may resolve a thread only when its author is a listed bot (%s), "
                     "and only after pushing the fix. Never resolve a human's thread.%s Never review or merge the PR, "
                     "and never force-push." % (branch, ", ".join(bots), body))
        else:
            rules = ("Address the review feedback, then commit and push to %s only, the PR's own branch. You may "
                     "reply to a review thread. Never resolve a human's thread (do not resolve any thread on this "
                     "round).%s Never review or merge the PR, and never force-push." % (branch, body))
    elif event.get("event") == "pr_rule_failed":
        what = "its pr.md rule failed (%s)" % event.get("why")
    else:
        what = "it needs a fix"
    try:
        hsk.call_tasks(tasks.cmd_branch, tf, tid, "")
    except tasks.Refused as e:
        watch.write_sidecar(tf, t, w)
        hsk.tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "git refused the branch: %s" % e}
    if grant_extra:
        w["extra_fix_rounds"] = prev_extra + 1
    w["fix_rounds"] = rounds + 1
    w["stage"] = "fixing"
    if request is not None:
        w["request_rounds"] = prev_req + 1
        w["stage_event"] = {"event": "person_request", "task": tid, "pr": pr, "sha": sha}
        if snap.get("head_sha"):
            w["head_sha"] = snap.get("head_sha")
    else:
        w.setdefault("head_sha", snap.get("head_sha"))
    watch.write_sidecar(tf, t, w)

    tf, t = hsk.load(path, tid)
    o = tf.obj(t)
    custom = ("\n" + "\n".join(custom_blocks)) if custom_blocks else ""
    if request is not None:
        message = REQUEST_MESSAGE.format(kit=hsk.KIT, round=rounds + 1, pr=pr, brief=o["brief"],
                                         handoff=o["handoff"] if o["handoff_exists"] else "none",
                                         request=request, rules=rules, tasks=o["tasks"], tid=tid,
                                         me=hsk.owner(), custom=custom)
    else:
        note_text = ("\nThe person's note for this round, word for word:\n" + note) if note else ""
        message = FIX_MESSAGE.format(kit=hsk.KIT, round=rounds + 1, allowed=allowed, pr=pr, what=what, brief=o["brief"],
                                     handoff=o["handoff"] if o["handoff_exists"] else "none",
                                     tail=tail if os.path.exists(tail) else "none", details=details, rules=rules,
                                     tasks=o["tasks"], tid=tid, me=hsk.owner(), custom=custom,
                                     note=note_text)
    tier, effort = t.get("tier") or o["worker_tier"], t.get("effort") or o["effort"]
    advisor = o.get("attempt_advisor") or o["advisor"]
    resume = fresh_session(t.get("session"))
    extra = {"task": tid, "pr": pr, "fix_round": rounds + 1}
    if request is not None:
        extra["request"] = True
    r = ("no-start", None)
    if resume:
        r = hsk.launch(path, tf, t, o, cfg, tier, effort, advisor, message, resume=resume,
                       code_mode=hsk.session_code_mode(key, t.get("session")))
        extra["resumed"] = resume
    if r[0] == "no-start":
        extra.pop("resumed", None)
        r = hsk.launch(path, tf, t, o, cfg, tier, effort, advisor, message)
    if r[0] == "event":
        # It did not start: launch blocked the task and restored the repo.
        w = watch.read_sidecar(tf, t)
        w["stage"] = prev_stage if request is not None and prev_stage else "fix_needed"
        if request is not None:
            w["fix_rounds"] = rounds
            w["extra_fix_rounds"] = prev_extra
            if prev_req:
                w["request_rounds"] = prev_req
            else:
                w.pop("request_rounds", None)
            if prev_stage_event is not None:
                w["stage_event"] = prev_stage_event
            else:
                w.pop("stage_event", None)
        watch.write_sidecar(tf, t, w)
        return r[1]
    _, term, session, start, start_ts, res, info = r
    token = tier + (":" + effort if effort else "")
    hsk.tset(path, tid, status="running", attempts="+" + token, owner=hsk.owner(), term=term, tab="",
             started=start, session=session, triage="")
    hsk.save_wait(tf, t, kind="report", turn=0, since_ts=start_ts)
    log(key, tid, by="fix", status="running", was=status, stage="fixing", term=term, round=rounds + 1,
        **({"note": True} if note else {}), **({"request": True} if request is not None else {}))
    return hsk.started_event(term, token, branch, session, res, info, **extra)


def fixing(tf, t):
    return watch.read_sidecar(tf, t).get("stage") == "fixing"


# hsk merge.

WHEN_TIMEOUT = 60
NOT_MERGEABLE_STAGES = ("queued", "fix_needed", "fixing", "pr_rule", "pr_rule_running", "merged")


def refuse(key, tid, why, msg, **record):
    """Log a refused merge, then exit 1 with its reason."""
    log(key, tid, by="merge", event="merge_refused", why=why, **record)
    raise hsk.Fail(msg)


def green_sha(w):
    """The head SHA hsk watch saw green: the one it sent `ready` for, or its head once checks passed."""
    if w.get("ready_notified_sha"):
        return w["ready_notified_sha"]
    return w.get("head_sha") if w.get("stage") == "done" else None


def run_when(cmd, cwd, values):
    """pr.toml's `[merge] when`, its placeholders shell-quoted, in the task's repo, capped at 60 seconds.
    Returns None when it exits 0, else a one-line reason."""
    for k, v in values.items():
        cmd = cmd.replace("{%s}" % k, shlex.quote(v or ""))
    try:
        p = subprocess.run(cmd, shell=True, cwd=cwd, capture_output=True, text=True, timeout=WHEN_TIMEOUT)
    except subprocess.TimeoutExpired:
        return "timed out after %ds" % WHEN_TIMEOUT
    except OSError as e:
        return str(e)
    if p.returncode == 0:
        return None
    tail = (p.stderr or p.stdout or "").strip().splitlines()
    return "exit %d%s" % (p.returncode, (": " + tail[-1][:200]) if tail else "")


def merge(path, tid, yes=False):
    """The only way the kit merges a PR: policy first, then every check again on the forge right before
    the merge, then an enqueue (merge-queue branch) or a merge on the exact head SHA. Never --admin, never
    --auto. Returns the event; a refusal raises hsk.Fail (exit 1) after logging it."""
    tf, t = hsk.load(path, tid)
    key = hsk.run_key(tf)
    pr = t.get("pr")
    if not pr:
        raise hsk.Fail("%s has no pr" % tid)
    settings = tasks.pr_toml(tf, t)[0]
    policy = tasks.merge_settings(tf, t)[0]
    if policy == "never":
        refuse(key, tid, "policy_never", "%s's effective merge policy is never: the kit does not merge %s; the "
               "person merges it" % (tid, pr), policy=policy)
    if policy == "ask" and not yes:
        refuse(key, tid, "ask_without_yes", "%s's effective merge policy is ask: the person must say yes, then run "
               "hsk merge %s --yes" % (tid, tid), policy=policy)
    if t.get("merged"):
        refuse(key, tid, "already_merged", "%s is already merged" % pr)
    if t.get("status") != "done":
        refuse(key, tid, "not_done", "%s is %s, not done" % (tid, t.get("status")))
    w = watch.read_sidecar(tf, t)
    green = green_sha(w)
    if not green:
        refuse(key, tid, "not_green", "hsk watch has not seen %s green and ready; run hsk watch first" % pr)
    if w.get("stage") in NOT_MERGEABLE_STAGES:
        why = "already in the merge queue" if w["stage"] == "queued" else "its watch stage is %s" % w["stage"]
        refuse(key, tid, "stage_" + w["stage"], "%s: %s" % (pr, why))
    forge = forges.forge_for(pr)
    if forge is None:
        refuse(key, tid, "no_forge", "no forge adapter for %s" % pr)
    try:
        snap = forge.pr(pr)
    except forges.ForgeError as e:
        refuse(key, tid, "forge_error", "cannot read %s: %s" % (pr, e))
    sha = snap.get("head_sha")
    if snap.get("state") != "OPEN":
        refuse(key, tid, "not_open", "%s is %s, not OPEN" % (pr, snap.get("state")), sha=sha)
    if not sha or sha != green or sha != w.get("head_sha"):
        refuse(key, tid, "head_moved", "%s's head is %s, not the green head %s hsk watch saw"
               % (pr, (sha or "?")[:7], green[:7]), sha=sha, green_sha=green)
    ev = watch.evaluate(snap.get("contexts"), settings["checks"]["require"])
    if ev["result"] != "passed":
        what = ", ".join(c.get("name") or "?" for c in ev["failed"]) if ev["failed"] else ev["result"]
        refuse(key, tid, "checks_not_green", "%s's checks are not green on %s (%s)" % (pr, sha[:7], what), sha=sha)
    if not watch.approval_satisfied(snap, settings["approval"]):
        refuse(key, tid, "not_approved", "%s is not approved (review decision %s)"
               % (pr, snap.get("review_decision") or "none"), sha=sha)
    if snap.get("queue"):
        refuse(key, tid, "already_queued", "%s is already in the merge queue" % pr, sha=sha)
    when = settings["merge"]["when"]
    if when:
        repo = tf.repo_abs(t.get("repo"))
        why = run_when(when, repo, {"pr": pr, "head_sha": sha, "task": tid, "repo": repo})
        if why:
            refuse(key, tid, "when_failed", "[merge] when refused the merge of %s: %s" % (pr, why), sha=sha)

    method = settings["merge"]["method"]
    if snap.get("queue_enabled") is True or method == "queue":
        try:
            entry = forge.enqueue(snap.get("id"))
        except forges.ForgeError as e:
            log(key, tid, by="merge", event="enqueue_failed", sha=sha, why=str(e))
            raise hsk.Fail("cannot enqueue %s: %s" % (pr, e))
        w = watch.read_sidecar(tf, t)
        w["stage"] = "queued"
        w.pop("stage_event", None)
        watch.write_sidecar(tf, t, w)
        log(key, tid, by="merge", event="enqueued", stage="queued", sha=sha, policy=policy,
            position=(entry or {}).get("position"))
        return {"event": "enqueued", "task": tid, "pr": pr, "sha": sha}
    delete_branch = bool(settings["merge"]["delete_branch"])
    try:
        forge.merge(pr, method, sha, delete_branch)
    except forges.ForgeError as e:
        log(key, tid, by="merge", event="merge_failed", sha=sha, method=method, why=str(e))
        raise hsk.Fail("cannot merge %s: %s" % (pr, e))
    log(key, tid, by="merge", event="merge_requested", sha=sha, method=method, policy=policy,
        delete_branch=delete_branch)
    return {"event": "merge_requested", "task": tid, "pr": pr}


def end_fix_agent(path, tid):
    tf, t = hsk.load(path, tid)
    if t.get("term"):
        hsk.hcio.end(t.get("term"))
    hsk.tset(path, tid, term="")
    if not tasks.task_worktree(tf, t):
        return hsk.restore(path, tid)
    return {"restored": None}


def settle_fix(path, tid):
    """After a fix round reported done: end the agent, and hand the PR's new head back to hsk watch."""
    rr = end_fix_agent(path, tid)
    tf, t = hsk.load(path, tid)
    key = hsk.run_key(tf)
    pr = t.get("pr")
    w = watch.read_sidecar(tf, t)
    try:
        head = snapshot(pr).get("head_sha")
    except hsk.Fail:
        head = None
    # An answer round compares with the head when the answer went in; a fix round with the watched head.
    base = (w.get("answer_round") or {}).get("head") or w.get("head_sha")
    if head and base and head != base:
        prev = w.get("stage_event") or {}
        if prev.get("event") == "feedback_found":
            listed_bots = {watch.login_key(b) for b in tasks.pr_toml(tf, t)[0]["approval"]["bots"]}
            for th in prev.get("threads") or []:
                if not th.get("bot") and watch.login_key(th.get("author")) not in listed_bots:
                    watch.apply_mark(w, {"handled_comments": watch.thread_key(th)})
        w.update(stage="checks", head_seen_at=hsk.stamp())
        for k in ("stage_event", "bot_seen_at", "bot_seen_sha", "bot_timeout_sha", "answer_round"):
            w.pop(k, None)
        watch.write_sidecar(tf, t, w)
        watch.mark_kit_push(tf, t)
        hsk.tset(path, tid, status="waiting")
        log(key, tid, by="fix", status="waiting", was="running", stage="checks", why="fix_pushed", sha=head)
        return {"event": "waiting", "task": tid, "pr": pr, "why": "fix pushed; hsk watch follows its checks",
                "sha": head, "restored": rr.get("restored")}
    prev = w.get("stage_event") or {}
    if prev.get("event") == "pr_rule_failed" and head and head == w.get("head_sha"):
        # A pr.md failure can be fixed without a commit (the PR's description, say): the rule itself decides,
        # re-run on the PR as it is now. Pass: done, and the watch goes on; fail: blocked with its reason.
        code, rule = hsk.call_tasks(tasks.cmd_gate_rule, tf, tid, None)
        path_rule = rule.get("path")
        if path_rule:
            w.update(stage="pr_rule", rule_recheck=True,
                     stage_event={"event": "pr_rule_ready", "task": tid, "pr": pr, "rule": path_rule})
            watch.write_sidecar(tf, t, w)
            hsk.tset(path, tid, status="waiting")
            log(key, tid, by="fix", status="waiting", was="running", stage="pr_rule", why="pr_rule_recheck",
                sha=head)
            return {"event": "waiting", "task": tid, "pr": pr, "sha": head,
                    "why": "the fix round pushed nothing; hsk watch re-runs the pr.md rule on the PR as it is now",
                    "restored": rr.get("restored")}
    if head and head == base and (prev.get("event") == "feedback_found" or w.get("answer_round")):
        return settle_reply(path, tid, tf, t, w, head, rr)
    if prev.get("event") == "person_request":
        w.pop("stage_event", None)
    w["stage"] = "fix_needed"
    write_cost(path, tid, w, "fail")
    watch.write_sidecar(tf, t, w)
    hsk.tset(path, tid, status="blocked")
    log(key, tid, by="fix", status="blocked", was="running", why="fix_pushed_nothing")
    return {"event": "blocked", "task": tid, "pr": pr, "why": "the fix round pushed nothing",
            "say": "%s's fix round %s reported done but pushed nothing to %s." % (tid, w.get("fix_rounds"), pr),
            "restored": rr.get("restored")}


def settle_reply(path, tid, tf, t, w, head, rr):
    """A round that reported done without a push, after review feedback or the person's answer: it replied
    on the PR. Review feedback it answered is marked handled (a human's thread still waits for its author to
    resolve it) and the watch goes on from the same head; an answer round puts the PR back where it was."""
    key, pr = hsk.run_key(tf), t.get("pr")
    prev = w.get("stage_event") or {}
    answer = w.pop("answer_round", None)
    if prev.get("event") == "feedback_found":
        watch.apply_mark(w, {"handled_reviews": [watch.review_key(rv) for rv in prev.get("reviews") or []],
                             "handled_comments": [watch.thread_key(th) for th in prev.get("threads") or []]})
        w.update(stage="checks", head_seen_at=hsk.stamp())
        w.pop("stage_event", None)
        status, why = "waiting", "fix_replied"
    else:
        w["stage"] = answer.get("stage") or "checks"
        status, why = answer.get("status") or "waiting", "answer_replied"
    watch.write_sidecar(tf, t, w)
    hsk.tset(path, tid, status=status)
    log(key, tid, by="fix", status=status, was="running", stage=w["stage"], why=why, sha=head)
    return {"event": "waiting" if status == "waiting" else status, "task": tid, "pr": pr, "sha": head,
            "why": "the round replied on the PR without a push; hsk watch goes on from the same head",
            "restored": rr.get("restored")}


def fix_failed(path, tid, reason, result):
    """A fix round that exited, went silent or timed out: never the pre-push ladder (no triage, no
    escalation, no tasks reset on a pushed branch). The task blocks for the person."""
    rr = end_fix_agent(path, tid)
    tf, t = hsk.load(path, tid)
    w = watch.read_sidecar(tf, t)
    answer = w.pop("answer_round", None)
    if answer:
        # The person's answer, resumed on the saved session, ended without a report: no fix round was spent.
        w["stage"] = answer.get("stage") or "checks"
        watch.write_sidecar(tf, t, w)
        hsk.tset(path, tid, status="blocked")
        log(hsk.run_key(tf), tid, by="answer", status="blocked", was="running", why="answer_" + reason)
        return {"event": "blocked", "task": tid, "pr": t.get("pr"), "why": "the answered agent ended: %s" % reason,
                "say": "%s's agent, resumed with the person's answer, ended (%s) without a report." % (tid, reason),
                "restored": rr.get("restored")}
    if (w.get("stage_event") or {}).get("event") == "person_request":
        w.pop("stage_event", None)
    write_cost(path, tid, w, result)
    w["stage"] = "fix_needed"
    watch.write_sidecar(tf, t, w)
    hsk.tset(path, tid, status="blocked")
    log(hsk.run_key(tf), tid, by="fix", status="blocked", was="running", why="fix_round_" + reason)
    n = w.get("fix_rounds")
    return {"event": "blocked", "task": tid, "pr": t.get("pr"), "why": "fix round %s ended: %s" % (n, reason),
            "say": "%s's fix round %s on %s ended (%s) without a report." % (tid, n, t.get("pr"), reason),
            "restored": rr.get("restored")}


# The run's dollar cap and idle clock ([run] in config.toml; runs/<key>/drive.json).

# The run phase's agents: only their spend counts against [run] max_run_dollars. The spec, idea, planner,
# spec and plan reviews and the coordinator's own session, before or during the run, never do.
RUN_AGENT_ROLES = ("worker", "triage", "code-review", "worker-agent")


def run_spend(tf, cfg):
    """Dollars the run phase's agents have spent: their priced sessions, plus each running task's live
    status-line cost beyond what its priced worker sessions hold."""
    key = hsk.run_key(tf)
    res, lines = ledger.run_cost(key, cfg.billing())
    spent = sum(r["dollars"] for r in res["roles"]
                if r.get("role") in RUN_AGENT_ROLES and isinstance(r.get("dollars"), (int, float)))
    dollars, seen = tasks.ledger_dollars(tf)
    for t in tf.tasks():
        if t.get("status") != "running":
            continue
        live, _ = tasks.live_cost(tf, t, dollars, seen)
        held = sum(ln["dollars"] for ln in lines if ln.get("role") == "worker" and ln.get("task") == t.id
                   and isinstance(ln.get("dollars"), (int, float)))
        if isinstance(live, (int, float)) and live > held:
            spent += live - held
    return round(spent, 4)


def run_cap(key, cfg):
    """The effective cap: [run] max_run_dollars plus drive.json's extra_budget_dollars; None when off."""
    base = cfg.run("max_run_dollars")
    if not base:
        return None
    extra = ledger.read_drive(key).get("extra_budget_dollars") or 0
    return round(base + (extra if isinstance(extra, (int, float)) else 0), 4)


def over_cap(path, cfg):
    """(spent, cap) when the run phase's spend is at or above the effective cap, else None."""
    tf = load_run(path)
    cap = run_cap(hsk.run_key(tf), cfg)
    if cap is None:
        return None
    spent = run_spend(tf, cfg)
    return (spent, cap) if spent >= cap else None


def budget_gate(path, cfg):
    """Checked before every launch and during waits: on a breach of the run's dollar cap, stop the run (end its
    agents, block the running tasks, restore their branches, pause), write the inbox and return the
    budget_cap event; else None."""
    hit = over_cap(path, cfg)
    if not hit:
        return None
    spent, cap = hit
    tf = load_run(path)
    key = hsk.run_key(tf)
    res = stop(path, by="budget_cap")
    drive = ledger.read_drive(key)
    blocked = list(drive.get("budget_blocked") or [])
    blocked += [tid for tid in res["blocked"] if tid not in blocked]
    ledger.write_drive(key, budget_blocked=blocked)
    log(key, None, by="budget_cap", event="budget_blocked", blocked=blocked)
    say = ("The run's agents have spent $%.2f of its $%.2f cap ([run] max_run_dollars): the run is paused. On "
           "the person's yes, hsk resume %s --add-budget <dollars>." % (spent, cap, path))
    log(key, None, by="budget_cap", event="budget_cap", spent=spent, cap=cap, blocked=res["blocked"])
    inbox_write(key, "budget_cap", None, "budget_cap", say)
    ev = {"event": "budget_cap", "spent": spent, "cap": cap, "say": say}
    for k in ("ended", "blocked", "restored", "not_restored"):
        if res.get(k):
            ev[k] = res[k]
    return ev


def task_over_budget(path, tid, cfg, ev):
    """[run] stop_task_over_budget: at 3x its brief's budget, end the task's worker and block it."""
    if not cfg.run("stop_task_over_budget"):
        return ev
    tf, t = hsk.load(path, tid)
    term = t.get("term")
    if term and hsk.hcio.alive(term):
        hsk.hcio.end(term)
    hsk.tset(path, tid, status="blocked", term="", owner="", started="")
    log(hsk.run_key(tf), tid, by="budget", status="blocked", was=t.get("status"), why="over_budget")
    ev = dict(ev, status="blocked", stopped=True)
    if not t.get("pr") or not tasks.task_worktree(tf, t):
        ev.update(hsk.restore(path, tid))
    else:
        ev["restored"] = None
    ev["say"] += "; its worker was ended and the task blocked ([run] stop_task_over_budget)"
    return ev


def fingerprint(tf):
    """What idle counts as a change: each task's segments, a live worker's turn, the watcher's PR snapshot and
    merge-commit rollup keys."""
    import hashlib
    parts = []
    for t in tf.tasks():
        w = watch.read_sidecar(tf, t)
        turn = None
        if t.get("status") == "running" and t.get("term"):
            turn = hsk.hcio.state(t.get("term"))[4]
        parts.append([t.id, list(t.segments), w.get("snap_key"), w.get("threads_key"), w.get("main_ci_key"), turn])
    return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()


def track_change(tf):
    """Compare the run with drive.json's fingerprint; a change (or none yet) restarts the idle clock. Returns
    drive.json."""
    key = hsk.run_key(tf)
    fp = fingerprint(tf)
    d = ledger.read_drive(key)
    if d.get("fingerprint") != fp or not isinstance(d.get("last_change_ts"), (int, float)):
        d = ledger.write_drive(key, fingerprint=fp, last_change_ts=time.time(), idle=None)
    return d


def idle_for(d, cfg):
    """Seconds without a change when that reaches [run] idle_hours (0: never), else None."""
    hours = cfg.run("idle_hours")
    ts = d.get("last_change_ts")
    if not hours or not isinstance(ts, (int, float)):
        return None
    gone = time.time() - ts
    return gone if gone >= hours * 3600 else None


# hsk tick.

# Stops that need the person: tick writes them to the run's inbox.
PERSON_EVENTS = ("blocked", "dialog", "trust", "ask", "closed", "head_moved", "conflict", "main_failed", "no_checks",
                 "bot_timeout", "dequeued", "pr_stopped", "budget_cap", "over_budget", "merge_refused", "error",
                 "idle")
# Watcher events whose record is the whole step.
RECORD_ONLY = ("main_passed", "merged", "checks_passed")
# Watcher events the coordinator tells the person (their `say` line) without stopping the run.
NOTICES = ("bot_assessed", "awaiting_approval", "on_ready_failed")


def inbox_write(key, event, tid, kind, say):
    entry = {"event": event, "task": tid, "kind": kind, "say": say, "time": hsk.stamp()}
    hsk.write_text(tasks.inbox_path(key), json.dumps(entry, ensure_ascii=False, separators=(",", ":")))
    return entry


def inbox_clear(key, tid=None):
    """Remove the inbox entry (only task tid's, when given): the person answered it."""
    path = tasks.inbox_path(key)
    d = tasks.read_json(path)
    if d is not None and (tid is None or d.get("task") == tid):
        try:
            os.unlink(path)
        except OSError:
            pass


def tick(path, cfg):
    """One step of the run under plans/.<prefix>.tick.lock. Returns the line to print."""
    tf = tasks.TasksFile(path)
    if tf.errors:
        raise hsk.Fail("%s has grammar errors; run tasks.py lint" % path)
    ledger.record_run(tf)
    with open(os.path.join(tf.dir, ".%s.tick.lock" % tf.prefix), "a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"state": "busy"}
        if os.path.exists(pause_path(tf)):
            return {"state": "paused"}
        tk = Tick(path, cfg)
        ev = budget_gate(path, cfg)
        if ev:
            return tk.record("budget_cap", None, ev, None)
        d = track_change(tf)
        if d.get("idle"):
            return {"state": "idle", "stopped": True}
        gone = idle_for(d, cfg)
        if gone is not None:
            ledger.write_drive(tk.key, idle=True)
            say = ("Nothing in the run has changed for %.0f hours ([run] idle_hours): tick stopped watching it. "
                   "hsk resume %s starts it again." % (gone / 3600, path))
            return tk.record("idle", None, {"event": "idle", "say": say}, None)
        line = tk.step()
        track_change(load_run(path))
        return line


class Tick:
    def __init__(self, path, cfg):
        self.path, self.cfg = path, cfg
        self.tf = tasks.TasksFile(path)
        self.key = hsk.run_key(self.tf)

    # Looking.

    def worker_seen(self, t):
        """What a running task's agent shows on one look: ("done"|"blocked"|"exited", None), ("dialog", (kind,
        msg)), ("pr_rule", got) for a finished pr.md turn, or None while it works."""
        tf = self.tf
        if pr_rule_running(tf, t):
            got = pr_rule_poll(self.path, t.id, self.cfg)
            return ("pr_rule", got) if got else None
        term = t.get("term")
        if not term:
            return None
        w = hsk.read_wait(tf, t)
        started = tasks.parse_time(t.get("started"))
        since = w.get("since_ts") or (started.timestamp() if started else None)
        m = hsk.marker_since(hsk.report_marker(tf, t), since)
        if m:
            return ("blocked" if m.get("status") == "blocked" else "done", None)
        live, s, kind, msg, _ = hsk.hcio.state(term)
        if not live:
            return ("exited", None)
        if s == "blocked":
            inbox = tasks.read_inbox(tf) or {}
            if (inbox.get("event"), inbox.get("task")) == ("dialog", t.id):
                return None  # already in the inbox
            return ("dialog", (kind, msg))
        return None

    def poll_prs(self):
        """One `hsk watch --once`: the event to act on (marked as delivered), or None."""
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            watch.Watch(self.path, self.cfg).run(once=True)
        lines = buf.getvalue().strip().splitlines()
        ev = json.loads(lines[-1]) if lines else {}
        return None if ev.get("event") in (None, "none", "pending") else ev

    def requeue(self, ev):
        """An event polled but not acted on this step: first in its task's pending_events (its mark is already
        set), so the next tick acts on it first."""
        tf = tasks.TasksFile(self.path)
        t = tf.task(ev["task"])
        w = watch.read_sidecar(tf, t)
        w["pending_events"] = [{"event": ev, "mark": {}}] + list(w.get("pending_events") or [])
        watch.write_sidecar(tf, t, w)

    # Acting.

    def on_worker(self, t, what, info):
        path, tid = self.path, t.id
        if what == "pr_rule":
            return "pr_rule_collect", pr_rule_collect(path, tid, info)
        if what == "done":
            return "settle", hsk.settle(path, tid, self.cfg)
        if what == "blocked":
            ev = hsk.blocked(path, tid, hsk.read_text(self.tf.handoff_path(t)).strip())
            ev.setdefault("say", "%s's worker is blocked: read its handoff, then hsk answer %s %s" % (tid, path, tid))
            return "blocked", ev
        if what == "dialog":
            kind, msg = info
            if kind != "permission":
                hsk.tset(path, tid, status="blocked")
            return "dialog", {"event": "dialog", "task": tid, "kind": kind, "msg": msg,
                              "say": "%s's agent %s sits in a %s dialog: %s" % (tid, t.get("term"), kind or "?",
                                                                               msg or "")}
        if fixing(self.tf, t):
            return "fix_failed", fix_failed(path, tid, "exited", "exit")
        return "triage", hsk.triage(path, tid, self.cfg, "exit")

    def on_pr_event(self, ev):
        name, tid = ev.get("event"), ev.get("task")
        path = self.path
        if name == "pr_rule_ready":
            r = pr_rule_start(path, tid, self.cfg)
            if r[0] == "event":
                return "pr_rule_start", r[1]
            return "pr_rule_start", {"event": "started", "task": tid, "term": r[1], "session": r[2]}
        if name in ("checks_failed", "pr_rule_failed", "feedback_found"):
            tf, t = hsk.load(path, tid)
            if tasks.pr_toml(tf, t)[0]["checks"]["on_fail"] == "fix":
                return "fix", fix(path, tid, self.cfg)
            return "ask", dict(ev, event="ask", kind=name,
                               say="%s: %s on %s; on the person's yes, hsk fix %s %s --yes" % (
                                   tid, name, ev.get("pr"), path, tid))
        if name == "ready":
            policy = ev.get("effective_merge")
            why = ev.get("merge_reason")
            lowered = "%s's merge is %s: %s; " % (tid, policy, why) if why else ""
            if policy == "auto":
                try:
                    return "merge", merge(path, tid)
                except hsk.Fail as e:
                    return "merge", {"event": "merge_refused", "task": tid, "why": str(e),
                                     "say": "the kit did not merge %s: %s" % (ev.get("pr"), e)}
            if policy == "ask":
                return "ask", {"event": "ready", "task": tid, "kind": "merge", "pr": ev.get("pr"),
                               "say": "%s%s is ready to merge; on the person's yes, hsk merge %s %s --yes"
                                      % (lowered, ev.get("pr"), path, tid)}
            if lowered:
                return "notice", dict(ev, say="%s%s is ready for the person to merge" % (lowered, ev.get("pr")))
            return "notice", dict(ev)
        if name in RECORD_ONLY:
            return name, dict(ev)
        if name in NOTICES:
            return "notice", dict(ev)
        if name == "ask":
            return "ask", dict(ev, say=ev.get("say") or "%s: %s on %s needs your yes" % (tid, ev.get("kind"),
                                                                                         ev.get("pr")))
        return name, dict(ev, say=ev.get("say") or "%s: %s on %s needs you" % (tid, name, ev.get("pr")))

    def on_next(self):
        """Steps 3 and 4: dispatch a ready task, else verify a merged PR. ("complete"|"idle", None) when neither."""
        tf = tasks.TasksFile(self.path)
        code, nx = hsk.call_tasks(tasks.cmd_next, tf, set())
        if code:
            return "idle", nx
        if nx.get("state") == "ready":
            tid = nx["task"]["id"]
            inbox_clear(self.key, tid)
            ev = hsk.dispatch(self.path, tid, self.cfg)
            ev.setdefault("task", tid)
            return "dispatch", ev
        merged = {t.get("pr") for t in tf.tasks() if t.get("pr") and t.get("merged")}
        for v in nx.get("verify_pending") or []:
            if v.get("pr") not in merged:
                continue
            try:
                code, r = hsk.call_tasks(tasks.cmd_verify, tf, v["id"], 1800)
            except tasks.Usage as e:
                code, r = 5, {"log": str(e)}
            if code == 0:
                log(self.key, v["id"], by="tick", event="verified")
                return "verify", {"event": "verified", "task": v["id"]}
            # Anything else blocks: a code that is not 0 is never a pass.
            hsk.tset(self.path, v["id"], status="blocked")
            if code != 5:
                why, say = "verify failed", "failed after the merge (exit %s)" % code
            elif r.get("result") == "refused":
                why, say = "verify refused", "refused after the merge: verify refused: %s" % r.get("why")
            elif r.get("result") == "unknown":
                why, say = "verify unknown", "could not evaluate (unknown) after the merge; log: %s" % r.get("log")
            else:
                why, say = "verify failed", "failed after the merge; log: %s" % r.get("log")
            return "verify", {"event": "blocked", "task": v["id"], "why": why,
                              "say": "%s's verify %s" % (v["id"], say)}
        if nx.get("state") == "complete":
            return "complete", None
        if nx.get("state") == "blocked" and not tasks.read_inbox(tf):
            tid = (nx.get("blocked") or [None])[0]
            return "idle", {"event": "idle", "task": tid,
                            "say": "the run is idle: %s is blocked and needs you" % tid}
        return "idle", None

    def over_budget(self):
        """The first running task past 3x its brief's budget (once per 3x step): (task, event) or None."""
        for t in self.tf.tasks():
            if t.get("status") != "running":
                continue
            check = hsk.budget_check(self.tf, t, self.cfg)
            ev = check() if check else None
            if ev:
                return t, ev
        return None

    def step(self):
        ob = self.over_budget()
        if ob:
            return self.record("over_budget", ob[0].id, ob[1], None)
        seen = None
        for t in self.tf.tasks():
            if t.get("status") == "running":
                r = self.worker_seen(t)
                if r:
                    seen = (t, r[0], r[1])
                    break
        pr_event = self.poll_prs()
        try:
            if seen:
                if pr_event:
                    self.requeue(pr_event)
                tid = seen[0].id
                step, res = self.on_worker(*seen)
            elif pr_event:
                tid = pr_event.get("task")
                step, res = self.on_pr_event(pr_event)
            else:
                step, res = self.on_next()
                if res is None:
                    return {"state": step}
                tid = res.get("task")
        except (hsk.Fail, hsk.hcio.HcError, tasks.Refused, tasks.Usage) as e:
            step, res = "error", {"event": "error", "why": str(e), "say": "hsk tick: %s" % e}
            tid = seen[0].id if seen else (pr_event or {}).get("task")
        return self.record(step, tid, res, pr_event if not seen else None)

    def record(self, step, tid, res, pr_event):
        event = res.get("event")
        rec = {"step": step, "event": event}
        if pr_event:
            rec["watch_event"] = pr_event.get("event")
        for k in ("why", "kind", "term", "pr"):
            if res.get(k):
                rec[k] = res[k] if k != "why" else str(res[k]).splitlines()[0][:200]
        log(self.key, tid, by="tick", **rec)
        line = {"state": "stepped", "step": step, "task": tid, "event": event}
        if (event in PERSON_EVENTS or step == "ask") and step != "notice":
            kind = res.get("kind") if event in ("ask", "ready", "dialog") and res.get("kind") else event
            say = res.get("say") or "%s: %s" % (tid, res.get("why") or event)
            inbox_write(self.key, event, tid, kind, say)
            line["inbox"] = kind
        if res.get("say"):
            line["say"] = res["say"]
        if step == "idle":
            line["state"] = "idle"
        return line


# hsk pause, stop and resume.

def pause_path(tf):
    return os.path.join(tf.dir, ".%s.pause" % tf.prefix)


def load_run(path):
    tf = tasks.TasksFile(path)
    if tf.errors:
        raise hsk.Fail("%s has grammar errors; run tasks.py lint" % path)
    return tf


def pause(path, by="pause"):
    """Write the pause file: tick and drive then do nothing until resume."""
    tf = load_run(path)
    ledger.record_run(tf)
    hsk.write_text(pause_path(tf), hsk.stamp() + "\n")
    log(hsk.run_key(tf), None, by=by, event="paused")
    return {"ok": True, "paused": True}


def stop(path, by="stop"):
    """Pause, end every live terminal of the run (each task's term, a pr.md turn's term and the terminals
    labelled hsk.run=<prefix>), block each running task and put each repo back on its branch."""
    pause(path, by=by)
    tf = load_run(path)
    key = hsk.run_key(tf)
    terms = []
    for t in tf.tasks():
        for term in (t.get("term"), watch.read_sidecar(tf, t).get("term")):
            if term and term not in terms:
                terms.append(term)
    for term in hsk.hcio.labelled(hsk.run_label(tf)):
        if term not in terms:
            terms.append(term)
    ended = []
    for term in terms:
        if hsk.hcio.alive(term):
            hsk.hcio.end(term)
            ended.append(term)
            log(key, None, by=by, event="ended", term=term)
    blocked_ids = []
    for t in tf.tasks():
        if t.get("status") == "running":
            hsk.tset(path, t.id, status="blocked", term="", owner="", started="")
            blocked_ids.append(t.id)
            log(key, t.id, by=by, status="blocked", was="running", why="stopped")
    restored, failed = {}, {}
    for t in tasks.TasksFile(path).tasks():
        if not os.path.exists(tasks.prev_path(tf, t)):
            continue
        rr = hsk.restore(path, t.id)
        if rr.get("restored"):
            restored[t.id] = rr["restored"]
            log(key, t.id, by=by, event="restored", branch=rr["restored"])
        elif rr.get("why"):
            failed[t.id] = rr["why"]
    res = {"ok": True, "paused": True, "ended": ended, "blocked": blocked_ids, "restored": restored}
    if failed:
        res["not_restored"] = failed
    return res


def stop_task(path, tid):
    """End one task's agent and block the task. Its branch and worktree are left as they are, so a retry
    carries on from them."""
    tf = load_run(path)
    t = tf.task(tid)
    w = watch.read_sidecar(tf, t)
    term = t.get("term")
    if w.get("stage") == "pr_rule_running":
        raise hsk.Fail("%s's PR is in its pr.md turn: stop the whole run instead" % tid)
    if t.get("status") != "running" and not (t.get("status") == "blocked" and term and hsk.hcio.alive(term)):
        raise hsk.Fail("%s is %s with no agent to stop" % (tid, t.get("status") or "pending"))
    ledger.record_run(tf)
    key = hsk.run_key(tf)
    # Blocked before the agent ends, so that a wait on it sees it is no longer this task's.
    hsk.tset(path, tid, status="blocked", term="", owner="", started="")
    log(key, tid, by="stop", status="blocked", was=t.get("status"), why="stopped")
    if term and hsk.hcio.alive(term):
        hsk.hcio.end(term)
    inbox_clear(key, tid)
    return {"ok": True, "task": tid, "status": "blocked", "ended": [term] if term else []}


def resume(path, tid=None, cfg=None, add_budget=None):
    """Lift the pause, clear the inbox and restart the idle clock; with tid, unblock that task: done after
    the merge (post-merge checks run again), waiting on its PR's current head, or pending with no PR and no
    live agent. A task with a pr or merge_sha never goes pending.

    Refused while the run phase's spend is at or above its cap, unless add_budget (the person's yes) raises
    drive.json's extra_budget_dollars past it or [run] max_run_dollars was raised. Then the tasks budget_cap
    blocked are unblocked too."""
    tf = load_run(path)
    ledger.record_run(tf)
    key = hsk.run_key(tf)
    if add_budget is not None and not add_budget > 0:
        raise hsk.Fail("--add-budget must be more than 0 dollars")
    unblock = []
    if cfg is not None and cfg.run("max_run_dollars"):
        spent = run_spend(tf, cfg)
        extra = ledger.read_drive(key).get("extra_budget_dollars") or 0
        extra += add_budget or 0
        cap = cfg.run("max_run_dollars") + extra
        if spent >= cap:
            raise hsk.Fail("the run's agents have spent $%.2f, at or above its $%.2f cap: on the person's yes, "
                           "hsk resume %s --add-budget <dollars>, or raise [run] max_run_dollars"
                           % (spent, cap, path))
        if add_budget:
            ledger.write_drive(key, extra_budget_dollars=round(extra, 4))
            log(key, None, by="resume", event="budget_added", dollars=add_budget, cap=round(cap, 4), spent=spent)
        unblock = ledger.read_drive(key).get("budget_blocked") or []
    elif add_budget:
        raise hsk.Fail("[run] max_run_dollars is 0: there is no cap to add to")
    try:
        os.unlink(pause_path(tf))
    except OSError:
        pass
    inbox_clear(key)
    ledger.write_drive(key, last_change_ts=time.time(), idle=None, budget_blocked=None)
    log(key, tid, by="resume", event="resumed")
    res = {"ok": True, "paused": False}
    done = []
    for b in unblock:
        if b != tid and tasks.TasksFile(path).task(b).get("status") == "blocked":
            resume_task(path, b)
            done.append(b)
    if done:
        res["unblocked"] = done
    if not tid:
        return res
    return dict(res, **resume_task(path, tid))


def resume_task(path, tid):
    """Unblock one task (see resume). Returns {"task", "status"[, "sha"]}."""
    tf = load_run(path)
    key = hsk.run_key(tf)
    t = tf.task(tid)
    if t.get("status") == "running":
        raise hsk.Fail("%s is running; nothing to resume" % tid)
    w = watch.read_sidecar(tf, t)
    if t.get("merge_sha"):
        w["merge_seen_at"] = hsk.stamp()
        for k in ("no_checks_alerted_sha", "on_merged_sha", "stage_event"):
            w.pop(k, None)
        watch.write_sidecar(tf, t, w)
        hsk.tset(path, tid, status="done")
        log(key, tid, by="resume", status="done", was=t.get("status"), why="post_merge_again",
            sha=t.get("merge_sha"))
        return dict(task=tid, status="done")
    if t.get("pr"):
        head = snapshot(t.get("pr")).get("head_sha")
        if not head:
            raise hsk.Fail("cannot read %s's head" % t.get("pr"))
        w.update(head_sha=head, head_seen_at=hsk.stamp(), stage="checks")
        w["handled_shas"] = [x for x in w.get("handled_shas") or [] if x.rpartition(":")[2] != head]
        if w.get("rerequested_shas"):
            w["rerequested_shas"] = [x for x in w["rerequested_shas"] if x.rpartition(":")[2] != head]
        for sha_key in ("no_checks_alerted_sha", "bot_timeout_sha"):
            if w.get(sha_key) == head:
                w.pop(sha_key)
        for k in ("stage_event", "expect_new_head", "term", "pr_rule_head", "pr_rule_since", "pr_rule_turn",
                  "pr_rule_nudged", "bot_seen_at", "bot_seen_sha", "rule_recheck"):
            w.pop(k, None)
        watch.write_sidecar(tf, t, w)
        hsk.tset(path, tid, status="waiting")
        log(key, tid, by="resume", status="waiting", was=t.get("status"), stage="checks", sha=head)
        return dict(task=tid, status="waiting", sha=head)
    if t.get("term") and hsk.hcio.alive(t.get("term")):
        raise hsk.Fail("%s's agent %s is still live: send the person's words with hsk answer" % (tid, t.get("term")))
    hsk.tset(path, tid, status="pending")
    log(key, tid, by="resume", status="pending", was=t.get("status"))
    return dict(task=tid, status="pending")
