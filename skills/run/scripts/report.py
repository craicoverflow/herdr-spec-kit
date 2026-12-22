"""hsk report and hsk runs: one run, or every known run, as one versioned JSON object, for a control room
that polls them every few seconds.

Read-only but for one file per run, runs/<key>/cost-cache.json (ledger.save_cost_cache). `report` and
`runs` run no git or other program and never touch the network, so they never call tf.obj() or anything else
that runs git. The diffs of `hsk diff` run local git only. Standard library only, Python 3.9+.
"""

import datetime
import os
import re
import subprocess

import criteria
import kitconfig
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


def pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def shown_review(folder, rec, tid, k):
    """A review record as `report` gives it: a done one with its findings, a dead one as failed."""
    rec = dict(rec, closed=bool(rec.get("closed")))
    if rec.get("state") == "running" and not pid_alive(rec.get("pid")):
        rec.update(state="failed", why="it stopped without a result")
    elif rec.get("state") == "done":
        doc = tasks.read_json(os.path.join(folder, "%s-%d.findings.json" % (tid, k)))
        if isinstance(doc, dict):
            found = doc.get("findings")
            found = found if isinstance(found, list) else []
            severities = [f.get("severity") for f in found if isinstance(f, dict)]
            rec.update(verdict=doc.get("verdict"), summary=doc.get("summary"), findings=found,
                       blockers=severities.count("blocker"), suggestions=severities.count("suggestion"))
    return rec


def latest_reviews(key):
    """{task id: its latest readable review}, from one look at the run's reviews folder."""
    folder = os.path.join(ledger.run_dir(key), "reviews")
    try:
        names = os.listdir(folder)
    except OSError:
        return {}
    numbers = {}
    for name in names:
        m = re.match(r"^(T\d+)-(\d+)\.json$", name)
        if m:
            numbers.setdefault(m.group(1), []).append(int(m.group(2)))
    out = {}
    for tid, ks in numbers.items():
        for k in sorted(ks, reverse=True):
            rec = tasks.read_json(os.path.join(folder, "%s-%d.json" % (tid, k)))
            if isinstance(rec, dict):
                out[tid] = shown_review(folder, rec, tid, k)
                break
    return out


def run_info(tf, cfg, events):
    key = tf.prefix
    info = run_state(tf, events)
    # What can be done to a task with this kit, so an older control room or kit offers no dead button.
    models, models_error = cfg.load_review_models()
    info.update(supports=["retry", "stop", "escalate", "diff", "merge", "fix", "answer", "gate", "request", "amend",
                          "reorder", "pause", "coordinator", "files", "review"],
                review_models=models, review_models_error=models_error,
                pause_why=pause_why(info["paused"]),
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


FILE_DIFF_LINES = 5000
GONE = "its branch or base commit is gone"
PATCH_OPTS = ("--no-color", "--no-ext-diff", "--no-textconv", "--no-relative", "--find-renames")
FILE_STATUS = {"A": "added", "C": "added", "M": "modified", "T": "modified", "D": "deleted", "R": "renamed"}


def run_git(repo, *args):
    """git's output, or None when it failed. Takes no optional lock, so it only reads."""
    r = subprocess.run(["git", "--no-optional-locks", "-C", repo] + list(args), capture_output=True)
    return r.stdout.decode("utf-8", "replace") if r.returncode == 0 else None


def commit_of(repo, ref):
    """The full SHA of the commit `ref` names, or None."""
    if not ref or ref.startswith("-"):
        return None
    out = run_git(repo, "rev-parse", "--verify", "-q", ref + "^{commit}")
    return out.strip() if out else None


def changed_files(tf, repo, base, head):
    """One row per file changed from base to head, the kit's own left out, or None when git failed."""
    paths = tasks.own_files_excluded(tf, repo)
    names, stats = [run_git(repo, "diff", *PATCH_OPTS, how, "-z", base, head, *paths)
                    for how in ("--name-status", "--numstat")]
    if names is None or stats is None:
        return None
    counts, fields = {}, iter(stats.split("\0"))
    for field in fields:
        if field:
            added, removed, path = field.split("\t", 2)
            if not path:  # a rename: the old and new paths follow
                next(fields)
                path = next(fields)
            counts[path] = (added, removed)
    out, fields = [], iter(names.split("\0"))
    for code in fields:
        if code:
            old = next(fields) if code[0] in "RC" else None
            path = next(fields)
            added, removed = counts.get(path, ("0", "0"))
            binary = added == "-"
            out.append({"path": path, "old_path": old if code[0] == "R" else None,
                        "status": FILE_STATUS.get(code[0], "modified"), "added": 0 if binary else int(added),
                        "removed": 0 if binary else int(removed), "binary": binary})
    return out


def file_head(tf, t, repo, sidecar):
    """The commit diff_files shows: a PR's follows its group's branch until it merges."""
    branch = "refs/heads/" + tf.branch_name(t)
    recorded = t.get("head")
    if not t.get("pr"):
        refs = [recorded if t.get("status") in tasks.PASSED and recorded else branch]
    elif t.get("merged"):
        refs = [sidecar.get("head_sha"), branch, recorded]
    else:
        refs = [branch]
    return next((sha for sha in (commit_of(repo, ref) for ref in refs) if sha), None)


def file_base(tf, t, repo, sidecar, head):
    """(commit, None) diff_files starts from, or (None, why not)."""
    if not t.get("pr"):
        ref, why = tasks.reset_target(tf, t)
        base = commit_of(repo, ref)
        return (base, None) if base else (None, why or GONE)
    base = commit_of(repo, (read_text(tasks.base_path(tf, t)) or "").strip())
    if base is None:
        return None, GONE
    base_ref = sidecar.get("base_ref")
    upstream = commit_of(repo, "refs/remotes/origin/" + base_ref) if base_ref and head else None
    if upstream:
        # A merge of the base branch into the PR must not show as the PR's own change.
        merged = (run_git(repo, "merge-base", upstream, head) or "").strip()
        if merged not in ("", head, base) and run_git(repo, "merge-base", "--is-ancestor", base, merged) is not None:
            base = merged
    return base, None


def diff_files(tf, tid):
    """Every file task `tid`, or the PR it holds, changes: committed work only. Reads local git only."""
    t = tf.task(tid)
    res = {"v": VERSION, "task": tid, "branch": None, "foreign_branch": False, "pr": t.get("pr") or None,
           "base": None, "head": None, "files": [], "why": None}
    repo = tasks.work_git_repo(tf, t)
    if repo is None:
        return dict(res, why="not a git repo")
    sidecar = watch.read_sidecar(tf, t)
    res["branch"] = branch = tf.branch_name(t)
    res["foreign_branch"] = bool(sidecar.get("head_ref") and sidecar["head_ref"] != branch)
    res["head"] = head = file_head(tf, t, repo, sidecar)
    res["base"], why = file_base(tf, t, repo, sidecar, head)
    if res["base"] is None or head is None:
        return dict(res, why=why or GONE)
    files = changed_files(tf, repo, res["base"], head)
    if files is None:
        return dict(res, why="git diff failed")
    return dict(res, files=files, why=None if files else "no changes")


def diff_path(tf, tid, path, base, head):
    """The patch of one file of diff_files, between the two commits it named."""
    t = tf.task(tid)
    res = {"v": VERSION, "task": tid, "path": path, "text": "", "truncated": False, "why": None}
    repo = tasks.work_git_repo(tf, t)
    if repo is None:
        return dict(res, why="not a git repo")
    base, head = commit_of(repo, base), commit_of(repo, head)
    if base is None or head is None:
        return dict(res, why=GONE)
    files = changed_files(tf, repo, base, head)
    if files is None:
        return dict(res, why="git diff failed")
    entry = next((f for f in files if f["path"] == path), None)
    if entry is None:  # unchanged, or one of the kit's own files
        return dict(res, why="no changes")
    # A rename needs both paths to show as one; literal and from the root, whatever `repo` is.
    specs = [":(top,literal)" + p for p in (entry["old_path"], path) if p]
    text = run_git(repo, "diff", *PATCH_OPTS, "--patch", base, head, "--", *specs)
    if text is None:
        return dict(res, why="git diff failed")
    if not text:
        return dict(res, why="no changes")
    lines = (text[:-1] if text.endswith("\n") else text).split("\n")
    return dict(res, text="\n".join(lines[:FILE_DIFF_LINES]), truncated=len(lines) > FILE_DIFF_LINES)


def task_list(tf, events, sidecars):
    reviews = latest_reviews(tf.prefix)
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
                    "review": reviews.get(t.id),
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
    if not meta or not isinstance(meta.get("tasks_file"), str):
        return None
    return tasks_row(meta["tasks_file"], meta.get("repos") or [])


def tasks_row(path, repos=()):
    """The `hsk runs` row of the tasks file at `path`, or None when it is not a readable tasks file."""
    if not os.path.isfile(path):
        return None
    tf = tasks.TasksFile(path)
    if tf.errors:
        return None
    events = read_events(tf.prefix)
    ledger.load_cost_cache(tf.prefix)
    try:
        row = run_state(tf, events)
        row.update(repos=list(repos),
                   worktrees=distinct(tasks.worktree_of(tf, t) for t in group_firsts(tf).values()),
                   terms=distinct(t.get("term") for t in tf.tasks()),
                   needs_you=len(needs_you(tf, events, read_sidecars(tf))))
        return row
    finally:
        ledger.save_cost_cache(tf.prefix)


SCAN_DEPTH = 6  # folders below each configured folder that the scan looks into
SCAN_SKIP = {"node_modules", "__pycache__", "venv"}


PROJECT_FILE = ".herdr-spec-kit.toml"  # a project's own settings, committed with its repo


def string_list(value, where):
    if value is None:
        return []
    if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
        raise kitconfig.ConfigError("%s must be a list of folder paths" % where)
    return value


def machine_roots(cfg):
    """The absolute folders of the machine's `[runs] roots`: where the scan looks for projects and plans."""
    value = cfg.get("runs", "roots") if cfg else None
    return [os.path.realpath(os.path.expanduser(x)) for x in string_list(value, "runs.roots")]


def project_folders(project_dir, path):
    """The absolute folders of a project file's `[runs] folders`, relative to the project's folder."""
    section = kitconfig.load(path).get("runs", {})
    if not isinstance(section, dict):
        raise kitconfig.ConfigError("%s: [runs] must be a table" % path)
    value = section.get("folders")
    return [os.path.realpath(os.path.join(project_dir, os.path.expanduser(x)))
            for x in string_list(value, "runs.folders in %s" % path)]


def scan(roots):
    """Every <name>-tasks.md in a plans/ folder under the roots, and under the folders that each project file
    (PROJECT_FILE) found there lists. Hidden and SCAN_SKIP folders are left out, and a folder is walked once."""
    found, queue, walked = [], list(roots), set()
    while queue:
        top = queue.pop(0)
        if top in walked or not os.path.isdir(top):
            continue
        walked.add(top)
        top_depth = top.rstrip(os.sep).count(os.sep)
        for dirpath, dirnames, filenames in os.walk(top):
            depth = dirpath.count(os.sep) - top_depth
            dirnames[:] = [] if depth >= SCAN_DEPTH else sorted(
                d for d in dirnames if not d.startswith(".") and d not in SCAN_SKIP)
            if PROJECT_FILE in filenames:
                queue.extend(project_folders(dirpath, os.path.join(dirpath, PROJECT_FILE)))
            if os.path.basename(dirpath) != "plans":
                continue
            found.extend(os.path.join(dirpath, n) for n in sorted(filenames)
                         if n.endswith("-tasks.md") and not n.startswith("."))
    return found


def runs(cfg):
    """Every known run, the latest changed first, then the tasks files found under `[runs] roots` and the
    projects' folders.
    A run that cannot be read is left out."""
    try:
        keys = os.listdir(os.path.join(ledger.state_dir(), "runs"))
    except OSError:
        keys = []
    rows, seen = [], set()
    for key in sorted(keys):
        try:
            row = run_row(key)
        except (OSError, ValueError, tasks.Usage):
            continue
        if row:
            rows.append(row)
            seen.add(os.path.realpath(row["tasks_file"]))
    for path in scan(machine_roots(cfg)):
        real = os.path.realpath(path)
        if real in seen:
            continue
        seen.add(real)
        try:
            row = tasks_row(path)
        except (OSError, ValueError, tasks.Usage):
            continue
        if row:
            rows.append(row)
    return {"v": VERSION, "runs": sorted(rows, key=lambda r: r["changed_at"], reverse=True)}
