"""The kit's post-push commands: what happens to a task after its worker pushed and `hsk watch` found an
event. Standard library only. hsk.py exposes each one as a subcommand.

    pr_rule   run the optional pr.md rule once, on a PR whose checks are already green

The helpers (launch, restore, task-line writes) live in hsk.py; hsk.py registers itself as the module
`hsk` before it imports this one, so both share one copy.
"""

import os

import forges
import hsk
import tasks
import watch

PR_RULE_MESSAGE = ("CI checks on {pr} are already green; do not wait, poll, comment or merge. Evaluate this rule "
                   "once:\n{rule}\nReport once with python3 \"$HSK\" finish {tasks} {tid} --gate pass|fail (reason on "
                   "stdin), then end your turn.")


def log(key, tid, **record):
    watch.log_event(key, dict({"task": tid, "by": "pr-rule"}, **record))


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
    """One fresh agent, one qualitative turn on an already-green PR, its result recorded. Returns the event."""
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
        return {"event": "blocked", "task": tid, "pr": pr, "why": why,
                "say": "%s is on branch %s, not %s: the kit does not push to it. Handle its pr.md check yourself."
                       % (pr, snap.get("head_ref"), branch)}
    w = watch.read_sidecar(tf, t)
    if repo_busy(tf, t):
        w["stage"] = "pr_rule"
        watch.write_sidecar(tf, t, w)
        return {"event": "repo_busy", "task": tid}

    try:
        hsk.call_tasks(tasks.cmd_branch, tf, tid, "")
    except tasks.Refused as e:
        hsk.tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "git refused the branch: %s" % e}
    o = tf.obj(t)
    head_before = snap.get("head_sha")
    handoffs = os.path.dirname(o["handoff"])
    gate_file = os.path.join(handoffs, "%s-gate.md" % tid)
    for f in (gate_file, hsk.submit_marker(gate_file)):
        if os.path.exists(f):
            os.unlink(f)
    text = hsk.read_text(rule["path"]).replace("{pr}", pr).strip()
    message = PR_RULE_MESSAGE.format(pr=pr, rule=text, tasks=o["tasks"], tid=tid)
    tier, effort = t.get("tier") or o["worker_tier"], t.get("effort") or o["effort"]
    r = hsk.launch(path, tf, t, o, cfg, tier, effort, None, message)
    if r[0] == "event":
        # It did not start: launch blocked the task and restored the repo.
        return r[1]
    _, term, session, start, start_ts, res, info = r
    token = tier + (":" + effort if effort else "")
    hsk.tset(path, tid, status="running", attempts="+" + token, owner=hsk.hcio.me(), term=term, tab="",
             started=start, session=session)
    w = watch.read_sidecar(tf, t)
    w["stage"] = "pr_rule_running"
    watch.write_sidecar(tf, t, w)
    log(key, tid, status="running", was="waiting", stage="pr_rule_running", term=term)

    if res == "dialog":
        got = {"event": "dialog", "kind": info.get("kind"), "msg": info.get("msg")}
    else:
        got = wait_gate(cfg, term, gate_file, start_ts, session, o["tasks"], tid)
    hsk.hcio.end(term)
    hsk.tset(path, tid, term="")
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
    hsk.tset(path, tid, status="waiting")
    hsk.write_text(os.path.join(os.path.dirname(tf.handoff_path(t)), "%s-gate.tail.log" % tid), why + "\n")
    write_cost("fail")
    event = {"event": "pr_rule_failed", "task": tid, "why": why}
    w["stage"] = "fix_needed"
    w["stage_event"] = dict(event, pr=pr)
    watch.write_sidecar(tf, t, w)
    log(key, tid, status="waiting", was="running", stage="fix_needed", why="pr_rule_failed")
    return event
