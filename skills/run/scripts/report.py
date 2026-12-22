"""hsk report and hsk runs: one run, or every known run, as one versioned JSON object, for a control room
that polls them every few seconds.

Read-only but for one file per run, runs/<key>/cost-cache.json (ledger.save_cost_cache). It runs no git
or other program and never touches the network, so it never calls tf.obj() or anything else that runs git. Standard library only, Python 3.9+.
"""

import datetime
import os
import re
import subprocess

import criteria
import ledger
import tasks
import watch

VERSION = 1
EVENTS = 50


def read_events(key):
    """Every readable line of the run's events.jsonl, oldest first."""
    return ledger.read_lines(os.path.join(ledger.run_dir(key), "events.jsonl"))


def file_time(tf):
    mtime = datetime.datetime.fromtimestamp(os.path.getmtime(tf.path), datetime.timezone.utc)
    return mtime.strftime(tasks.TIME_FMT)


def changed_at(tf, events):
    """The time of the run's latest event, else of the tasks file."""
    return (events[-1].get("time") if events else None) or file_time(tf)


def finished_at(tf, events):
    try:
        state = tasks.next_state(tf)
    except tasks.Usage:  # a bad pr.toml: not known to be finished
        return None
    return changed_at(tf, events) if state == "complete" else None


def pause_why(paused):
    return "person" if paused else None


def coordinator(key):
    """The newest coordinator terminal, one with an open window first."""
    windows = ledger.sessions(ledger.records(key))[1]
    opened = [w for w in windows if w.get("until") is None]
    with_term = [w["term"] for w in opened if w.get("term")] or [w["term"] for w in windows if w.get("term")]
    return {"term": with_term[-1] if with_term else None, "window_open": bool(opened)}


def run_state(tf, events):
    """The fields of a run that `report` and `runs` share."""
    import driver

    key = tf.prefix
    window = coordinator(key)
    finished = finished_at(tf, events)
    active = window["window_open"] or any(t.get("status") in ("running", "waiting") for t in tf.tasks())
    return {"key": key, "title": tf.frontmatter("title"), "tasks_file": tf.path,
            "spec": tf.doc_path("specs", "-spec.md"), "paused": os.path.exists(driver.pause_path(tf)),
            "coordinator": window, "live": active and finished is None, "changed_at": changed_at(tf, events),
            "finished_at": finished}


def run_info(tf, cfg, events):
    key = tf.prefix
    info = run_state(tf, events)
    # What can be done to a task with this kit, so an older control room or kit offers no dead button.
    info.update(supports=["retry", "stop", "escalate", "diff", "merge", "fix", "answer", "gate", "request", "amend",
                          "reorder", "pause", "coordinator"], pause_why=pause_why(info["paused"]),
                cost=ledger.run_cost(key, cfg.billing())[0]["dollars"])
    return info


def pr_number(pr):
    m = re.search(r"(\d+)/?$", pr or "")
    return int(m.group(1)) if m else None


def read_sidecars(tf):
    return {t.id: watch.read_sidecar(tf, t) for t in tf.tasks()}


def pr_state(t, w):
    return "merged" if t.get("merged") else w.get("stage")


def group_firsts(tf):
    """{worker: its first task}, in task order."""
    out = {}
    for t in tf.tasks():
        if t.get("worker"):
            out.setdefault(t.get("worker"), t)
    return out


def groups(tf, sidecars):
    out = []
    for worker, t in group_firsts(tf).items():
        members = tf.group(t)
        holder = next((m for m in reversed(members) if m.get("pr")), None)
        pr = holder.get("pr") if holder else None
        out.append({"worker": worker, "worktree": tasks.worktree_of(tf, t), "branch": tf.branch_name(t),
                    "pr": pr, "pr_number": pr_number(pr), "pr_state": pr_state(holder, sidecars[holder.id]) if holder else None})
    return out


def read_text(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def title(tf, t):
    text = read_text(tf.brief_path(t))
    return None if text is None else tasks.brief_title(text)


def summary(tf, t):
    text = read_text(tf.brief_path(t))
    return None if text is None else tasks.brief_summary(text)


def last_handoff_line(tf, t):
    lines = [x.strip() for x in (read_text(tf.handoff_path(t)) or "").splitlines() if x.strip()]
    return lines[-1] if lines else None


def merge_policy(tf, t):
    try:
        return tasks.merge_settings(tf, t)[0]
    except tasks.Usage:
        return None


def needs(tf, t):
    return [{"id": i, "at": None if kind == "pr-ready" else kind, "met": tasks.edge_met(tf, i, kind)}
            for i, kind in t.needs()]


def attempt_lines(tf):
    """{(task id, attempt number): its last worker line in ledger.jsonl}."""
    spec = tasks.spec_info(tf)[0]
    return {(e.get("task"), e.get("attempt")): e for e in ledger.read_lines(tasks.ledger_path())
            if e.get("spec") == spec and e.get("role") in (None, "worker")}


def start_times(events):
    """{(task id, attempt number): when it was dispatched or handed over}."""
    return {(e.get("task"), e.get("attempt")): e.get("time") for e in events
            if e.get("event") in ("dispatched", "handover")}


def plus_minutes(started, minutes):
    begin = tasks.parse_iso(started) if started else None
    if begin is None or not isinstance(minutes, (int, float)):
        return None
    return (begin + datetime.timedelta(minutes=minutes)).strftime(tasks.TIME_FMT)


def attempts(tf, t, lines, starts):
    tokens = t.get("attempts").split(">") if t.get("attempts") else []
    out = []
    for i, token in enumerate(tokens, 1):
        tier, _, effort = token.partition(":")
        last = i == len(tokens)
        line = lines.get((t.id, i))
        entry = line or {}
        started = starts.get((t.id, i)) or (t.get("started") if last else None) or None
        result = entry.get("result") if line else ("running" if last and t.get("status") == "running" else None)
        out.append({"tier": tier or None, "effort": effort or None, "result": result, "cost": entry.get("dollars"),
                    "started": started, "ended": plus_minutes(started, entry.get("minutes")),
                    "triage": entry.get("triage")})
    return out


def existing(path):
    return path if os.path.isfile(path) else None


DIFF_LINES = 4000


def diff(tf, tid):
    """What task `tid` changed, from where its group stood before it: its recorded head once passed, else
    its branch as it stands, uncommitted edits to tracked files included. Reads only. `why` says why
    there is nothing to show."""
    t = tf.task(tid)
    res = {"v": VERSION, "task": tid, "branch": None, "text": "", "truncated": False, "why": None}

    def none(why):
        return dict(res, why=why)

    repo = tasks.work_git_repo(tf, t)
    if repo is None:
        return none("not a git repo")
    if not t.get("attempts"):
        return none("not started yet")
    base, why = tasks.reset_target(tf, t)
    if base is None:
        return none(why)
    res["branch"] = branch = tf.branch_name(t)

    def git(*args):
        r = subprocess.run(["git", "--no-optional-locks", "-C", repo] + list(args), capture_output=True)
        return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None

    head = t.get("head") if t.get("status") in tasks.PASSED else None
    working = not head and tasks.current_branch(repo) == branch
    if not head and not working:
        head = "refs/heads/" + branch
    start = (git("merge-base", base, head or "HEAD") or "").strip()
    if not start:
        return none("its branch or base commit is gone")
    paths = tasks.own_files_excluded(tf, repo)
    text = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-relative", "--stat=100", "--patch",
               start, *([head] if head else []), *paths)
    if text is None:
        return none("git diff failed")
    if working:
        new = git("ls-files", "--others", "--exclude-standard", "--full-name", *paths)
        if new:
            text += "\nUntracked files, not in this diff:\n" + new
    if not text.strip():
        return none("no changes yet")
    lines = text.split("\n")
    return dict(res, text="\n".join(lines[:DIFF_LINES]), truncated=len(lines) > DIFF_LINES)


def task_list(tf, events, sidecars):
    dollars, seen = tasks.ledger_dollars(tf)
    waits = tasks.waits(tf)
    lines, starts = attempt_lines(tf), start_times(events)
    out = []
    for t in tf.tasks():
        cost, pct = tasks.live_cost(tf, t, dollars, seen)
        out.append({"id": t.id, "title": title(tf, t), "summary": summary(tf, t),
                    "tier": t.get("tier") or None,
                    "effort": t.get("effort") or None, "status": t.get("status") or "pending",
                    "worker": t.get("worker") or None, "needs": needs(tf, t), "pr": t.get("pr") or None,
                    "pr_number": pr_number(t.get("pr")), "pr_state": pr_state(t, sidecars[t.id]), "merge": merge_policy(tf, t),
                    "merged": t.get("merged") or None, "verified": t.get("verified") or None,
                    "term": t.get("term") or None, "started": t.get("started") or None, "ctx_pct": pct,
                    "cost": cost, "waiting_on": waits.get(t.id), "triage": t.get("triage") or None,
                    "attempts": attempts(tf, t, lines, starts), "last_handoff_line": last_handoff_line(tf, t),
                    "brief": existing(tf.brief_path(t)), "handoff": existing(tf.handoff_path(t)),
                    # The worker's own word, not a check: a control room must say so.
                    "criteria": criteria.report(tf, t, read_text(tf.brief_path(t)))})
    return out


def item(kind, task, pr, since, question=None):
    return {"kind": kind, "task": task, "pr": pr, "question": question, "since": since}


def pr_items(tf, t, w, since):
    """The merge and fix buttons of one task; none while its pr.toml is bad."""
    pr, stage = t.get("pr") or None, w.get("stage")
    out = []
    try:
        if pr and not t.get("merged") and stage == "done" and tasks.merge_settings(tf, t)[0] == "ask":
            out.append(item("merge", t.id, pr, since))
        if stage == "fix_needed" and int(w.get("fix_rounds") or 0) >= watch.fix_cap(tasks.pr_toml(tf, t)[0], w):
            out.append(item("fix", t.id, pr, since))
    except tasks.Usage:
        pass
    return out


def unfinished_gate(t):
    """(kind, question) of a task whose worker is done and which waits on the person, not on a PR, else None."""
    if t.get("status") != "waiting" or t.get("pr"):
        return None
    if t.get("gate") == "manual":
        return "gate", "its worker reported done; did it pass?"
    return "answer", "its worker reported done, but its handoff names no PR. What should it do?"


def needs_you(tf, events, sidecars):
    import driver

    latest = {e.get("task"): e for e in events if e.get("task")}
    out = []
    for t in tf.tasks():
        w = sidecars[t.id]
        event = latest.get(t.id, {})
        since = event.get("time") or w.get("polled_at") or file_time(tf)
        out.extend(pr_items(tf, t, w, since))
        if t.get("status") == "blocked":
            question = last_handoff_line(tf, t) or event.get("why") or None
            out.append(item("answer", t.id, t.get("pr") or None, since, question))
        elif unfinished_gate(t):
            kind, question = unfinished_gate(t)
            out.append(item(kind, t.id, None, since, question))
    if os.path.exists(driver.pause_path(tf)):
        stops = [e.get("time") for e in events if e.get("event") == "paused"]
        out.append(item("resume", None, None, (stops[-1] if stops else None) or file_time(tf)))
    return sorted(out, key=lambda x: x["since"])


def build(tf, cfg):
    events = read_events(tf.prefix)
    sidecars = read_sidecars(tf)
    ledger.load_cost_cache(tf.prefix)
    try:
        return {"v": VERSION, "run": run_info(tf, cfg, events), "groups": groups(tf, sidecars),
                "tasks": task_list(tf, events, sidecars), "needs_you": needs_you(tf, events, sidecars),
                "events": events[-EVENTS:][::-1]}
    finally:
        ledger.save_cost_cache(tf.prefix)


def distinct(values):
    return list(dict.fromkeys(v for v in values if v))


def run_row(key):
    """One run of `hsk runs`, or None when it has no run.json or no readable tasks file."""
    meta = ledger.read_run_meta(key)
    if not meta or not isinstance(meta.get("tasks_file"), str) or not os.path.isfile(meta["tasks_file"]):
        return None
    tf = tasks.TasksFile(meta["tasks_file"])
    if tf.errors:
        return None
    events = read_events(tf.prefix)
    ledger.load_cost_cache(tf.prefix)
    try:
        row = run_state(tf, events)
        row.update(repos=meta.get("repos") or [],
                   worktrees=distinct(tasks.worktree_of(tf, t) for t in group_firsts(tf).values()),
                   terms=distinct(t.get("term") for t in tf.tasks()),
                   needs_you=len(needs_you(tf, events, read_sidecars(tf))))
        return row
    finally:
        ledger.save_cost_cache(tf.prefix)


def runs(cfg):
    """Every known run, the latest changed first. A run that cannot be read is left out."""
    try:
        keys = os.listdir(os.path.join(ledger.state_dir(), "runs"))
    except OSError:
        keys = []
    rows = []
    for key in sorted(keys):
        try:
            row = run_row(key)
        except (OSError, ValueError, tasks.Usage):
            continue
        if row:
            rows.append(row)
    return {"v": VERSION, "runs": sorted(rows, key=lambda r: r["changed_at"], reverse=True)}
