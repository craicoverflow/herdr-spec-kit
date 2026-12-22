"""hsk watch: a zero-token PR watcher. It polls each waiting task's PR, decides its checks with one strict
rule (an empty check list never passes), records the result and exits on the first event that needs the
coordinator. It never starts an agent and never touches a git checkout. Standard library only.

Watched: tasks with a `pr` whose status is `waiting`, or `done` without `merged`, and a forge adapter
(`forges.forge_for`); any other PR is left to the person.

Sidecar `plans/<prefix>-handoffs/.T<n>.watch.json` (written atomically): `head_sha`, `head_seen_at`,
`merge_seen_at`, `stage` (checks, pr_rule, fix_needed, done, queued, main_ci, merged), `fix_rounds`,
`extra_fix_rounds`, `handled_shas` (also `ask:<sha>`, `ask:conflict:<sha>`, `dequeued:<sha>` and
`assessed:<bot>:<sha>`), `handled_comments`, `handled_reviews`, `rerun_shas`, `ready_notified_sha`, `awaiting_approval_sha`,
`on_ready_sha`, `no_checks_alerted_sha`, `on_merged_sha`, `rule_recheck` (set by hsk settle: the next pr.md
turn re-checks a fix round that pushed nothing), `summary`, `polled_at`,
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
blocks (`head_moved`; the new SHA is not taken); a DIRTY merge state on a PR that is not in the merge
queue emits `conflict` and sets the stage to fix_needed (a done task goes back to waiting), so a fix round
resolves it and no `checks_passed` or `ready` comes while it lasts. When the PR stops conflicting without a
round, the stage goes back to checks.

Check policy (pr.toml, via tasks.pr_toml, re-read every poll): `[checks] require` picks the checks that count
(`evaluate`); `[timing]` stage durations set each PR's poll backoff ceiling (`stage_ceiling`).

Approval guard: a `checks_failed` or `conflict` (or a repeated `pr_rule_failed`) on a PR that is already approved, where a
push would clear the approval (`cleared_by_push`), emits `ask` (`push_clears_approval`) instead, once per
head SHA; `hsk fix --yes` on the person's yes goes on from there. pr.toml's `[approval] cleared_by_push`
overrides the forge's rules. With `[checks] on_fail = "ask"`, every `checks_failed` or `conflict` becomes
an `ask` of that kind, once per head SHA, and `hsk fix` refuses without `--yes`.

Ready: a `done` task's PR whose checks pass on the current head and whose approval is satisfied (pr.toml's
`[approval] require`: "forge" waits for `approved`, "none" does not) emits `ready` with the task's
`effective_merge` (capped by `tasks.merge_cap`), once per head SHA (`ready_notified_sha`), for every policy; the PR stays watched for `merged`.
When a cap lowered it, the event also has `merge_reason`. Before the first `ready` of a `verify check:` task
the card runs once with `--phase before` (at most 300 s), recorded as `trial` and in a `trial` event.
Clean but not approved: `awaiting_approval` once per head SHA. `[hooks] on_ready` runs once per head SHA when
it first reaches the clean state; a failure is `on_ready_failed`, and a head that moves while it runs kills it.

Bot assessment: with pr.toml's `[approval] assessment_pattern`, each bot's latest review on the head is read
for a risk `level` (the last match; `unknown` when none): `bot_assessed` once per bot and head SHA, and a
`medium` or `high` level is feedback like `CHANGES_REQUESTED`.

Merge queue: after `hsk merge` enqueues a PR (stage `queued`), the summary carries its queue entry (state,
position, eta) and a `RemovedFromMergeQueueEvent` after the last push emits `dequeued`, once per head SHA,
setting the stage to `fix_needed`. A merge from the queue is recorded as `merged` like any other. A done
task's PR found in the queue that the kit did not enqueue is recorded the same way (stage `queued`) and
emits `enqueued` once per head instead of `ready`.

One watcher per run: without `--once`, `hsk watch` holds runs/<key>/watch.lock; a second one prints
`already_watching` and exits, so the coordinator may start one at every stop.

Delivery: a once-only mark (`handled_shas`, `no_checks_alerted_sha`, ...) means "the event reached the
caller", so it is set only for the event actually printed. Other events found in the same poll wait in
`pending_events`, and the next `hsk watch` prints one of them first, before polling.
"""

import contextlib
import fcntl
import hashlib
import io
import json
import os
import re
import shlex
import signal
import subprocess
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
SUBMITTED_REVIEWS = ("APPROVED", "CHANGES_REQUESTED", "COMMENTED")
HOOK_TIMEOUT = 60
HOOK_HEAD_CHECK = 10.0  # seconds between head checks while on_ready runs (scaled down by HSK_WATCH_POLL)
HOOK_STOPPED = "stopped: the PR's head moved"
RISK_LEVELS = ("low", "medium", "high")
TRIAL_TIMEOUT = 300  # seconds a check card may take before the first `ready`
TRIAL_REASONS = {"pass": "check passes before the change, proves nothing", "unknown": "cannot evaluate"}
FLOOR, MAX_CEILING = 30.0, 900.0
# Stage -> its [timing] key; any other stage: "checks".
STAGE_TIMING = {"bot_review": "bot_review", "done": "approval", "queue": "queue", "queued": "queue",
                "main_ci": "main_ci"}
LIST_MARKS = ("handled_shas", "handled_comments", "handled_reviews", "rerun_shas")
REPEATED = ("pr_rule", "fix_needed")
REVIEW_WORDS = {"REVIEW_REQUIRED": "review required", "APPROVED": "approved",
                "CHANGES_REQUESTED": "changes requested"}


def login_key(login):
    s = (login or "").strip()
    return s[:-5] if s.endswith("[bot]") else s


def thread_key(th):
    return th.get("url") or "%s:%s:%s:%s" % (th.get("author") or "", th.get("path") or "",
                                             th.get("line") or "", (th.get("body") or "")[:80])


def review_key(rv):
    """A review-body finding's key: its URL, else its author and the start of its body."""
    return rv.get("url") or "%s:%s" % (rv.get("author") or rv.get("login") or "", (rv.get("body") or "")[:80])


def reviews_of(snap):
    return snap.get("all_reviews") if snap.get("all_reviews") is not None else (snap.get("reviews") or [])


def latest_bot_reviews(snap, sha, bots):
    """The latest review on `sha` of each bot in scope, in first-seen order: the listed [approval] bots, or
    with none listed any bot author (whose review may also carry no commit)."""
    listed = {login_key(b) for b in bots or []}
    latest, order = {}, []
    for r in reviews_of(snap):
        login = r.get("login")
        if not login:
            continue
        key = login_key(login)
        if not (key in listed or r.get("bot")) or (listed and key not in listed):
            continue
        c = r.get("commit")
        if c == sha or (c is None and not listed):
            if key not in latest:
                order.append(key)
            latest[key] = r
    return [(key, latest[key]) for key in order]


def assessment(body, pattern):
    """The risk level in a review body under pr.toml's `[approval] assessment_pattern`: the `level` group of
    the last match (so a body quoting an earlier rating reads right), lower-cased; `unknown` when nothing
    matches or the level is not low, medium or high."""
    level = None
    for m in re.finditer(pattern, body or ""):
        level = m.group("level")
    level = (level or "").strip().lower()
    return level if level in RISK_LEVELS else "unknown"


def missing_bots(snap, sha, bots):
    """Configured [approval] bots that have no submitted review on `sha` yet."""
    if not bots:
        return []
    seen = {login_key(r.get("login")) for r in reviews_of(snap)
            if r.get("commit") == sha and r.get("state") in SUBMITTED_REVIEWS and r.get("login")}
    return [b for b in bots if login_key(b) not in seen]


def kill_group(p):
    try:
        os.killpg(p.pid, signal.SIGKILL)
    except OSError:
        pass
    p.communicate()


def run_hook(cmd, cwd, values, stop=None, every=HOOK_HEAD_CHECK):
    """Run a pr.toml command ([hooks], [approval.rerequest]) with shell-quoted placeholders and a 60s cap.
    Returns None on exit 0, else a one-line reason. With `stop`, a callable asked every `every` seconds while
    the command runs: when it says True, the command and its children are killed and HOOK_STOPPED returned."""
    for k, v in values.items():
        cmd = cmd.replace("{%s}" % k, shlex.quote(str(v or "")))
    try:
        p = subprocess.Popen(cmd, shell=True, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                             stdin=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        return str(e)
    deadline = time.monotonic() + HOOK_TIMEOUT
    while True:
        left = deadline - time.monotonic()
        try:
            stdout, stderr = p.communicate(timeout=max(0.0, min(every, left) if stop else left))
            break
        except subprocess.TimeoutExpired:
            if time.monotonic() >= deadline:
                kill_group(p)
                return "timed out after %ds" % HOOK_TIMEOUT
            if stop():
                kill_group(p)
                return HOOK_STOPPED
    if p.returncode == 0:
        return None
    tail = (stderr or stdout or "").strip().splitlines()
    return "exit %d%s" % (p.returncode, (": " + tail[-1][:200]) if tail else "")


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


def fix_cap(settings, w):
    """The fix rounds a task may use: pr.toml's cap plus those the person granted (sidecar w)."""
    return settings["checks"]["max_fix_rounds"] + int(w.get("extra_fix_rounds") or 0)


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


def ask_feedback_event(t, pr, snap, event, guarded):
    nt = len(event.get("threads") or [])
    nr = len(event.get("reviews") or [])
    parts = []
    if nt:
        parts.append("%d review thread%s" % (nt, "" if nt == 1 else "s"))
    if nr:
        parts.append("%d review%s requesting changes" % (nr, "" if nr == 1 else "s"))
    what = " and ".join(parts) or "review feedback"
    say = ("PR #%s has %s, and pr.toml says ask before a fix round (on_fail = \"ask\")."
           % (snap.get("number"), what))
    if guarded:
        say += " It is approved, and a fix push clears the approval."
    say += " Ask the person; on their yes, run hsk fix %s --yes." % t.id
    return {"event": "ask", "kind": "feedback_found", "task": t.id, "pr": pr,
            "threads": event.get("threads") or [], "reviews": event.get("reviews") or [], "say": say}


def ask_conflict_event(t, pr, snap, event, guarded):
    say = ("PR #%s conflicts with %s, and pr.toml says ask before a fix round (on_fail = \"ask\")."
           % (snap.get("number"), event.get("base") or "its base branch"))
    if guarded:
        say += " It is approved, and a fix push clears the approval."
    say += " Ask the person; on their yes, run hsk fix %s --yes." % t.id
    return {"event": "ask", "kind": "conflict", "task": t.id, "pr": pr, "say": say}


def ask_event(t, pr, snap, event=None):
    kind_ev = (event or {}).get("event")
    if kind_ev == "feedback_found":
        what = "has review feedback"
    elif kind_ev == "pr_rule_failed":
        what = "failed its pr.md rule"
    elif kind_ev == "conflict":
        what = "conflicts with %s" % (event.get("base") or "its base branch")
    else:
        what = "its checks failed"
    say = ("PR #%s is approved and %s. A fix push clears the approval. Ask the person; on their "
           "yes, run hsk fix %s --yes." % (snap.get("number"), what, t.id))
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

    def repo_abs(self, t):
        return self.tf.repo_abs(t.get("repo")) or self.tf.dir

    def repo_cwd(self, t):
        p = self.repo_abs(t)
        return p if os.path.isdir(p) else self.tf.dir

    def hook_values(self, t, pr, head_sha="", merge_sha=""):
        return {"task": t.id, "repo": self.repo_abs(t), "pr": pr, "head_sha": head_sha or "",
                "merge_sha": merge_sha or "", "tasks_file": self.tf.path}

    def run_on_ready(self, t, w, pr, sha, settings):
        """`[hooks] on_ready` once per head SHA. While it runs the head is checked every few seconds: when it
        moves, the hook is killed (`on_ready_stopped`) and the next head starts a new run. Returns "stopped",
        an `on_ready_failed` event (its exit status in `why`), or None when it passed or did not run."""
        cmd = settings["hooks"]["on_ready"]
        if not cmd or w.get("on_ready_sha") == sha:
            return None
        w["on_ready_sha"] = sha
        forge = forges.forge_for(pr)

        def moved():
            try:
                head = forge.pr(pr).get("head_sha")
            except forges.ForgeError:
                return False
            return bool(head) and head != sha
        every = HOOK_HEAD_CHECK * min(1.0, max(self.floor / FLOOR, 0.1))
        why = run_hook(cmd, self.repo_cwd(t), self.hook_values(t, pr, head_sha=sha), stop=moved, every=every)
        if why == HOOK_STOPPED:
            self.log(t, event="on_ready_stopped", pr=pr, sha=sha)
            return "stopped"
        if why:
            self.log(t, event="on_ready_failed", pr=pr, sha=sha, why=why)
            num = forges.parse_url(pr)[3] if forges.parse_url(pr) else "?"
            say = ("PR #%s's [hooks] on_ready failed on `%s`: %s. The watch goes on; check the hook."
                   % (num, sha[:7], why))
            return {"event": "on_ready_failed", "task": t.id, "pr": pr, "sha": sha, "why": why, "say": say}
        self.log(t, event="on_ready", pr=pr, sha=sha)
        return None

    def on_demand_ready(self, tid):
        """`hsk on-ready`: run `[hooks] on_ready` now on the PR's current head, whatever ran before.
        Returns the event."""
        t = self.task(tid)
        pr = t and t.get("pr")
        forge = forges.forge_for(pr) if pr else None
        if forge is None:
            raise tasks.Usage("%s has no PR the kit can read" % tid)
        settings = tasks.pr_toml(self.tf, t)[0]
        if not settings["hooks"]["on_ready"]:
            raise tasks.Usage("no [hooks] on_ready in pr.toml")
        try:
            sha = forge.pr(pr).get("head_sha")
        except forges.ForgeError as e:
            raise tasks.Usage(str(e))
        hook = self.run_on_ready(t, {}, pr, sha, settings)
        if hook == "stopped":
            raise tasks.Usage("on_ready %s; run it again" % HOOK_STOPPED)
        # Read the sidecar only now: a running watch may have written it while the hook ran.
        w = read_sidecar(self.tf, t)
        w["on_ready_sha"] = sha
        write_sidecar(self.tf, t, w)
        if hook:
            return hook
        say = "[hooks] on_ready ran for %s's PR on `%s`." % (tid, (sha or "?")[:7])
        return {"event": "on_ready", "task": tid, "pr": pr, "sha": sha, "say": say}

    def run_on_merged(self, t, w, pr, merge_sha, settings):
        cmd = settings["hooks"]["on_merged"]
        mark = merge_sha or pr
        if not cmd or w.get("on_merged_sha") == mark:
            return
        w["on_merged_sha"] = mark
        why = run_hook(cmd, self.repo_cwd(t), self.hook_values(t, pr, merge_sha=merge_sha))
        if why:
            self.log(t, event="on_merged_failed", pr=pr, sha=merge_sha, why=why)
        else:
            self.log(t, event="on_merged", pr=pr, sha=merge_sha)

    def maybe_rerequest(self, t, w, pr, snap, sha, settings):
        """Run [approval.rerequest."<bot>"] cmd once per new head after a fix push."""
        if not sha or snap.get("state") != "OPEN":
            return
        if not ((w.get("fix_rounds") or 0) > 0 or w.get("kit_pushed_sha") == sha):
            return
        rereq = settings["approval"].get("rerequest") or {}
        if not rereq:
            return
        reviewed = {login_key(r.get("login")) for r in reviews_of(snap)
                    if r.get("commit") == sha and r.get("state") in SUBMITTED_REVIEWS and r.get("login")}
        done = w.setdefault("rerequested_shas", [])
        for bot, spec in rereq.items():
            cmd = (spec or {}).get("cmd")
            tag = "%s:%s" % (login_key(bot), sha)
            if not cmd or tag in done:
                continue
            done.append(tag)
            if login_key(bot) in reviewed:
                continue
            why = run_hook(cmd, self.repo_cwd(t), self.hook_values(t, pr, head_sha=sha))
            if why:
                self.log(t, event="rerequest_failed", bot=bot, sha=sha, why=why)
            else:
                self.log(t, event="rerequest", bot=bot, sha=sha)

    def block_unreadable(self, t, w, pr, snap, sha, why, detail):
        was = t.get("status")
        self.tset(t.id, status="blocked")
        self.log(t, status="blocked", was=was, why=why, detail=detail, sha=sha)
        num = snap.get("number") or (forges.parse_url(pr) or (None, None, None, "?"))[3]
        say = ("PR #%s blocked (%s): %s. Check permissions and the PR, then run hsk resume."
               % (num, why, detail))
        return {"event": "blocked", "task": t.id, "pr": pr, "sha": sha, "why": why, "say": say}, {}

    def wait_bots(self, t, w, pr, snap, sha, ev, settings):
        """Check review readability and [approval] bots on `sha`: ("clean", None), ("waiting", None) or
        ("event", (event, mark))."""
        if snap.get("reviews_error"):
            return "event", self.block_unreadable(t, w, pr, snap, sha, "unreadable_reviews", snap["reviews_error"])
        bots = settings["approval"]["bots"]
        if not bots:
            return "clean", None
        missing = missing_bots(snap, sha, bots)
        if not missing:
            return "clean", None
        w["summary"] = self.summary(snap, ev, waiting_bots=missing)
        if w.get("bot_seen_sha") != sha:
            w["bot_seen_sha"] = sha
            w["bot_seen_at"] = stamp()
        if t.get("status") == "waiting":
            self.set_stage(t, w, "bot_review")
        if w.get("bot_timeout_sha") == sha:
            return "waiting", None
        seen = tasks.parse_time(w.get("bot_seen_at") or w.get("head_seen_at"))
        limit = settings["timing"]["bot_review"]
        if seen is None or (tasks.now_utc() - seen).total_seconds() < limit:
            return "waiting", None
        was = t.get("status")
        self.tset(t.id, status="blocked")
        self.log(t, status="blocked", was=was, why="bot_timeout", bots=missing, sha=sha)
        say = ("PR #%s has no review on %s from %s for %s ([timing] bot_review). Check the bot, then run hsk resume."
               % (snap.get("number"), (sha or "?")[:7], ", ".join(missing), duration_text(limit)))
        return ("event", ({"event": "bot_timeout", "task": t.id, "pr": pr, "sha": sha, "bots": missing, "say": say},
                          {"bot_timeout_sha": sha}))

    def assess_bots(self, t, w, pr, snap, sha, settings):
        """With `[approval] assessment_pattern`, `bot_assessed` once per bot and head SHA: the risk level read
        from the bot's latest review body on `sha`, with the line the coordinator tells the person. Returns
        (event, mark) or None. A medium or high level is also feedback (check_feedback)."""
        pattern = settings["approval"].get("assessment_pattern")
        if not pattern:
            return None
        done = w.get("handled_shas") or []
        for key, r in latest_bot_reviews(snap, sha, settings["approval"]["bots"]):
            tag = "assessed:%s:%s" % (key, sha)
            if tag in done:
                continue
            level = assessment(r.get("body"), pattern)
            bot, short, num = r.get("login"), sha[:7], snap.get("number")
            if level == "low":
                say = "%s rated risk low on `%s` (PR #%s)." % (bot, short, num)
                if settings["approval"]["require"] == "forge" and not approved(snap):
                    say += " Approval is still needed before ready."
            elif level in ("medium", "high"):
                say = "%s rated risk %s on `%s` (PR #%s)" % (bot, level, short, num)
                if settings["approval"]["feedback"] in ("bots", "all"):
                    say += ": that counts as review feedback, so a fix round follows."
                else:
                    say += ". [approval] feedback leaves bot reviews out, so no fix round follows: check it."
            else:
                say = "%s's review on `%s` (PR #%s) has no risk rating. Check it." % (bot, short, num)
            self.log(t, event="bot_assessed", bot=bot, level=level, sha=sha)
            return ({"event": "bot_assessed", "task": t.id, "pr": pr, "sha": sha, "bot": bot, "level": level,
                     "review": r.get("url"), "say": say}, {"handled_shas": tag})
        return None

    def check_feedback(self, t, w, forge, pr, snap, sha, settings, top):
        """Check [approval] feedback on `sha`: ("clean", None), ("rate_limited", None),
        ("waiting_fix", None), ("awaiting_resolve", threads) or ("event", (event, mark))."""
        mode = settings["approval"]["feedback"]
        if mode == "none":
            return "clean", None
        if snap.get("reviews_error"):
            return "event", self.block_unreadable(t, w, pr, snap, sha, "unreadable_reviews", snap["reviews_error"])
        try:
            threads = forge.review_threads(pr)
        except forges.RateLimited as e:
            self.pace_after(t, retry_after=e.retry_after, ceiling=top)
            return "rate_limited", None
        except forges.ForgeError as e:
            return "event", self.block_unreadable(t, w, pr, snap, sha, "unreadable_threads", str(e))
        tkey = hashlib.sha1(json.dumps(threads or [], sort_keys=True).encode()).hexdigest()
        if w.get("threads_key") != tkey:
            self.note(w, "threads_key", tkey)
            p = self.pace.get(t.id)
            if p is not None:
                p["interval"] = self.floor
                p["due"] = time.monotonic() + self.floor
        listed_bots = {login_key(b) for b in settings["approval"]["bots"]}
        handled = set(w.get("handled_comments") or [])
        replied = set(w.get("handled_reviews") or [])
        actionable_threads = []
        awaiting_human = []
        for th in (threads or []):
            is_listed = login_key(th.get("author")) in listed_bots
            is_bot = is_listed or bool(th.get("bot"))
            if is_bot:
                # A bot thread a reply-only fix round answered (settle_fix marks it) needs no further round.
                if thread_key(th) in handled:
                    continue
                if mode in ("bots", "all") and (is_listed if listed_bots else True):
                    actionable_threads.append(th)
            elif mode in ("humans", "all"):
                if thread_key(th) in handled:
                    awaiting_human.append(th)
                else:
                    actionable_threads.append(th)
        bot_reviews = []
        pattern = settings["approval"].get("assessment_pattern")
        if mode in ("bots", "all"):
            for key, r in latest_bot_reviews(snap, sha, settings["approval"]["bots"]):
                has_thread = any(login_key(th.get("author")) == key for th in actionable_threads)
                level = assessment(r.get("body"), pattern) if pattern else None
                if not (r.get("state") == "CHANGES_REQUESTED" or level in ("medium", "high")):
                    continue
                if (r.get("body") or "").strip() or not has_thread:
                    item = {"author": r.get("login"), "bot": True, "body": r.get("body") or "", "url": r.get("url")}
                    if review_key(item) in replied:
                        continue
                    if level:
                        item["bot_assessment"] = level
                    bot_reviews.append(item)
        if actionable_threads or bot_reviews:
            fb_hash = hashlib.sha1(json.dumps([actionable_threads, bot_reviews],
                                              sort_keys=True).encode()).hexdigest()[:12]
            tag = "feedback:%s:%s" % (fb_hash, sha)
            if tag in (w.get("handled_shas") or []):
                return "waiting_fix", None
            event = {"event": "feedback_found", "task": t.id, "pr": pr, "sha": sha,
                     "threads": actionable_threads, "reviews": bot_reviews}
            if t.get("status") == "done":
                self.tset(t.id, status="waiting")
                self.log(t, status="waiting", was="done", why="feedback_found", sha=sha)
            else:
                self.log(t, event="feedback_found", sha=sha)
            self.set_stage(t, w, "fix_needed")
            w["stage_event"] = event
            return "event", self.guard(t, snap, sha, event, {"handled_shas": tag}, settings)
        if awaiting_human:
            return "awaiting_resolve", awaiting_human
        return "clean", None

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
                 snap.get("reviews"), snap.get("all_reviews"), snap.get("reviews_error")]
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

    def summary(self, snap, ev, waiting_bots=None):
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
        if waiting_bots:
            parts.append("waiting for %s" % ", ".join(str(b) for b in waiting_bots))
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
        for key in ("base_ref", "head_ref"):  # for hsk diff; kept once the PR is merged
            if isinstance(snap.get(key), str) and snap[key]:
                w[key] = snap[key]
        sha = snap.get("head_sha")
        ev = evaluate(snap.get("contexts"), settings["checks"]["require"])
        w["summary"] = self.summary(snap, ev)
        w["polled_at"] = stamp()
        self.note(w, "snap_key", self.snapshot_key(snap))
        found = self.outcome(t, w, snap, sha, settings)
        stage = w["stage"]
        if not found and t.get("status") == "waiting":
            self.maybe_rerequest(t, w, pr, snap, sha, settings)
        if found or t.get("status") not in ("waiting", "done"):
            pass  # merged, closed, head moved or a conflict: that event goes first
        elif t.get("status") == "waiting" and stage in REPEATED:
            # Found by an earlier call: repeat it only once its repo has no running agent.
            if w.get("stage_event") and not self.repo_busy(t) and not w.get("pending_events"):
                found = self.guard(t, snap, sha, w["stage_event"], {}, settings)
        elif t.get("status") == "waiting" and stage in ("checks", "bot_review"):
            found = self.decide(t, w, snap, sha, ev, settings, top)
        elif t.get("status") == "done" and snap.get("queue") and stage != "queued":
            found = self.joined_queue(t, w, sha)
        elif t.get("status") == "done" and stage == "queued":
            found = self.queued(t, w, snap, sha)
        elif t.get("status") == "done":
            found = self.ready(t, w, snap, sha, ev, settings, top)
        write_sidecar(self.tf, t, w)
        return found

    def outcome(self, t, w, snap, sha, settings):
        """What happened to the PR besides its checks: merged, closed, a new head or a conflict.
        Returns (event, mark) for the coordinator, or None to go on to the checks."""
        pr = t.get("pr")
        state = snap.get("state")
        if state == "MERGED":
            if w.get("stage") == "main_ci":
                return self.main_ci(t, w)
            return self.merged(t, w, snap, settings)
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
                w["kit_pushed_sha"] = sha
                for k in ("expect_new_head", "stage_event", "bot_seen_at", "bot_seen_sha", "bot_timeout_sha"):
                    w.pop(k, None)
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
        known = w.get("stage") == "fix_needed" and (w.get("stage_event") or {}).get("event") == "conflict"
        merge_state = snap.get("merge_state")
        if merge_state == "DIRTY" and not snap.get("queue"):
            # A known conflict is repeated like any other fix_needed event (poll).
            return None if known else self.conflict(t, w, snap, sha, settings)
        if known and merge_state not in (None, "DIRTY", "UNKNOWN"):
            # The base branch moved and the conflict went away: there is nothing left to fix.
            self.set_stage(t, w, "checks")
            w.pop("stage_event", None)
        return None

    def conflict(self, t, w, snap, sha, settings):
        """A PR that conflicts with its base branch needs a fix round, whatever its checks said: a push has to
        resolve it and start them again. Returns (event, mark), or None once the person was asked."""
        event = {"event": "conflict", "task": t.id, "pr": t.get("pr"), "sha": sha, "base": snap.get("base_ref")}
        self.log(t, event="conflict", sha=sha)
        if t.get("status") == "done":
            self.tset(t.id, status="waiting")
            self.log(t, status="waiting", was="done", why="conflict", sha=sha)
        self.set_stage(t, w, "fix_needed")
        w["stage_event"] = event
        return self.guard(t, snap, sha, event, {}, settings)

    def merged(self, t, w, snap, settings):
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
        self.log(t, event="merged", pr=t.get("pr"), sha=snap.get("merge_sha"))
        self.run_on_merged(self.task(t.id), w, t.get("pr"), snap.get("merge_sha"), settings)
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
        self.log(t, event="merged", pr=pr, sha=sha)
        w["stage"] = "merged"
        self.run_on_merged(self.task(t.id), w, pr, sha, settings)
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

    def decide(self, t, w, snap, sha, ev, settings, top):
        pr = t.get("pr")
        if ev["result"] == "pending":
            if w.get("stage") == "bot_review":
                self.set_stage(t, w, "checks")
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
        bstate, bev = self.wait_bots(t, w, pr, snap, sha, ev, settings)
        if bstate == "event":
            return bev
        if bstate != "clean":
            return None
        found = self.assess_bots(t, w, pr, snap, sha, settings)
        if found:
            return found
        fstate, fev = self.check_feedback(t, w, forges.forge_for(pr), pr, snap, sha, settings, top)
        if fstate == "event":
            return fev
        if fstate not in ("clean", "awaiting_resolve"):
            return None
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

    def trial(self, t):
        """Run a `verify check:` task's card once, before its first `ready`, and record the result as `trial`.
        Returns why the card could not run, else None."""
        why = None
        try:
            _, out = call_tasks(tasks.cmd_verify, tasks.TasksFile(self.path), t.id, TRIAL_TIMEOUT, "before")
            result = out.get("result")
            if result == "refused":
                why = out.get("why")
        except tasks.Usage as e:
            result, why = "unknown", str(e)
        if result not in ("pass", "fail"):
            result = "unknown"
        self.tset(t.id, trial=result)
        self.log(t, event="trial", result=result, reason=why or TRIAL_REASONS.get(result))
        return why

    def ready(self, t, w, snap, sha, ev, settings, top):
        """`ready` once per head SHA: a done task's PR with its checks green on that head, bots clean, no
        unresolved in-scope threads, and its approval satisfied. `[hooks] on_ready` runs once per head SHA
        when that head first reaches the clean state, before the merge decision. Clean but not approved:
        `awaiting_approval` once per head SHA."""
        pr = t.get("pr")
        if not sha or snap.get("state") != "OPEN" or ev["result"] != "passed" or snap.get("merge_state") == "DIRTY":
            return None
        bstate, bev = self.wait_bots(t, w, pr, snap, sha, ev, settings)
        if bstate == "event":
            return bev
        if bstate != "clean":
            return None
        found = self.assess_bots(t, w, pr, snap, sha, settings)
        if found:
            return found
        fstate, fev = self.check_feedback(t, w, forges.forge_for(pr), pr, snap, sha, settings, top)
        if fstate == "event":
            return fev
        if fstate != "clean":
            return None
        hook = self.run_on_ready(t, w, pr, sha, settings)
        if hook == "stopped":
            return None  # the head moved: the next poll takes it, and its own on_ready run
        if hook:
            return hook, {}
        if w.get("ready_notified_sha") == sha:
            return None
        if not approval_satisfied(snap, settings["approval"]):
            if w.get("awaiting_approval_sha") == sha:
                return None
            decision = REVIEW_WORDS.get(snap.get("review_decision") or "") or "no approving review"
            bots = settings["approval"]["bots"]
            clean = "its checks passed" + (" and %s reviewed it" % ", ".join(bots) if bots else "")
            say = ("PR #%s waits for approval on `%s`: %s, and [approval] require = \"forge\" needs an approving "
                   "review on the forge (now: %s)." % (snap.get("number"), sha[:7], clean, decision))
            self.log(t, event="awaiting_approval", sha=sha)
            return ({"event": "awaiting_approval", "task": t.id, "pr": pr, "sha": sha,
                     "review_decision": snap.get("review_decision") or None, "say": say},
                    {"awaiting_approval_sha": sha})
        why = None
        if (t.get("verify") or "").startswith("check:") and not t.get("trial") and not t.get("merged"):
            why = self.trial(t)
            t = self.task(t.id)
        cap, reason = tasks.merge_cap(self.tf, t)
        policy = tasks.effective_merge(t.get("merge"), settings["merge"]["policy"], cap)
        lowered = {}
        if policy != tasks.effective_merge(t.get("merge"), settings["merge"]["policy"]):
            # A refusal's own words beat the cap's "cannot evaluate", unless the card caps lower still.
            lowered["merge_reason"] = why if why and cap == "ask" else reason
        self.log(t, event="ready", sha=sha, effective_merge=policy, **lowered)
        return (dict({"event": "ready", "task": t.id, "pr": pr, "sha": sha, "effective_merge": policy}, **lowered),
                {"ready_notified_sha": sha})

    def joined_queue(self, t, w, sha):
        """A done task's PR that someone else put in the merge queue: stage `queued`, and `enqueued` once
        per head SHA."""
        self.set_stage(t, w, "queued")
        tag = "enqueued:%s" % sha
        if tag in (w.get("handled_shas") or []):
            return None
        self.log(t, event="enqueued", sha=sha)
        say = ("%s's PR is in the merge queue, put there outside the kit: there is nothing to merge."
               % t.id)
        return {"event": "enqueued", "task": t.id, "pr": t.get("pr"), "say": say}, {"handled_shas": tag}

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
        """The fix event, or `ask` in its place (once per head SHA / feedback batch: after that, nothing
        until the person answers): kind checks_failed, conflict or feedback_found when pr.toml says
        `[checks] on_fail = "ask"`, else kind push_clears_approval on an approved PR a push would clear."""
        kind_ev = event.get("event")
        if kind_ev not in ("checks_failed", "pr_rule_failed", "feedback_found", "conflict"):
            return event, mark
        pr = t.get("pr")
        ask_fail = kind_ev in ("checks_failed", "feedback_found", "conflict") and settings["checks"]["on_fail"] == "ask"
        guarded = push_guarded(snap, forges.forge_for(pr), pr, settings["approval"])
        if not (ask_fail or guarded):
            return event, mark
        if kind_ev == "feedback_found":
            fb_hash = hashlib.sha1(json.dumps([event.get("threads") or [], event.get("reviews") or []],
                                              sort_keys=True).encode()).hexdigest()[:12]
            tag = "ask:fb:%s:%s" % (fb_hash, sha)
        elif kind_ev == "conflict":
            tag = "ask:conflict:%s" % sha
        else:
            tag = "ask:%s" % sha
        if tag in (read_sidecar(self.tf, t).get("handled_shas") or []):
            return None
        kind = kind_ev if ask_fail else "push_clears_approval"
        self.log(t, event="ask", kind=kind, sha=sha)
        marks = dict(mark or {})
        existing = marks.get("handled_shas")
        flat = list(existing) if isinstance(existing, list) else ([existing] if existing else [])
        if tag not in flat:
            flat.append(tag)
        marks["handled_shas"] = flat
        if ask_fail and kind_ev == "feedback_found":
            out_ev = ask_feedback_event(t, pr, snap, event, guarded)
        elif ask_fail and kind_ev == "conflict":
            out_ev = ask_conflict_event(t, pr, snap, event, guarded)
        elif ask_fail:
            out_ev = ask_failed_event(t, pr, snap, event, guarded)
        else:
            out_ev = ask_event(t, pr, snap, event)
        return out_ev, marks

    def pending_line(self, active):
        rows = []
        for t in active:
            w = read_sidecar(self.tf, t)
            rows.append({"task": t.id, "stage": w.get("stage"), "summary": w.get("summary")})
        return {"event": "pending", "tasks": rows}

    def run(self, once=False):
        if once:
            return self.follow(True)
        folder = ledger.run_dir(self.key)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "watch.lock"), "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                out({"event": "already_watching"})
                return 0
            return self.follow(False)

    def follow(self, once):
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
            # Wake at least every floor: a task another command set waiting is picked up without its delay.
            time.sleep(min(self.floor, max(0.0, wake - time.monotonic())))
            self.load()
