"""hsk watch: a zero-token PR watcher. It polls each waiting task's PR, decides its checks with one strict
rule (an empty check list never passes), records the result and exits on the first event that needs the
coordinator. It never starts an agent and never touches a git checkout. Standard library only.

Watched: tasks with a `pr` whose status is `waiting`, or `done` without `merged`, and a forge adapter
(`forges.forge_for`); any other PR is left to the person.

Sidecar `plans/<prefix>-handoffs/.T<n>.watch.json` (written atomically): `head_sha`, `head_seen_at`,
`merge_seen_at`, `stage` (checks, pr_rule, fix_needed, done, queued, main_ci, merged), `fix_rounds`,
`extra_fix_rounds`, `handled_shas` (also `conflict:<sha>`, `ask:<sha>` and `dequeued:<sha>`), `handled_comments`,
`rerun_shas`, `ready_notified_sha`, `no_checks_alerted_sha`, `on_merged_sha`, `summary`, `polled_at`,
`cost_recorded_attempt` (the number of `attempts` when a cost line was last written: one line per attempt),
`expect_new_head` (the kit pushed: take the next head SHA without an event; set by `mark_kit_push`), plus
`pending_events` (events found but not yet printed, each with the once-only mark to set when it is) and
`stage_event` (the event a pr_rule or fix_needed stage repeats), `snap_key` and `main_ci_key` (hashes of the
last PR snapshot and merge-commit rollup: a new one, or a task line change, restarts the run's idle clock in
runs/<key>/drive.json).

Outcomes, checked before the checks on every poll: MERGED records `merged` and `merge_sha` on the task
(a still-waiting task becomes done) and stops watching it; with an effective `after_merge main_ci` (task line
or pr.toml) it records only `merge_sha`, sets stage `main_ci` and polls the merge commit's rollup with the
same rule (empty is pending, never a pass): green records `merged` and emits `main_passed`, red blocks with
`main_failed`, empty past `[timing] no_checks` (from `merge_seen_at`) blocks with `no_checks` (stage main_ci); CLOSED blocks; a head SHA the kit did not push
blocks (`head_moved`; the new SHA is not taken); a DIRTY merge state emits `conflict` once per head.

Check policy (pr.toml, via tasks.pr_toml, re-read every poll): `[checks] require` picks the checks that count
(`evaluate`); `[timing]` stage durations set each PR's poll backoff ceiling (`stage_ceiling`).

Approval guard: a `checks_failed` (or a repeated `pr_rule_failed`) on a PR that is already approved, where a
push would clear the approval (`cleared_by_push`), emits `ask` (`push_clears_approval`) instead, once per
head SHA; `hsk fix --yes` on the person's yes goes on from there. pr.toml's `[approval] cleared_by_push`
overrides the forge's rules. With `[checks] on_fail = "ask"`, every `checks_failed` becomes an `ask` (kind
`checks_failed`), once per head SHA, and `hsk fix` refuses without `--yes`.

Ready: a `done` task's PR whose checks pass on the current head and whose approval is satisfied (pr.toml's
`[approval] require`: "forge" waits for `approved`, "none" does not) emits `ready` with the task's
`effective_merge`, once per head SHA (`ready_notified_sha`), for every policy; the PR stays watched for `merged`.

Merge queue: after `hsk merge` enqueues a PR (stage `queued`), the summary carries its queue entry (state,
position, eta) and a `RemovedFromMergeQueueEvent` after the last push emits `dequeued`, once per head SHA,
setting the stage to `fix_needed`. A merge from the queue is recorded as `merged` like any other.

Delivery: a once-only mark (`handled_shas`, `no_checks_alerted_sha`, ...) means "the event reached the
caller", so it is set only for the event actually printed. Other events found in the same poll wait in
`pending_events`, and the next `hsk watch` prints one of them first, before polling.
"""

import contextlib
import hashlib
import io
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import forges  # noqa: E402
import ledger  # noqa: E402
import tasks  # noqa: E402

PASS_CONCLUSIONS = ("SUCCESS", "NEUTRAL", "SKIPPED")
FAIL_CONCLUSIONS = ("FAILURE", "TIMED_OUT", "CANCELLED", "STARTUP_FAILURE", "ACTION_REQUIRED", "STALE")
FAIL_STATES = ("FAILURE", "ERROR")
FLOOR, MAX_CEILING = 30.0, 900.0
# Stage -> its [timing] key; any other stage: "checks".
STAGE_TIMING = {"done": "approval", "queue": "queue", "queued": "queue", "main_ci": "main_ci"}
LIST_MARKS = ("handled_shas", "handled_comments", "rerun_shas")
REPEATED = ("pr_rule", "fix_needed")
REVIEW_WORDS = {"REVIEW_REQUIRED": "review required", "APPROVED": "approved",
                "CHANGES_REQUESTED": "changes requested"}


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))
    sys.stdout.flush()


def stamp():
    return tasks.now_utc().strftime(tasks.TIME_FMT)


def duration_text(s):
    """Seconds as the shortest whole duration: 300 -> "5m"."""
    for unit, n in (("d", 86400), ("h", 3600), ("m", 60)):
        if s >= n and s % n == 0:
            return "%d%s" % (s // n, unit)
    return "%ds" % s


def call_tasks(fn, *args):
    """Run a tasks.py command in-process: (exit code, its JSON output)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(*args)
    text = buf.getvalue().strip()
    try:
        return code, (json.loads(text) if text else {})
    except ValueError:
        return code, {"text": text}


def log_event(key, record):
    """Append one JSON line with a `time` to the run's events.jsonl: every autonomous transition."""
    folder = ledger.run_dir(key)
    os.makedirs(folder, exist_ok=True)
    line = dict({"time": stamp()}, **record)
    with open(os.path.join(folder, "events.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(line, ensure_ascii=False, separators=(",", ":")) + "\n")
    return line


# The check rule.

def verdict(c):
    """pass, fail or pending for one context. Anything unknown (an unreadable node) is pending."""
    kind = c.get("type")
    if kind == "CheckRun":
        if c.get("status") != "COMPLETED":
            return "pending"
        if c.get("conclusion") in PASS_CONCLUSIONS:
            return "pass"
        if c.get("conclusion") in FAIL_CONCLUSIONS:
            return "fail"
        return "pending"
    if kind == "StatusContext":
        state = c.get("state")
        if state == "SUCCESS":
            return "pass"
        if state in FAIL_STATES:
            return "fail"
        return "pending"
    return "pending"


def evaluate(contexts, require="all"):
    """Decide a commit's checks under pr.toml's `[checks] require`:
    - "all": every reported context.
    - "required": the contexts with `required` true; on a commit rollup (every `required` None), all of them.
    - a list of names: those contexts, and every name must have reported (`missing` lists the ones that have not).
    - "none": the repo has no CI; passed without reading the contexts.

    Returns {result: pending|passed|failed, total, passed, pending, failed: [{name, url}], missing, empty}.
    `empty` means the selection is empty or incomplete: it is pending, never passes however long it stays so,
    and starts the no_checks timer. A failure is final only once nothing selected is pending, so one event
    lists every failing check for the commit."""
    if require == "none":
        return {"result": "passed", "total": 0, "passed": 0, "pending": 0, "failed": [], "missing": [],
                "empty": False, "none": True}
    contexts = [c or {} for c in (contexts or [])]
    missing = []
    if require == "all":
        selected = contexts
    elif require == "required":
        if contexts and all(c.get("required") is None for c in contexts):
            selected = contexts
        else:
            selected = [c for c in contexts if c.get("required")]
    else:
        names = list(require or [])
        selected = [c for c in contexts if c.get("name") in names]
        seen = set(c.get("name") for c in selected)
        missing = [n for n in names if n not in seen]
    counts = {"pass": 0, "fail": 0, "pending": 0}
    failed = []
    for c in selected:
        v = verdict(c)
        counts[v] += 1
        if v == "fail":
            failed.append({"name": c.get("name"), "url": c.get("url")})
    empty = not selected or bool(missing)
    if empty or counts["pending"]:
        result = "pending"
    else:
        result = "failed" if failed else "passed"
    return {"result": result, "total": len(selected) + len(missing), "passed": counts["pass"],
            "pending": counts["pending"] + len(missing), "failed": failed, "missing": missing, "empty": empty}


def ceiling(seconds, floor=FLOOR):
    """The poll backoff ceiling for a stage expected to take `seconds`: a tenth of it, clamped to 30 seconds
    .. 15 minutes, then scaled by floor/FLOOR (HSK_WATCH_POLL shrinks it for tests)."""
    return min(max(seconds / 10.0, FLOOR), MAX_CEILING) * floor / FLOOR


def stage_ceiling(settings, stage, floor=FLOOR):
    """The ceiling for a PR in a watch stage, from pr.toml's [timing]."""
    return ceiling(settings["timing"][STAGE_TIMING.get(stage, "checks")], floor)


# The sidecar.

def sidecar_path(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.watch.json" % t.id)


def read_sidecar(tf, t):
    w = tasks.read_json(sidecar_path(tf, t))
    return w if isinstance(w, dict) else {}


def write_sidecar(tf, t, w):
    path = sidecar_path(tf, t)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(w, f, ensure_ascii=False)
    os.replace(tmp, path)


def mark_kit_push(tf, t):
    """Say the kit itself pushed to the task's PR, so the watcher takes the next head without an event."""
    w = read_sidecar(tf, t)
    w["expect_new_head"] = True
    write_sidecar(tf, t, w)


def apply_mark(w, mark):
    for k, v in (mark or {}).items():
        if k in LIST_MARKS:
            lst = w.setdefault(k, [])
            for item in (v if isinstance(v, list) else [v]):
                if item not in lst:
                    lst.append(item)
        else:
            w[k] = v


# The approval guard.

def approved(snap):
    """Whether the PR is already approved: its review decision, or when that is empty, at least one
    APPROVED and no CHANGES_REQUESTED among the latest reviews."""
    decision = snap.get("review_decision") or ""
    if decision:
        return decision == "APPROVED"
    states = [r.get("state") for r in (snap.get("reviews") or [])]
    return "APPROVED" in states and "CHANGES_REQUESTED" not in states


def approval_satisfied(snap, settings):
    """pr.toml's `[approval] require`: "forge" (the default) waits for `approved`; "none" skips the wait."""
    return (settings or {}).get("require") == "none" or approved(snap)


def cleared_by_push(settings, forge, url):
    """Whether a push to the PR dismisses its approvals. `settings` (pr.toml's [approval], when there is
    one) decides when it sets `cleared_by_push`; else the forge's branch rules, where unreadable is True."""
    value = (settings or {}).get("cleared_by_push")
    if value is not None:
        return bool(value)
    try:
        value = forge.cleared_by_push(url)
    except forges.ForgeError:
        value = None
    return True if value is None else bool(value)


def push_guarded(snap, forge, url, settings=None):
    """Whether a fix push needs the person's yes: the PR is approved and a push would clear it."""
    return approved(snap) and cleared_by_push(settings, forge, url)


def ask_failed_event(t, pr, snap, event, guarded):
    names = ", ".join(c.get("name") or "?" for c in event.get("failed") or [])
    say = ("PR #%s's checks failed (%s), and pr.toml says ask before a fix round (on_fail = \"ask\")."
           % (snap.get("number"), names))
    if guarded:
        say += " It is approved, and a fix push clears the approval."
    say += " Ask the person; on their yes, run hsk fix %s --yes." % t.id
    return {"event": "ask", "kind": "checks_failed", "task": t.id, "pr": pr, "failed": event.get("failed") or [],
            "say": say}


def ask_event(t, pr, snap):
    say = ("PR #%s is approved and its checks failed. A fix push clears the approval. Ask the person; on their "
           "yes, run hsk fix %s --yes." % (snap.get("number"), t.id))
    return {"event": "ask", "kind": "push_clears_approval", "task": t.id, "pr": pr, "say": say}


# The watcher.

class Watch:
    def __init__(self, path, cfg, env=None):
        env = os.environ if env is None else env
        self.path = path
        self.cfg = cfg
        self.floor = float(env.get("HSK_WATCH_POLL") or FLOOR)
        self.pace = {}  # task id: {interval, due, snap}
        self.load()

    def load(self):
        self.tf = tasks.TasksFile(self.path)
        if self.tf.errors:
            raise tasks.Usage("%s has grammar errors; run tasks.py lint" % self.path)
        self.key = self.tf.prefix

    def task(self, tid):
        return self.tf.task(tid)

    def tset(self, tid, **kv):
        code, data = call_tasks(tasks.cmd_set, tasks.TasksFile(self.path), tid,
                                ["%s=%s" % (k, v) for k, v in kv.items()])
        if code:
            raise tasks.Usage("tasks set %s failed" % tid)
        self.load()
        ledger.note_change(self.key)
        return data

    def note(self, w, field, value):
        """Record a snapshot key in the sidecar; a new value restarts the run's idle clock."""
        if w.get(field) != value:
            w[field] = value
            ledger.note_change(self.key)

    def log(self, t, **record):
        log_event(self.key, dict({"task": t.id, "by": "watch"}, **record))

    def active(self):
        """Tasks whose PR the watcher follows."""
        res = []
        for t in self.tf.tasks():
            pr = t.get("pr")
            where = forges.parse_url(pr)
            if not where or where[3] is None or forges.forge_for(pr) is None:
                continue  # no adapter for this PR: left to the person
            status = t.get("status")
            if status == "waiting" or (status == "done" and not t.get("merged")):
                res.append(t)
        return res

    def repo_busy(self, t):
        repo = self.tf.repo_abs(t.get("repo"))
        return any(o.get("status") == "running" and self.tf.repo_abs(o.get("repo")) == repo
                   for o in self.tf.tasks())

    # Delivery.

    def deliver_pending(self):
        """Print the first event an earlier poll found but did not print, and set its mark."""
        for t in self.tf.tasks():
            w = read_sidecar(self.tf, t)
            queue = w.get("pending_events") or []
            if not queue:
                continue
            item = queue.pop(0)
            apply_mark(w, item.get("mark"))
            w["pending_events"] = queue
            write_sidecar(self.tf, t, w)
            return item.get("event")
        return None

    def deliver(self, found):
        """found: [(task, event, mark)]. Print the first and mark it; queue the rest by task."""
        t, event, mark = found[0]
        w = read_sidecar(self.tf, t)
        apply_mark(w, mark)
        write_sidecar(self.tf, t, w)
        for t2, ev2, mark2 in found[1:]:
            w2 = read_sidecar(self.tf, t2)
            queue = w2.setdefault("pending_events", [])
            if not any(q.get("event") == ev2 for q in queue):
                queue.append({"event": ev2, "mark": mark2})
            write_sidecar(self.tf, t2, w2)
        out(event)

    # One poll of one task.

    def snapshot_key(self, snap):
        parts = [snap.get("head_sha"), snap.get("state"), snap.get("review_decision"), snap.get("contexts"),
                 snap.get("reviews")]
        return hashlib.sha1(json.dumps(parts, sort_keys=True).encode()).hexdigest()

    def pace_after(self, t, snap=None, retry_after=None, ceiling=None):
        p = self.pace.setdefault(t.id, {"interval": self.floor, "snap": None, "due": 0.0})
        top = ceiling if ceiling is not None else stage_ceiling(tasks.pr_toml(self.tf, t)[0], None, self.floor)
        if retry_after is not None:
            p["interval"] = max(p["interval"], float(retry_after))
        elif snap is not None:
            k = self.snapshot_key(snap)
            if k != p["snap"]:
                p["interval"], p["snap"] = self.floor, k
            else:
                p["interval"] = min(p["interval"] * 2, top)
        p["due"] = time.monotonic() + p["interval"]

    def summary(self, snap, ev):
        parts = ["PR #%s" % snap.get("number")]
        if snap.get("state") and snap["state"] != "OPEN":
            parts.append(snap["state"].lower())
        if ev.get("none"):
            parts.append("no checks required")
        elif ev["missing"]:
            parts.append("checks %d/%d, waiting for %s" % (ev["passed"], ev["total"],
                                                           ", ".join(str(n) for n in ev["missing"])))
        else:
            parts.append("no checks yet" if ev["empty"] else "checks %d/%d" % (ev["passed"], ev["total"]))
        if ev["failed"]:
            parts.append("%d failed" % len(ev["failed"]))
        review = REVIEW_WORDS.get(snap.get("review_decision") or "")
        if review:
            parts.append(review)
        queue = snap.get("queue")
        if queue:
            words = "queue %s" % (queue.get("state") or "?").lower()
            if queue.get("position") is not None:
                words += " position %s" % queue["position"]
            if queue.get("estimated_time_to_merge") is not None:
                words += " eta %s" % duration_text(int(queue["estimated_time_to_merge"]))
            parts.append(words)
        parts.append("polled %sZ" % tasks.now_utc().strftime("%H:%M"))
        return ": ".join(parts[:2]) + "".join(", " + p for p in parts[2:])

    def poll(self, t):
        """Poll one PR. Returns (event, mark) when something needs the coordinator, else None."""
        pr = t.get("pr")
        forge = forges.forge_for(pr)
        settings = tasks.pr_toml(self.tf, t)[0]
        top = stage_ceiling(settings, read_sidecar(self.tf, t).get("stage"), self.floor)
        try:
            snap = forge.pr(pr)
        except forges.RateLimited as e:
            self.pace_after(t, retry_after=e.retry_after, ceiling=top)
            return None
        except forges.ForgeError as e:
            print("hsk watch: %s: %s" % (t.id, e), file=sys.stderr)
            self.pace_after(t, snap={"error": str(e)}, ceiling=top)
            return None
        self.pace_after(t, snap=snap, ceiling=top)
        w = read_sidecar(self.tf, t)
        if not w.get("head_sha"):
            w["head_sha"] = snap.get("head_sha")
        w.setdefault("head_seen_at", stamp())
        w.setdefault("stage", "checks" if t.get("status") == "waiting" else "done")
        w.setdefault("fix_rounds", 0)
        w.setdefault("extra_fix_rounds", 0)
        sha = snap.get("head_sha")
        ev = evaluate(snap.get("contexts"), settings["checks"]["require"])
        w["summary"] = self.summary(snap, ev)
        w["polled_at"] = stamp()
        self.note(w, "snap_key", self.snapshot_key(snap))
        found = self.outcome(t, w, snap, sha)
        stage = w["stage"]
        if found or t.get("status") not in ("waiting", "done"):
            pass  # merged, closed, head moved or a conflict: that event goes first
        elif t.get("status") == "waiting" and stage in REPEATED:
            # Found by an earlier call: repeat it only once its repo has no running agent.
            if w.get("stage_event") and not self.repo_busy(t) and not w.get("pending_events"):
                found = self.guard(t, snap, sha, w["stage_event"], {}, settings)
        elif t.get("status") == "waiting" and stage == "checks":
            found = self.decide(t, w, snap, sha, ev, settings)
        elif t.get("status") == "done" and stage == "queued":
            found = self.queued(t, w, snap, sha)
        elif t.get("status") == "done":
            found = self.ready(t, w, snap, sha, ev, settings)
        write_sidecar(self.tf, t, w)
        return found

    def outcome(self, t, w, snap, sha):
        """What happened to the PR besides its checks: merged, closed, a new head or a conflict.
        Returns (event, mark) for the coordinator, or None to go on to the checks."""
        pr = t.get("pr")
        state = snap.get("state")
        if state == "MERGED":
            if w.get("stage") == "main_ci":
                return self.main_ci(t, w)
            return self.merged(t, w, snap)
        if state == "CLOSED":
            was = t.get("status")
            self.tset(t.id, status="blocked")
            self.log(t, status="blocked", was=was, why="closed", sha=sha)
            say = ("PR #%s was closed without a merge. Reopen it and resume the task, or drop the task."
                   % snap.get("number"))
            return {"event": "closed", "task": t.id, "pr": pr, "say": say}, {}
        old = w.get("head_sha")
        if sha and old and sha != old:
            if w.get("expect_new_head"):
                # The kit pushed (a fix round or a pr.md turn): watch the new head's checks from now.
                w["head_sha"] = sha
                w["head_seen_at"] = stamp()
                w.pop("expect_new_head", None)
                w.pop("stage_event", None)
                self.log(t, stage="checks", was=w.get("stage"), why="kit_push", sha=sha)
                w["stage"] = "checks"
            else:
                was = t.get("status")
                self.tset(t.id, status="blocked")
                self.log(t, status="blocked", was=was, why="head_moved", sha=sha, old_sha=old)
                say = ("PR #%s's head moved from %s to %s, and the kit did not push it. Check the new commits, "
                       "then run hsk resume to accept them." % (snap.get("number"), old[:7], sha[:7]))
                return {"event": "head_moved", "task": t.id, "pr": pr, "old_sha": old, "new_sha": sha,
                        "say": say}, {}
        if snap.get("merge_state") == "DIRTY":
            tag = "conflict:%s" % sha
            if tag not in (w.get("handled_shas") or []):
                self.log(t, event="conflict", sha=sha)
                return {"event": "conflict", "task": t.id, "pr": pr}, {"handled_shas": tag}
        return None

    def merged(self, t, w, snap):
        """Record the merge on the task line (one set), finishing a task that was still waiting. With an
        effective `after_merge main_ci` only `merge_sha` is set: `merged` waits for the merge commit's checks
        (`main_ci`). Returns (event, mark) or None."""
        main_ci = tasks.merge_settings(self.tf, t)[1] == "main_ci" and snap.get("merge_sha")
        kv = {} if main_ci else {"merged": snap.get("merged_at") or "now"}
        if snap.get("merge_sha"):
            kv["merge_sha"] = snap["merge_sha"]
        was = t.get("status")
        if was == "waiting":
            self.record_cost(t, w)
            kv["status"] = "done"
        self.tset(t.id, **kv)
        w["merge_seen_at"] = stamp()
        w.pop("stage_event", None)
        stage = "main_ci" if main_ci else "merged"
        record = {"stage": stage, "was": w.get("stage"), "sha": snap.get("merge_sha")}
        if was == "waiting":
            record.update(status="done", why="merged_early")
        self.log(t, **record)
        w["stage"] = stage
        if main_ci:
            return self.main_ci(self.task(t.id), w)
        return {"event": "merged", "task": t.id, "pr": t.get("pr"), "merge_sha": snap.get("merge_sha")}, {}

    def main_ci(self, t, w):
        """Poll the merge commit's check rollup: `main_passed` records `merged`; a failure blocks with
        `main_failed` (cleared by hsk resume); an empty rollup is pending and blocks with `no_checks` after
        `[timing] no_checks` from `merge_seen_at`. Returns (event, mark) or None."""
        pr, sha = t.get("pr"), t.get("merge_sha")
        settings = tasks.pr_toml(self.tf, t)[0]
        top = stage_ceiling(settings, "main_ci", self.floor)
        try:
            contexts = forges.forge_for(pr).commit_rollup(pr, sha)
        except forges.RateLimited as e:
            self.pace_after(t, retry_after=e.retry_after, ceiling=top)
            return None
        except forges.ForgeError as e:
            print("hsk watch: %s: %s" % (t.id, e), file=sys.stderr)
            self.pace_after(t, snap={"error": str(e)}, ceiling=top)
            return None
        self.pace_after(t, snap={"main_ci": sha, "contexts": contexts}, ceiling=top)
        self.note(w, "main_ci_key", self.snapshot_key({"head_sha": sha, "contexts": contexts}))
        ev = evaluate(contexts, settings["checks"]["require"])
        if ev["result"] == "pending":
            if not ev["empty"] or w.get("no_checks_alerted_sha") == sha:
                return None
            seen = tasks.parse_time(w.get("merge_seen_at"))
            limit = settings["timing"]["no_checks"]
            if seen is None or (tasks.now_utc() - seen).total_seconds() < limit:
                return None
            self.tset(t.id, status="blocked")
            self.log(t, status="blocked", was=t.get("status"), why="no_checks", stage="main_ci", sha=sha)
            what = ("not reported %s" % ", ".join(str(n) for n in ev["missing"]) if ev["missing"]
                    else "reported no checks")
            say = ("The merge commit %s of %s has %s for %s. hsk watch never passes an empty or incomplete "
                   "check list: check main's CI runs, then run hsk resume." % ((sha or "?")[:7], pr, what,
                                                                            duration_text(limit)))
            event = {"event": "no_checks", "task": t.id, "pr": pr, "sha": sha, "stage": "main_ci", "say": say}
            if ev["missing"]:
                event["missing"] = ev["missing"]
            return event, {"no_checks_alerted_sha": sha}
        if ev["result"] == "failed":
            self.tset(t.id, status="blocked")
            self.log(t, status="blocked", was=t.get("status"), why="main_failed", stage="main_ci", sha=sha)
            return {"event": "main_failed", "task": t.id, "sha": sha, "failed": ev["failed"]}, {}
        self.tset(t.id, merged="now")
        self.log(t, stage="merged", was="main_ci", event="main_passed", sha=sha)
        w["stage"] = "merged"
        return {"event": "main_passed", "task": t.id, "sha": sha}, {}

    def record_cost(self, t, w):
        """Write this attempt's cost line once: skipped when one was already written for it."""
        n = len([a for a in (t.get("attempts") or "").split(">") if a])
        if w.get("cost_recorded_attempt") == n:
            return
        call_tasks(tasks.cmd_cost, tasks.TasksFile(self.path), t.id, "pass")
        w["cost_recorded_attempt"] = n

    def set_stage(self, t, w, stage):
        if w.get("stage") != stage:
            self.log(t, stage=stage, was=w.get("stage"))
            w["stage"] = stage

    def decide(self, t, w, snap, sha, ev, settings):
        pr = t.get("pr")
        if ev["result"] == "pending":
            if not ev["empty"] or w.get("no_checks_alerted_sha") == sha:
                return None
            seen = tasks.parse_time(w.get("head_seen_at"))
            limit = settings["timing"]["no_checks"]
            if seen is None or (tasks.now_utc() - seen).total_seconds() < limit:
                return None
            self.tset(t.id, status="blocked")
            self.log(t, status="blocked", was="waiting", why="no_checks", sha=sha)
            what = ("not reported %s" % ", ".join(str(n) for n in ev["missing"]) if ev["missing"]
                    else "reported no checks")
            say = ("PR #%s has %s on %s for %s. hsk watch never passes an empty or incomplete check list: "
                   "check its CI runs on this PR, then resume the task."
                   % (snap.get("number"), what, (sha or "?")[:7], duration_text(limit)))
            event = {"event": "no_checks", "task": t.id, "pr": pr, "sha": sha, "stage": "checks", "say": say}
            if ev["missing"]:
                event["missing"] = ev["missing"]
            return event, {"no_checks_alerted_sha": sha}
        if ev["result"] == "failed":
            if sha in (w.get("handled_shas") or []):
                return None
            event = {"event": "checks_failed", "task": t.id, "pr": pr, "sha": sha, "failed": ev["failed"]}
            self.set_stage(t, w, "fix_needed")
            w["stage_event"] = event
            return self.guard(t, snap, sha, event, {"handled_shas": sha}, settings)
        code, rule = call_tasks(tasks.cmd_gate_rule, self.tf, t.id, None)
        path = rule.get("path") or rule.get("missing")
        if path:
            event = {"event": "pr_rule_ready", "task": t.id, "pr": pr, "rule": path}
            if rule.get("missing"):
                event["missing"] = True
            self.set_stage(t, w, "pr_rule")
            w["stage_event"] = event
            return event, {}
        self.record_cost(t, w)
        self.tset(t.id, status="done")
        self.log(t, status="done", was="waiting", why="checks_passed", sha=sha)
        self.set_stage(t, w, "done")
        w.pop("stage_event", None)
        return {"event": "checks_passed", "task": t.id, "pr": pr}, {}

    def ready(self, t, w, snap, sha, ev, settings):
        """`ready` once per head SHA: a done task's PR with its checks green on that head and its approval
        satisfied. It names the effective merge policy; with `never` it is a notice. The PR stays watched
        for `merged`."""
        if not sha or w.get("ready_notified_sha") == sha or ev["result"] != "passed":
            return None
        if snap.get("merge_state") == "DIRTY" or not approval_satisfied(snap, settings["approval"]):
            return None
        policy = tasks.effective_merge(t.get("merge"), settings["merge"]["policy"])
        self.log(t, event="ready", sha=sha, effective_merge=policy)
        return ({"event": "ready", "task": t.id, "pr": t.get("pr"), "sha": sha, "effective_merge": policy},
                {"ready_notified_sha": sha})

    def queued(self, t, w, snap, sha):
        """A PR hsk merge enqueued: `dequeued` once per head SHA when it left the queue after its last push
        without a merge; the stage becomes fix_needed."""
        tag = "dequeued:%s" % sha
        if not snap.get("dequeued") or tag in (w.get("handled_shas") or []):
            return None
        event = {"event": "dequeued", "task": t.id, "pr": t.get("pr")}
        self.log(t, event="dequeued", stage="fix_needed", was="queued", sha=sha)
        w["stage"] = "fix_needed"
        w["stage_event"] = dict(event, sha=sha)
        return event, {"handled_shas": tag}

    def guard(self, t, snap, sha, event, mark, settings):
        """The fix event, or `ask` in its place (once per head SHA: after that, nothing until the person
        answers): kind checks_failed when pr.toml says `[checks] on_fail = "ask"`, else kind
        push_clears_approval on an approved PR a push would clear."""
        if event.get("event") not in ("checks_failed", "pr_rule_failed"):
            return event, mark
        pr = t.get("pr")
        ask_fail = event.get("event") == "checks_failed" and settings["checks"]["on_fail"] == "ask"
        guarded = push_guarded(snap, forges.forge_for(pr), pr, settings["approval"])
        if not (ask_fail or guarded):
            return event, mark
        tag = "ask:%s" % sha
        if tag in (read_sidecar(self.tf, t).get("handled_shas") or []):
            return None
        kind = "checks_failed" if ask_fail else "push_clears_approval"
        self.log(t, event="ask", kind=kind, sha=sha)
        marks = dict(mark or {})
        marks["handled_shas"] = [x for x in [marks.get("handled_shas"), tag] if x]
        return (ask_failed_event(t, pr, snap, event, guarded) if ask_fail else ask_event(t, pr, snap)), marks

    def pending_line(self, active):
        rows = []
        for t in active:
            w = read_sidecar(self.tf, t)
            rows.append({"task": t.id, "stage": w.get("stage"), "summary": w.get("summary")})
        return {"event": "pending", "tasks": rows}

    def run(self, once=False):
        event = self.deliver_pending()
        if event:
            out(event)
            return 0
        while True:
            active = self.active()
            if not active:
                out({"event": "none"})
                return 0
            now = time.monotonic()
            due = active if once else [t for t in active if self.pace.get(t.id, {}).get("due", 0.0) <= now]
            found = []
            for t in due:
                r = self.poll(self.task(t.id))
                if r:
                    found.append((self.task(t.id), r[0], r[1]))
            if found:
                self.deliver(found)
                return 0
            if once:
                out(self.pending_line(self.active()))
                return 0
            self.load()
            wake = min((self.pace.get(t.id, {}).get("due", 0.0) for t in self.active()), default=now)
            time.sleep(max(0.0, wake - time.monotonic()))
            self.load()
