#!/usr/bin/env python3
"""Read and update a herdr-spec-kit tasks file (plans/<prefix>-tasks.md).

A task line may carry an optional `effort <level>` segment (planner-written, any tier). `attempts` records
each attempt as `<tier>` or `<tier>:<effort>`, so cost can be reviewed afterwards.

A task line may also carry `advisor <model>` and `kind <label>`. `lint` reads each brief's `## Sizing` card
(`D0 S0 V1 R0 N0 C0 → haiku:medium · advisor none`, and an optional `override: <reason>`) and checks the line
against the card and the card against a fixed mapping; a missing card only warns.

Under the card, `context: <n>k` is the planner's estimate of the tokens the task adds to its worker's context. It
changes no tier, effort or advisor. `lint --plan` adds each worker group's estimates, as the hand-over would carry
them, and warns about a task or a group over `[workers] carry_max_pct` (and `carry_max_tokens` on Haiku), and
about a missing line while the file is a draft. These are only warnings: they change neither the exit code nor
`review_required`.

A task line may carry one `verify` segment, a check that runs after the PR is merged: `verify cmd:<command>`,
or `verify check:<card> <args>`, a check card from the KB (`profiles.py checks`) with one arg per `params` entry
(split as a shell would; `lint` warns on an unapproved card while the file is a draft, and errors after).
A line may also carry the
valueless flags `carry` and `clear` (force context carry-over or a fresh context at a worker-group hand-over), and `code on|off`: the task's Code Mode choice, which `[workers] code_mode` turns into
a launch flag ("task": on only for `code on`; true: on unless `code off`; false: never). Runner key `verified` (a time, `set ... verified=now`) records that the check passed;
`next` lists done tasks with `verify` and no `verified` in `verify_pending` and returns `wait` while any remain.

A task line may carry `merge never|ask|auto` (the planner's merge policy for its PR) and `after_merge none|main_ci`
(what to wait for once merged). Runner keys `merged` (a time, `set ... merged=now`) and `merge_sha` (the merge
commit, 7 to 40 hex characters) record a merge. A recorded `merged` satisfies `needs T<n>@merged` for good;
`next --merged T4,T7` also counts those IDs as merged and records `merged=now` on any that lack it.
`needs T<n>@verified` is met only when T<n> has both `merged` and `verified` recorded; `--merged` never counts as verified.
pr.toml's `[merge] policy` can only tighten the line's `merge` (`effective_merge`; omitted means never), and
`after_merge` is main_ci if either says so; `get` shows both as `effective_merge` and `effective_after_merge`.
A `verify check:` task is capped further, never raised, by its check card's `merge_advice` (`ask` when the card
or the value cannot be read) and by runner key `trial pass|fail|unknown`, the check's result before the change
(`pass` and `unknown` cap at `ask`). When a cap lowers the value, `get` adds `effective_merge_reason`.
`next` stays in `wait` (never `complete`) while an unmerged PR still has a merge or post-merge step ahead, listed
in `merge_watch` as {id, pr, why}.

`board` prints one text line per task, read-only: `T<n>  <status>  <tier:effort>  $<cost>  ctx <pct>%  <waiting on>`.
Cost is the task's ledger dollars plus, for the running task, its status-line session cost
($XDG_STATE_HOME/herdr-spec-kit/sessions/<session>.json, following `/clear` to new sessions) minus the ledger
dollars already recorded for the task; `$-` when there is no data. Missing ledger or session files are not errors.
`--watch` redraws every `--interval` seconds until Ctrl-C (exit 0).

Tasks run in the order of their lines; a task's number is only its name. `needs` still gates each one.

The only code that parses or writes task lines. Standard library only, Python 3.9+.

    tasks.py next <tasks-file> [--merged T4,T7]
    tasks.py get  <tasks-file> T<n>
    tasks.py set  <tasks-file> T<n> <key>=<value>...
    tasks.py add  <tasks-file> [--after T<n>] [--id T<n>] --line "<segments>" --brief <path>
    tasks.py amend <tasks-file> T<n> [--brief <path>] [<key>=<value>...] [scope="..."]
    tasks.py reorder <tasks-file> T<n> [--before T<m> | --after T<m>] [--needs "<list>"|none] [--yes --request "<words>"]
    tasks.py lint <tasks-file> [--plan]
    tasks.py table <tasks-file>
    tasks.py approval <tasks-file>
    tasks.py repos <tasks-file>
    tasks.py branch  <tasks-file> T<n> [--base <ref>]
    tasks.py restore <tasks-file> T<n>
    tasks.py reset   <tasks-file> T<n>
    tasks.py gate    <tasks-file> T<n>
    tasks.py gate-rule <tasks-file> T<n> [--gate-file <path>]
    tasks.py verify  <tasks-file> T<n> [--timeout N] [--phase before|after]
    tasks.py cost    <tasks-file> T<n> --result pass|fail|timeout|exit
    tasks.py board   <tasks-file> [--watch] [--interval 2]
    tasks.py stats   [--kind <k>] [--role <role>]

`verify` on a `check:` task runs the card's script with the args and `HSK_VERIFY_PHASE=<phase>`, only when the
card is approved, passes the card lint and its script still has the approved sha256 (else `result` refused, exit 5).
Its JSON holds the script's `STEP <n> <name>: pass|fail|unknown` lines as `steps` and no other log text, and each
run adds a row to <kb>/history.jsonl. `--phase before` (the pre-merge trial, `check:` only) changes no task.

`reorder` is the only command that changes the order or a `needs` of a task already in the file. It refuses a task
whose group has started, lints the result (--plan), and on an approved file needs the person's yes: without
`--yes --request "<their words>"` it changes nothing and says what would change.

JSON goes to stdout, errors to stderr. Exit codes: 0 ok, 1 usage error or unknown task,
2 grammar or lint errors, 3 tasks file not approved (next only), 4 refused (git: branch, restore, reset; reorder: a started task, or no yes),
5 the gate or verify command failed (gate, verify). `verify` prints `result` pass, fail or unknown (also exit 5, never
recorded as `verified`): unknown when the command exits 75 (cannot evaluate) or `--timeout` fires (`timed_out`). Runner key `triage` is one of brief, environment, flaky, capability
(empty clears it); `cost` copies it into the ledger line. `cost` appends one line to the ledger
($XDG_STATE_HOME/herdr-spec-kit/ledger.jsonl) and exits 0, also when the transcript is missing.
"""

import argparse
import contextlib
import datetime
import fcntl
import glob
import hashlib
import json
import math
import os
import re
import shlex
import shutil
import signal
import statistics
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(1, os.path.join(HERE, "..", "..", "review", "scripts"))

import profiles  # noqa: E402

SEP = " · "
# tab: written by runs before 0.4.0 (sub-agents have no tab); kept so those files still parse.
KEYWORDS = ("needs", "worker", "repo", "tier", "effort", "gate", "status", "attempts", "owner", "pr", "tab", "term", "started", "head", "session", "triage", "advisor", "kind", "verify", "verified", "trial", "carry", "clear", "code", "merge", "after_merge", "merged", "merge_sha")
RUNNER_KEYS = ("status", "attempts", "owner", "pr", "tab", "term", "started", "head", "session", "triage", "verified", "trial", "merged", "merge_sha")
PLAN_KEYS = tuple(k for k in KEYWORDS if k not in RUNNER_KEYS)
FLAG_KEYS = ("carry", "clear")
MERGE_POLICIES = ("never", "ask", "auto")  # strictest wins: min index
TRIALS = ("pass", "fail", "unknown")  # a check's result before the change
AFTER_MERGE = ("none", "main_ci")
TRIAGE_CLASSES = ("brief", "environment", "flaky", "capability")
STATUSES = ("pending", "running", "waiting", "done", "accepted", "blocked")
PASSED = ("done", "accepted")
TIERS = ("haiku", "sonnet", "opus")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"

CHECKBOX_RE = re.compile(r"^- \[( |x)\] ")
ID_RE = re.compile(r"^T(\d+)$")
OID_RE = re.compile(r"^[0-9a-f]{7,40}$")
WORKER_RE = re.compile(r"^W\d+$")
NEED_RE = re.compile(r"^T(\d+)(?:@(pr-ready|merged|verified))?$")
LINK_RES = (re.compile(r"^\[\[.+-briefs/T(\d+)\]\]$"), re.compile(r"^\[\[.+-plan#Task (\d+)\]\]$"))
SIZING_RE = re.compile(r"^## Sizing\s*$", re.M)
CARD_RE = re.compile(
    r"D([0-2])\s+S([0-2])\s+V([0-2])\s+R([0-2])\s+N([0-2])\s+C([0-2])\s*(?:→|->)\s*"
    r"(\w+):(\w+)\s*·\s*advisor\s+(\w+)")
CONTEXT_RE = re.compile(r"^context:\s*(\d+)k$", re.I)
# The window `context_pct` is a share of: status-line records of Haiku, Sonnet and Opus 5.5 workers
# (context_tokens / context_pct) all gave about 400k.
CONTEXT_WINDOW = 400000
LEAN_START = 11000  # what a fresh worker holds before its task adds anything
HANDOFF_RE = re.compile(r"^## Handoff\s*$", re.M)
SCOPE_RE = re.compile(r"^## Scope\s*$", re.M)


class Usage(Exception):
    """Exit 1."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise Usage(message)


def now_utc():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def parse_time(value):
    try:
        return datetime.datetime.strptime(value, TIME_FMT).replace(tzinfo=datetime.timezone.utc)
    except (TypeError, ValueError):
        return None


class TaskLine:
    """One `- [ ] ...` line, kept as its list of segments so unknown ones survive."""

    def __init__(self, index, raw):
        self.index = index
        self.cr = raw.endswith("\r")
        body = raw[:-1] if self.cr else raw
        self.checked = body[3] == "x"
        self.segments = body[6:].split(SEP)
        self.id = None
        self.n = None
        for seg in self.segments:
            m = ID_RE.match(seg)
            if m:
                self.id, self.n = seg, int(m.group(1))
                break

    def render(self):
        box = "[x]" if self.checked else "[ ]"
        return "- %s %s%s" % (box, SEP.join(self.segments), "\r" if self.cr else "")

    def link(self):
        first = self.segments[0] if self.segments else ""
        return first if first.startswith("[[") else None

    def find(self, key):
        for i, seg in enumerate(self.segments):
            if seg == key or seg.startswith(key + " "):
                return i
        return None

    def get(self, key):
        i = self.find(key)
        return None if i is None else self.segments[i][len(key) + 1:]

    def put(self, key, value):
        i = self.find(key)
        if value == "":
            if i is not None:
                del self.segments[i]
        elif i is not None:
            self.segments[i] = "%s %s" % (key, value)
        else:
            self.segments.append("%s %s" % (key, value))

    def needs(self):
        """List of (id, kind), or raise ValueError on a malformed entry."""
        raw = self.get("needs")
        if raw is None:
            return []
        out = []
        for part in raw.split(","):
            part = part.strip()
            m = NEED_RE.match(part)
            if not m:
                raise ValueError("bad needs entry %r" % part)
            out.append(("T" + m.group(1), m.group(2) or "pr-ready"))
        return out


def frontmatter(lines, key):
    """The value of a top-level `key: value` line in the lines' YAML header, or None. A quoted value
    ends at its closing quote: a comment may follow it."""
    if not lines or lines[0].rstrip("\r") != "---":
        return None
    for l in lines[1:]:
        l = l.rstrip("\r")
        if l == "---":
            return None
        if l.startswith(key + ":"):
            value = l[len(key) + 1:].strip()
            end = value.find(value[0], 1) if value[:1] in ("\"", "'") else -1
            return (value[1:end] if end > 0 else value.strip("\"'")) or None
    return None


class TasksFile:
    def __init__(self, path, text=None, briefs=None):
        self.path = os.path.abspath(path)
        self._briefs = dict(briefs or {})
        if text is None:
            try:
                with open(self.path, encoding="utf-8", newline="") as f:
                    text = f.read()
            except OSError as e:
                raise Usage("cannot read %s: %s" % (path, e.strerror))
        self.raw = text.split("\n")
        self.dir = os.path.dirname(self.path)
        self.spec_dir = os.path.dirname(self.dir)
        name = os.path.basename(self.path)
        self.prefix = name[: -len("-tasks.md")] if name.endswith("-tasks.md") else name
        self.status = self._frontmatter_status()
        self.lines = [TaskLine(i, l) for i, l in enumerate(self.raw) if CHECKBOX_RE.match(l)]
        self.by_id = {}
        self.errors = []
        for ln in self.lines:
            if ln.id is None:
                self.errors.append("line %d: no task ID" % (ln.index + 1))
            elif ln.id in self.by_id:
                self.errors.append("%s: duplicate task ID" % ln.id)
            else:
                self.by_id[ln.id] = ln
        for ln in self.lines:
            if ln.id is None:
                continue
            try:
                for nid, _ in ln.needs():
                    if nid not in self.by_id:
                        self.errors.append("%s: needs %s, which is not a task" % (ln.id, nid))
            except ValueError as e:
                self.errors.append("%s: %s" % (ln.id, e))

    def _frontmatter_status(self):
        return self.frontmatter("status")

    def frontmatter(self, key):
        """The value of a top-level `key: value` line in the YAML header, or None."""
        return frontmatter(self.raw, key)

    def tasks(self):
        """The tasks in run order: the order of their lines in the file, not of their numbers."""
        return sorted(self.by_id.values(), key=lambda t: t.index)

    def task(self, tid):
        if tid not in self.by_id:
            raise Usage("unknown task %s" % tid)
        return self.by_id[tid]

    def brief_path(self, t):
        return os.path.join(self.dir, "%s-briefs" % self.prefix, "%s.md" % t.id)

    def read_brief(self, t):
        if t.id in self._briefs:
            return self._briefs[t.id]
        with open(self.brief_path(t), encoding="utf-8") as f:
            return f.read()

    def handoff_path(self, t):
        return os.path.join(self.dir, "%s-handoffs" % self.prefix, "%s.md" % t.id)

    def doc_path(self, folder, suffix):
        """Absolute path of <spec folder>/<folder>/<prefix><suffix>, or None if it is not there."""
        p = os.path.join(self.spec_dir, folder, self.prefix + suffix)
        return p if os.path.isfile(p) else None

    def repo_abs(self, repo):
        if repo is None:
            return None
        p = os.path.expanduser(repo)
        if not os.path.isabs(p):
            p = os.path.join(self.spec_dir, p)
        return os.path.normpath(p)

    def group(self, t):
        """The tasks that share t's worker, in order. A task without one is its own group."""
        worker = t.get("worker")
        if not worker:
            return [t]
        return [x for x in self.tasks() if x.get("worker") == worker]

    def branch_name(self, t):
        return "%s/%s" % (self.prefix, self.group(t)[0].id)

    def worker_tier(self, group):
        """The highest tier any member plans or has escalated to: one agent runs them all."""
        seen = []
        for x in group:
            seen.append(x.get("tier"))
            seen.extend(a.split(":")[0] for a in (x.get("attempts") or "").split(">"))
        ranked = [TIERS.index(v) for v in seen if v in TIERS]
        return TIERS[max(ranked)] if ranked else None

    def worker_effort(self, group):
        """The highest effort any member plans or has been raised to: one agent runs them all."""
        seen = [x.get("effort") for x in group]
        for x in group:
            seen.extend(a.partition(":")[2] for a in (x.get("attempts") or "").split(">"))
        ranked = [EFFORTS.index(v) for v in seen if v in EFFORTS]
        return EFFORTS[max(ranked)] if ranked else None

    def obj(self, t):
        gate = t.get("gate")
        if gate is None:
            gate_obj = None
        elif gate.startswith("cmd:"):
            gate_obj = {"kind": "cmd", "cmd": gate[4:]}
        elif gate in ("pr", "manual"):
            gate_obj = {"kind": gate}
        else:
            gate_obj = {"kind": None, "raw": gate}
        attempts = t.get("attempts")
        started = t.get("started")
        st = parse_time(started)
        handoff = self.handoff_path(t)
        try:
            needs = [{"id": i, "kind": k} for i, k in t.needs()]
        except ValueError:
            needs = []
        group = self.group(t)
        # The live agent of a group is the one the latest earlier member ran on.
        earlier = [x for x in group if x.index < t.index and x.get("term")]
        eff_merge, eff_after = merge_settings(self, t)
        uncapped = effective_merge(t.get("merge"), pr_toml(self, t)[0]["merge"]["policy"])
        lowered = {"effective_merge_reason": merge_cap(self, t)[1]} if eff_merge != uncapped else {}
        return {
            "id": t.id,
            "n": t.n,
            "checked": t.checked,
            "link": t.link(),
            "needs": needs,
            "repo": t.get("repo"),
            "repo_abs": self.repo_abs(t.get("repo")),
            "worktree": task_worktree(self, t),
            "tier": t.get("tier"),
            "effort": t.get("effort"),
            "advisor": t.get("advisor"),
            "attempt_advisor": attempt_advisor(t),
            "kind": t.get("kind"),
            "worker": t.get("worker"),
            "group": [x.id for x in group],
            "last_in_group": group[-1].id == t.id,
            "worker_tier": self.worker_tier(group),
            "worker_effort": self.worker_effort(group),
            "worker_term": earlier[-1].get("term") if earlier else None,
            "worker_owner": earlier[-1].get("owner") if earlier else None,
            "head": t.get("head") or None,
            "branch": self.branch_name(t),
            "gate": gate_obj,
            "status": t.get("status"),
            "attempts": attempts.split(">") if attempts else [],
            "pr": t.get("pr") or None,
            "owner": t.get("owner") or None,
            "tab": t.get("tab") or None,
            "term": t.get("term") or None,
            "started": started or None,
            "session": t.get("session") or None,
            "triage": t.get("triage") or None,
            "verify": t.get("verify") or None,
            "verified": t.get("verified") or None,
            "carry": t.find("carry") is not None,
            "clear": t.find("clear") is not None,
            "code": t.get("code") or None,
            "merge": t.get("merge"),
            "after_merge": t.get("after_merge"),
            "effective_merge": eff_merge,
            **lowered,
            "effective_after_merge": eff_after,
            "merged": t.get("merged") or None,
            "merge_sha": t.get("merge_sha") or None,
            "elapsed_seconds": int((now_utc() - st).total_seconds()) if st else None,
            "spec": self.doc_path("specs", "-spec.md"),
            "plan": self.doc_path("plans", "-plan.md"),
            "tasks": self.path,
            "brief": self.brief_path(t),
            "handoff": handoff,
            "handoff_exists": os.path.isfile(handoff),
        }

    def lock_path(self):
        return os.path.join(self.dir, ".%s.tasks.lock" % self.prefix)

    def update(self, tid, fn):
        """Run fn(line) on the task's line as it is on disk now, and write the file, all under an
        exclusive lock on plans/.<prefix>.tasks.lock: a write made meanwhile by another process (a
        long verify, the coordinator) is kept, not overwritten from the copy read at start. Then
        refresh self.raw and the task lines so callers holding tf and its tasks see the result."""
        fd = os.open(self.lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            try:
                with open(self.path, encoding="utf-8", newline="") as f:
                    raw = f.read().split("\n")
            except OSError as e:
                raise Usage("cannot read %s: %s" % (self.path, e.strerror))
            fresh = {}
            for i, l in enumerate(raw):
                if CHECKBOX_RE.match(l):
                    ln = TaskLine(i, l)
                    if ln.id is not None and ln.id not in fresh:
                        fresh[ln.id] = ln
            if tid not in fresh:
                raise Usage("unknown task %s in %s" % (tid, self.path))
            target = fresh[tid]
            fn(target)
            raw[target.index] = target.render()
            tmp_fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tasks-", suffix=".tmp")
            try:
                with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="") as f:
                    f.write("\n".join(raw))
                shutil.copymode(self.path, tmp)
                os.replace(tmp, self.path)
            except BaseException:
                if os.path.exists(tmp):
                    os.unlink(tmp)
                raise
        finally:
            os.close(fd)  # releases the lock
        self.raw = raw
        for id_, ln in fresh.items():
            t = self.by_id.get(id_)
            if t is not None:
                t.index, t.cr, t.checked, t.segments = ln.index, ln.cr, ln.checked, ln.segments
        return self.by_id.get(tid, target)

    def write_line(self, t):
        """Write t's line as it is in memory (a copy, not a replay: prefer update)."""
        segments, checked = list(t.segments), t.checked

        def copy(ln):
            ln.segments, ln.checked = segments, checked

        self.update(t.id, copy)


def emit(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def fail_grammar(tf):
    for e in tf.errors:
        print(e, file=sys.stderr)
    return 2


def effective_merge(task_merge, toml_policy=None, cap=None):
    """Who may merge: the task line's `merge` (omitted means never); pr.toml's `[merge] policy` and the
    `cap` from merge_cap only tighten it."""
    policies = [task_merge or "never", toml_policy, cap]
    return MERGE_POLICIES[min(MERGE_POLICIES.index(p) for p in policies if p is not None)]


def card_cap(spec):
    """(policy, reason) from the card of a `check:<card> <args>`: its merge_advice, or `ask` when that
    cannot be read. None when the card says auto, which caps nothing."""
    try:
        name = shlex.split(spec)[0]
        if "/" in name or ".." in name:
            raise ValueError("bad card name %r" % name)
        card = profiles.read_card(kb_config()[1], name)
    except (ValueError, IndexError, profiles.Error) as e:
        return "ask", "cannot read the check card: %s" % e
    if card is None:
        return "ask", "check card %s is missing" % name
    advice = card["merge_advice"]
    if advice not in MERGE_POLICIES:
        return "ask", "check card %s has no valid merge_advice" % name
    return None if advice == "auto" else (advice, "check card %s says %s" % (name, advice))


def merge_cap(tf, t):
    """(policy, reason) the check card and the pre-merge trial cap task t's merge at, or (None, None).
    Only a `verify check:` task has a cap. An unrecognised trial value counts as unknown."""
    verify = t.get("verify") or ""
    if not verify.startswith("check:"):
        return None, None
    caps = [card_cap(verify[6:])]
    trial = t.get("trial")
    if trial == "pass":
        caps.append(("ask", "check passes before the change, proves nothing"))
    elif trial not in (None, "fail"):
        caps.append(("ask", "cannot evaluate"))
    caps = [c for c in caps if c]
    return min(caps, key=lambda c: MERGE_POLICIES.index(c[0])) if caps else (None, None)


def merge_settings(tf, t):
    """(effective merge, effective after_merge) for task t: main_ci if the task line or pr.toml says so."""
    merge = pr_toml(tf, t)[0]["merge"]
    after = "main_ci" if "main_ci" in (t.get("after_merge"), merge["after_merge"]) else "none"
    return effective_merge(t.get("merge"), merge["policy"], merge_cap(tf, t)[0]), after


def edge_met(tf, nid, kind, merged=()):
    """Whether a `needs <nid>@<kind>` edge is met. `merged` holds IDs that also count as merged."""
    pred = tf.by_id[nid]
    if kind == "pr-ready":
        return pred.get("status") in PASSED
    has_merged = nid in merged or bool(pred.get("merged"))
    if kind == "merged":
        return has_merged
    return has_merged and bool(pred.get("verified"))


def merge_watch(tf, tasks):
    """PRs with a merge or post-merge step still ahead: [{id, pr, why}]. why is merge (the policy lets the
    coordinator merge), needs (a `needs T<n>@merged` or `@verified` dependent), after_merge (main_ci), verify, or main_ci
    (merged by the kit, `merge_sha` set, waiting for main's CI before `merged`)."""
    needed = {i for t in tasks for i, k in t.needs() if k in ("merged", "verified")}
    res = []
    for t in tasks:
        pr = t.get("pr")
        if not pr or t.get("merged"):
            continue
        why = None
        if t.get("merge_sha"):
            why = "main_ci"
        else:
            eff_merge, eff_after = merge_settings(tf, t)
            if eff_merge in ("ask", "auto"):
                why = "merge"
            elif t.id in needed:
                why = "needs"
            elif eff_after == "main_ci":
                why = "after_merge"
            elif t.get("verify"):
                why = "verify"
        if why:
            res.append({"id": t.id, "pr": pr, "why": why})
    return res


def verify_pr(tf, t):
    """The task's own PR, else the PR of the last task of its worker group, else None."""
    return t.get("pr") or tf.group(t)[-1].get("pr") or None


def next_decision(tf, merged=()):
    """What `next` decides, with no output, no writes and no git."""
    tasks = tf.tasks()
    status = {t.id: t.get("status") for t in tasks}

    def ids(s):
        return [t.id for t in tasks if status[t.id] == s]

    pending = [t for t in tasks if status[t.id] == "pending"]
    merge_pending = []
    ready = None
    def started(t):
        return any(status[x.id] in PASSED for x in tf.group(t))

    # A group that has begun goes first, so nothing else switches its branch midway.
    for t in sorted(pending, key=lambda x: (not (x.get("worker") and started(x)), x.index)):
        unmet = [(i, k) for i, k in t.needs() if not edge_met(tf, i, k, merged)]
        in_turn = all(status[x.id] in PASSED for x in tf.group(t) if x.index < t.index)
        if not unmet and in_turn and ready is None:
            ready = t
        elif unmet and all(k != "pr-ready" and status[i] in PASSED for i, k in unmet):
            # A merged but unverified predecessor is listed in verify_pending instead.
            for i in dict.fromkeys(i for i, _ in unmet if not edge_met(tf, i, "merged", merged)):
                merge_pending.append({"id": t.id, "needs": i, "pr": tf.by_id[i].get("pr") or None})

    verify_pending = [{"id": t.id, "pr": verify_pr(tf, t)} for t in tasks
                      if status[t.id] in PASSED and t.get("verify") and not t.get("verified")]
    watching = merge_watch(tf, tasks)
    running, blocked, waiting = ids("running"), ids("blocked"), ids("waiting")
    task = None
    if running:
        state, task = "running", tf.by_id[running[0]]
    elif blocked:
        state = "blocked"
    elif ready is not None:
        state, task = "ready", ready
    elif pending or waiting or verify_pending or watching:
        state = "wait"
    else:
        state = "complete"
    return {"state": state, "task": task, "running": running, "blocked": blocked, "waiting": waiting,
            "unaccepted": ids("done"), "merge_pending": merge_pending, "verify_pending": verify_pending,
            "merge_watch": watching, "pending": len(pending)}


def next_state(tf, merged=()):
    """running, blocked, ready, wait or complete; None for a tasks file that is not approved."""
    if tf.status != "approved":
        return None
    return next_decision(tf, merged)["state"]


def cmd_next(tf, merged):
    if tf.status != "approved":
        print("%s is not approved (status: %s); run plan first" % (tf.path, tf.status),
              file=sys.stderr)
        return 3
    if tf.errors:
        return fail_grammar(tf)
    # `--merged` is recorded for good, so a later `next` without the flag still sees the merge.
    stamp = now_utc().strftime(TIME_FMT)
    for mid in sorted(merged):
        if mid in tf.by_id and not tf.by_id[mid].get("merged"):
            tf.update(mid, lambda ln: ln.get("merged") or ln.put("merged", stamp))
            cleanup_merged_worktree(tf, tf.by_id[mid])
    d = next_decision(tf, merged)
    emit({
        "state": d["state"],
        "task": tf.obj(d["task"]) if d["task"] else None,
        "running": d["running"],
        "blocked": d["blocked"],
        "waiting": d["waiting"],
        "unaccepted": d["unaccepted"],
        "merge_pending": d["merge_pending"],
        "verify_pending": d["verify_pending"],
        "merge_watch": d["merge_watch"],
        "pending": d["pending"],
        "inbox": read_inbox(tf),
    })
    return 0


def cmd_get(tf, tid):
    if tf.errors:
        return fail_grammar(tf)
    emit(tf.obj(tf.task(tid)))
    return 0


def check_tiers(value):
    """Each attempt is a tier, or tier:effort when the effort used is recorded (opus:low)."""
    for attempt in value.split(">"):
        tier, _, effort = attempt.partition(":")
        if tier not in TIERS:
            raise Usage("bad tier %r in attempts (one of %s)" % (tier, ", ".join(TIERS)))
        if ":" in attempt and effort not in EFFORTS:
            raise Usage("bad effort %r in attempts (one of %s)" % (effort, ", ".join(EFFORTS)))


def cmd_set(tf, tid, pairs):
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    changes = []
    for pair in pairs:
        if "=" not in pair:
            raise Usage("expected key=value, got %r" % pair)
        key, value = pair.split("=", 1)
        if key not in RUNNER_KEYS:
            raise Usage("%s is not a runner key (one of %s)" % (key, ", ".join(RUNNER_KEYS)))
        if key == "status":
            if value not in STATUSES:
                raise Usage("bad status %r (one of %s)" % (value, ", ".join(STATUSES)))
        elif key == "attempts" and value and value != "-":
            check_tiers(value[1:] if value.startswith("+") else value)
        elif key == "triage" and value and value not in TRIAGE_CLASSES:
            raise Usage("bad triage class %r (one of %s)" % (value, ", ".join(TRIAGE_CLASSES)))
        elif key == "trial" and value and value not in TRIALS:
            raise Usage("bad trial %r (one of %s)" % (value, ", ".join(TRIALS)))
        elif key == "merge_sha" and value and not OID_RE.match(value):
            raise Usage("merge_sha must be a commit id of 7 to 40 hex characters")
        elif key in ("started", "verified", "merged") and value:
            if value == "now":
                value = now_utc().strftime(TIME_FMT)
            elif parse_time(value) is None:
                raise Usage("%s must be now or YYYY-MM-DDTHH:MM:SSZ" % key)
        changes.append((key, value))

    given = {k for k, _ in changes}
    if ("status", "pending") in changes:
        # A pending task has no live attempt: drop the last one's owner, tab, term and start time.
        changes += [(k, "") for k in ("owner", "tab", "term", "started") if k not in given]

    def apply(t):
        # Replayed on the line as it is on disk under the lock, so `+` appends to the latest attempts.
        if ("status", "accepted") in changes and t.get("status") not in PASSED:
            raise Usage("only a done task can be accepted")
        new_keys = [k for k, v in changes if v and v != "-" and t.find(k) is None]
        # Existing segments change in place; new ones are appended in RUNNER_KEYS order.
        for key in RUNNER_KEYS:
            for k, v in changes:
                if k != key:
                    continue
                if k == "attempts" and v.startswith("+"):
                    old = t.get("attempts")
                    v = (old + ">" if old else "") + v[1:]
                elif k == "attempts" and v == "-":
                    # Undo the last attempt, for a dispatch that never started (a trust dialog).
                    old = t.get("attempts")
                    v = ">".join(old.split(">")[:-1]) if old else ""
                if k in new_keys:
                    t.segments.append("%s %s" % (k, v))
                    new_keys.remove(k)
                else:
                    t.put(k, v)
        t.checked = t.get("status") in PASSED
        if ("status", "done") in changes:
            # Record the commit the task passed at: where a later killed attempt is reset to.
            sha = head_of_branch(tf, t)
            if sha:
                t.put("head", sha)

    t = tf.update(tid, apply)
    if t.get("status") == "running":
        os.makedirs(os.path.dirname(tf.handoff_path(t)), exist_ok=True)
    if "merged" in given and t.get("merged"):
        cleanup_merged_worktree(tf, t)
    # Only what changed: the whole task object is `get`.
    keys = [k for k in RUNNER_KEYS if k in given] + (["head"] if ("status", "done") in changes and t.get("head") else [])
    keys += [k for k in ("owner", "tab", "term", "started") if ("status", "pending") in changes and k not in keys]
    emit({"ok": True, "id": t.id, "checked": t.checked, "changed": {k: t.get(k) for k in keys}})
    return 0


def comes_after(other, t):
    """Whether `other` is t or still has to run after it. A task that has passed is behind every other."""
    return other.index >= t.index and other.get("status") not in PASSED


def lint_groups(tf):
    """Rules for tasks that share a worker: one agent, one repo, one branch, one PR."""
    errors = []
    groups = {}
    order = tf.tasks()
    for t in order:
        worker = t.get("worker")
        if worker is None:
            continue
        if not WORKER_RE.match(worker):
            errors.append("%s: bad worker %r (W<n>)" % (t.id, worker))
        else:
            groups.setdefault(worker, []).append(t)
    for worker, members in groups.items():
        first, last = members[0], members[-1]
        if order[order.index(first):order.index(last) + 1] != members:
            errors.append("%s: tasks must be on consecutive task lines" % worker)
        if len({tf.repo_abs(t.get("repo")) for t in members}) > 1:
            errors.append("%s: tasks must share one repo" % worker)
        for prev, t in zip(members, members[1:]):
            if not any(prev.id in part and "@merged" not in part and "@verified" not in part
                       for part in re.split(r",\s*", t.get("needs") or "")
                       if part.split("@")[0].strip() == prev.id):
                errors.append("%s: must need %s, the task before it in %s" % (t.id, prev.id, worker))
        for t in members:
            if t is not last and t.get("gate") in ("pr", "manual"):
                errors.append("%s: only the last task of %s may have a %s gate"
                              % (t.id, worker, t.get("gate")))
            try:
                needs = t.needs()
            except ValueError:
                continue
            for nid, kind in needs:
                other = tf.by_id.get(nid)
                if other is None:
                    continue
                if comes_after(other, t):
                    errors.append("%s: needs %s, which does not run before it" % (t.id, nid))
                if t is first:
                    continue
                if kind in ("merged", "verified"):
                    errors.append("%s: only the first task of %s may need @%s" % (t.id, worker, kind))
                elif comes_after(other, first) and other.get("worker") != worker:
                    errors.append("%s: needs %s, which runs after %s starts" % (t.id, nid, worker))
    return errors


def sizing_section(text):
    """The body of the brief's `## Sizing` section, or None."""
    m = SIZING_RE.search(text)
    if m is None:
        return None
    body = text[m.end():]
    nxt = re.search(r"^## ", body, re.M)
    return body[:nxt.start()] if nxt else body


def read_estimate(text):
    """The `context: <n>k` line of the `## Sizing` section, in tokens, or None."""
    for ln in (sizing_section(text) or "").splitlines():
        m = CONTEXT_RE.match(ln.strip())
        if m:
            return int(m.group(1)) * 1000
    return None


def read_card(text):
    """The brief's sizing card: None (no `## Sizing` section), "bad" (unparsable) or a dict
    with the factors, tier, effort, advisor and whether an `override:` reason is given."""
    body = sizing_section(text)
    if body is None:
        return None
    card = None
    override = False
    for ln in body.splitlines():
        ln = ln.strip()
        if ln.lower().startswith("override:"):
            override = bool(ln[len("override:"):].strip())
            continue
        c = CARD_RE.search(ln)
        if c and card is None:
            card = c
    if card is None:
        return "bad"
    d, sc, v, r_, n, c_ = (int(x) for x in card.groups()[:6])
    return {"D": d, "S": sc, "V": v, "R": r_, "N": n, "C": c_, "tier": card.group(7),
            "effort": card.group(8), "advisor": card.group(9),
            "override": override}


def sizing_mapping(c):
    """The fixed rubric: (tier, effort, advisor, low_ok) the factors imply. Effort is capped at
    `high` unless the brief gives an `override:`; low_ok says `sonnet` may be at `low`."""
    d, s, v, r_, n, ctx = c["D"], c["S"], c["V"], c["R"], c["N"], c["C"]
    if d == 0 and s == 0 and n == 0 and ctx == 0 and v <= 1:
        tier = "haiku"
    elif d == 2 and (r_ >= 1 or s >= 1):
        tier = "opus"
    else:
        tier = "sonnet"
    level = 1 + (v == 2) + (r_ == 2) + (n == 2)
    if d == 2 and r_ == 0 and s == 0:
        level = max(level, 2)
    effort = EFFORTS[min(level, 2)]
    low_ok = tier == "sonnet" and d == s == v == r_ == ctx == 0 and n <= 1
    if tier == "sonnet" and (d == 1 or (r_ == 2 and v >= 1) or (d == 2 and r_ == 0 and s == 0)):
        advisor = "opus"
    elif tier == "haiku" and r_ == 2:
        advisor = "sonnet"
    else:
        advisor = "none"
    return tier, effort, advisor, low_ok


def lint_sizing(t, card, errors, warnings):
    name = t.id
    if card is None:
        warnings.append("%s: brief has no '## Sizing' card" % name)
        return
    if card == "bad":
        errors.append("%s: the '## Sizing' card is present but cannot be parsed" % name)
        return
    line_vals = (t.get("tier"), t.get("effort"), t.get("advisor") or "none")
    card_vals = (card["tier"], card["effort"], card["advisor"])
    if line_vals != card_vals:
        errors.append("%s: task line (tier %s, effort %s, advisor %s) differs from the sizing card (%s, %s, %s)"
                      % ((name,) + tuple(str(x) for x in line_vals) + card_vals))
    tier, effort, advisor, low_ok = sizing_mapping(card)
    ok_efforts = {effort} | ({"low"} if low_ok else set())
    if not card["override"] and (card["tier"] != tier or card["effort"] not in ok_efforts
                                 or card["advisor"] != advisor):
        errors.append("%s: the sizing card (%s, %s, advisor %s) differs from the mapping (%s, %s, advisor %s); "
                      "fix it or add an 'override: <reason>' line"
                      % (name, card["tier"], card["effort"], card["advisor"], tier, effort, advisor))


def lint_group_tiers(tf):
    """Warn when tasks that share a worker have different tiers: the group runs on its highest."""
    groups = {}
    for t in tf.tasks():
        w = t.get("worker")
        if w and WORKER_RE.match(w):
            groups.setdefault(w, []).append(t)
    out = []
    for worker, members in groups.items():
        tiers = [t.get("tier") for t in members]
        if len({x for x in tiers if x}) > 1:
            out.append("%s: tasks mix tiers (%s); the group runs on its highest tier"
                       % (worker, ", ".join("%s %s" % (t.id, t.get("tier")) for t in members)))
    return out


def lint_context(tf, estimates):
    """Warnings for tasks and worker groups whose estimated context is over the hand-over ceiling.
    `estimates` maps a task ID to tokens, or None."""
    try:
        import kitconfig
        max_pct, max_tokens = kitconfig.Config().carry_limits()
    except kitconfig.ConfigError as e:
        return ["context estimates were not checked: %s" % e]
    out = []
    seen = set()
    for first in tf.tasks():
        if first.id in seen:
            continue
        group = tf.group(first)
        seen.update(x.id for x in group)
        ceiling = CONTEXT_WINDOW * max_pct // 100
        why = "%d%% of %dk" % (max_pct, CONTEXT_WINDOW // 1000)
        # The hand-over clears on either limit on Haiku, so the smaller one is the ceiling.
        if tf.worker_tier(group) == "haiku" and max_tokens < ceiling:
            ceiling, why = max_tokens, "[workers] carry_max_tokens on Haiku"
        limit = "over the %dk ceiling (%s)" % (ceiling // 1000, why)
        total = LEAN_START
        for i, t in enumerate(group):
            # As hsk.should_carry decides at run time.
            if i and (t.find("clear") is not None or (total >= ceiling and t.find("carry") is None)):
                total = LEAN_START
            add = estimates.get(t.id) or 0
            total += add
            if LEAN_START + add > ceiling:
                out.append("%s: estimated context %dk is %s on its own; suggest a split"
                           % (t.id, (LEAN_START + add) // 1000, limit))
            elif total > ceiling:
                out.append("%s: estimated context reaches %dk at %s, %s; start a new group at %s or add clear to it"
                           % (t.get("worker"), total // 1000, t.id, limit, t.id))
    return out


def plan_review_gate(tf, cards, errors, warnings):
    """(review_required, reason) for `--plan`: skip Round 1 plan-review on simple, lint-clean plans
    (1-2 tasks, single repo, settled/partly-settled design D<=1, low/moderate risk R<=1, no sizing
    override, no manual gate, and zero lint errors or warnings)."""
    if errors or warnings:
        return True, "lint errors or warnings"
    tlist = tf.tasks()
    if not tlist or len(tlist) > 2:
        return True, "%d tasks" % len(tlist)
    repos = {tf.repo_abs(t.get("repo")) for t in tlist if t.get("repo")}
    if len(repos) != 1:
        return True, "%d repos" % len(repos)
    for t in tlist:
        if t.get("gate") == "manual":
            return True, "%s has manual gate" % t.id
        card = cards.get(t.id)
        if not isinstance(card, dict):
            return True, "%s has no valid sizing card" % t.id
        if card["D"] > 1:
            return True, "%s has D=%d" % (t.id, card["D"])
        if card["R"] > 1:
            return True, "%s has R=%d" % (t.id, card["R"])
        if card["override"]:
            return True, "%s has sizing override" % t.id
    return False, "skipped: <=2 tasks, 1 repo, D<=1, R<=1, no override or manual gate, lint clean"


def kb_config():
    """(config, KB folder). Raises profiles.Error."""
    config = profiles.load_config(os.path.expanduser(profiles.DEFAULT_CONFIG))
    return config, profiles.kb_dir(config)


def lint_check(tf, spec, err, warn):
    """Lint the `<card> <args>` of a `verify check:` segment. Reads the card only; runs nothing."""
    try:
        words = shlex.split(spec)
    except ValueError as e:
        return err("bad verify args: %s" % e)
    name, args = words[0], words[1:]
    if "/" in name or ".." in name:
        return err("bad card name %r" % name)
    try:
        _, kb = kb_config()
    except profiles.Error as e:
        return err(str(e))
    card = profiles.read_card(kb, name)
    if card is None:
        return err("card %s is missing (%s)" % (name, os.path.join(kb, "checks", name + ".md")))
    if len(args) != len(card["params"]):
        err("card %s takes %d args, got %d" % (name, len(card["params"]), len(args)))
    if card["status"] != "approved":
        (warn if tf.status == "draft" else err)(
            "card %s is %s, not approved" % (name, card["status"] or "without a status"))


def lint_result(tf, plan=False):
    errors = list(tf.errors)
    warnings = []
    cards = {}
    estimates, unestimated = {}, []
    if plan:
        e, w = lint_plan(tf)
        errors.extend("plan: " + x for x in e)
        warnings.extend("plan: " + x for x in w)
    for t in tf.lines:
        if t.id is None:
            continue
        name = t.id

        def err(msg):
            errors.append("%s: %s" % (name, msg))

        def warn(msg):
            warnings.append("%s: %s" % (name, msg))

        link = t.link()
        if link is None:
            err("no link; the line should start with [[%s-briefs/%s]]" % (tf.prefix, t.id))
        else:
            m = next((r.match(link) for r in LINK_RES if r.match(link)), None)
            if m is None:
                err("bad link %s" % link)
            elif int(m.group(1)) != t.n:
                err("link %s does not match the ID" % link)
        for key in ("repo", "tier", "gate", "status"):
            if t.get(key) is None:
                err("no %s segment" % key)
        tier = t.get("tier")
        if tier is not None and tier not in TIERS:
            err("bad tier %r" % tier)
        effort = t.get("effort")
        if effort is not None:
            if effort not in EFFORTS:
                err("bad effort %r (one of %s)" % (effort, ", ".join(EFFORTS)))
            elif tier == "haiku" and effort == "low":
                warnings.append("%s: Haiku at low may skip checks" % name)
        elif tier in TIERS:
            warnings.append("%s: no effort segment; the task will run with no --effort flag" % name)
        status = t.get("status")
        if status is not None and status not in STATUSES:
            err("bad status %r" % status)
        attempts = t.get("attempts")
        if attempts:
            try:
                check_tiers(attempts)
            except Usage as e:
                err(str(e))
        gate = t.get("gate")
        if gate is not None:
            if gate == "" or gate == "cmd:":
                err("empty gate")
            elif not (gate in ("pr", "manual") or gate.startswith("cmd:")):
                err("bad gate %r (cmd:<command>, pr or manual)" % gate)
            elif gate.startswith("cmd:"):
                i = t.find("gate") + 1
                if i < len(t.segments):
                    word = t.segments[i].split(" ", 1)[0]
                    if word not in KEYWORDS and not ID_RE.match(word):
                        err("segment %r after the gate: a gate command cannot contain ' · '"
                            % t.segments[i])
        verify = t.get("verify")
        if verify is not None:
            if sum(s == "verify" or s.startswith("verify ") for s in t.segments) > 1:
                err("more than one verify segment")
            check = verify.startswith("check:") and verify[6:7].strip() != ""
            if not (check or (verify.startswith("cmd:") and verify != "cmd:")):
                err("bad verify %r (cmd:<command> or check:<card> <args>)" % verify)
            else:
                if check:
                    lint_check(tf, verify[6:], err, warn)
                i = t.find("verify") + 1
                if i < len(t.segments):
                    word = t.segments[i].split(" ", 1)[0]
                    if word not in KEYWORDS and not ID_RE.match(word):
                        err("segment %r after verify: a verify command cannot contain ' · '"
                            % t.segments[i])
        carry_i = t.find("carry")
        if carry_i is not None and t.segments[carry_i] != "carry":
            err("carry is a flag with no value")
        clear_i = t.find("clear")
        if clear_i is not None and t.segments[clear_i] != "clear":
            err("clear is a flag with no value")
        if carry_i is not None and clear_i is not None:
            err("cannot set both carry and clear")
        code = t.get("code")
        if code is not None and code not in ("on", "off"):
            err("bad code %r (on or off)" % code)
        trial = t.get("trial")
        if trial is not None and trial not in TRIALS:
            err("bad trial %r (%s)" % (trial, ", ".join(TRIALS)))
        merge = t.get("merge")
        if merge is not None and merge not in MERGE_POLICIES:
            err("bad merge %r (%s)" % (merge, ", ".join(MERGE_POLICIES)))
        after_merge = t.get("after_merge")
        if after_merge is not None and after_merge not in AFTER_MERGE:
            err("bad after_merge %r (%s)" % (after_merge, ", ".join(AFTER_MERGE)))
        if t.checked != (status in PASSED):
            err("box is %s but status is %s; tick the box if and only if status done or accepted"
                % ("ticked" if t.checked else "unticked", status))
        try:
            needs = t.needs()
        except ValueError:
            needs = []  # already in tf.errors
        for nid, kind in needs:
            if kind == "verified" and nid in tf.by_id and tf.by_id[nid].get("verify") is None:
                err("needs %s@verified, but %s has no verify" % (nid, nid))
        brief = tf.brief_path(t)
        try:
            text = tf.read_brief(t)
        except OSError:
            err("brief %s is missing" % brief)
        else:
            if not text.strip():
                err("brief %s is empty" % brief)
            else:
                if not HANDOFF_RE.search(text):
                    err("brief has no '## Handoff' heading")
                for word in ("-spec.md", "-plan.md"):
                    if word in text:
                        err("brief names a %s file; briefs must stand alone" % word)
                card = read_card(text)
                cards[t.id] = card
                lint_sizing(t, card, errors, warnings)
                estimates[t.id] = read_estimate(text)
                if isinstance(card, dict) and estimates[t.id] is None:
                    unestimated.append(t.id)

    errors.extend(lint_groups(tf))
    warnings.extend(lint_group_tiers(tf))

    # Cycles in needs.
    graph = {}
    for t in tf.by_id.values():
        try:
            graph[t.id] = [i for i, _ in t.needs() if i in tf.by_id]
        except ValueError:
            graph[t.id] = []
    state = {}
    reported = set()

    def visit(node, path):
        state[node] = 1
        for nxt in graph[node]:
            if state.get(nxt) == 1:
                cyc = path[path.index(nxt):] + [nxt]
                key = frozenset(cyc)
                if key not in reported:
                    reported.add(key)
                    errors.append("%s: needs cycle %s" % (nxt, " > ".join(cyc)))
            elif nxt not in state:
                visit(nxt, path + [nxt])
        state[node] = 2

    for t in tf.tasks():
        if t.id not in state:
            visit(t.id, [t.id])

    res = {"ok": not errors, "errors": errors, "warnings": warnings}
    if plan:
        req, why = plan_review_gate(tf, cards, errors, warnings)
        res["review_required"] = req
        res["review_reason"] = why
        # After the review gate: an estimate never makes a plan review required.
        if tf.status == "draft":
            warnings.extend("%s: the '## Sizing' section has no readable 'context: <n>k' line" % tid
                            for tid in unestimated)
        warnings.extend(lint_context(tf, estimates))
    return res


def lint(tf, plan=False):
    res = lint_result(tf, plan)
    emit(res)
    return 2 if res["errors"] else 0


@contextlib.contextmanager
def tasks_lock(tf):
    fd = os.open(tf.lock_path(), os.O_RDWR | os.O_CREAT, 0o644)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def write_atomic(path, text, mode_from=None):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp_fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tasks-", suffix=".tmp")
    try:
        with os.fdopen(tmp_fd, "w", encoding="utf-8", newline="") as f:
            f.write(text)
        if mode_from and os.path.exists(mode_from):
            shutil.copymode(mode_from, tmp)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def read_brief_input(path):
    if path == "-":
        return sys.stdin.read()
    try:
        with open(path, encoding="utf-8", newline="") as f:
            return f.read()
    except OSError as e:
        raise Usage("cannot read brief %s: %s" % (path, e.strerror))


def amend_brief_scope(text, note):
    """Append an `- Amended (<date>): <note>` bullet to the brief's `## Scope` section (creating one before
    `## Handoff`, or at the end, if missing). Preserves existing lines including `Branch:`."""
    cleaned = "\n  ".join(ln.strip() for ln in note.strip().splitlines() if ln.strip())
    bullet = "- Amended (%s): %s" % (now_utc().strftime("%Y-%m-%d"), cleaned)
    m = SCOPE_RE.search(text)
    if m is not None:
        rest = text[m.end():]
        nxt = re.search(r"^## ", rest, re.M)
        end = m.end() + nxt.start() if nxt else len(text)
        before = text[:end].rstrip("\n")
        after = text[end:]
        sep = "\n\n" if after else "\n"
        return before + "\n" + bullet + sep + after
    hm = HANDOFF_RE.search(text)
    section = "## Scope\n" + bullet + "\n\n"
    if hm is not None:
        before = text[:hm.start()].rstrip("\n")
        return (before + "\n\n" if before else "") + section + text[hm.start():]
    return text.rstrip("\n") + "\n\n" + section.rstrip("\n") + "\n"


def fail_lint(res):
    for e in res["errors"]:
        print(e, file=sys.stderr)
    emit({"ok": False, "errors": res["errors"], "warnings": res["warnings"]})
    return 2


def cmd_add(tf, line_text, brief_src, after=None, tid=None):
    """Add one task line and its brief in the file's format, lint (--plan), and refuse on errors."""
    if not line_text or not line_text.strip():
        raise Usage("--line cannot be empty")
    if "\n" in line_text or "\r" in line_text:
        raise Usage("--line must be a single line")
    if tid is not None and not ID_RE.match(tid):
        raise Usage("bad task ID %r (T<n>)" % tid)
    if after is not None and not ID_RE.match(after):
        raise Usage("bad --after task ID %r (T<n>)" % after)
    body = line_text.strip()
    if body.startswith("- [x] "):
        raise Usage("a newly added task cannot be ticked (- [x])")
    if body.startswith("- [ ] "):
        body = body[6:].strip()
    segs = [s.strip() for s in body.split(SEP) if s.strip()]
    if not segs:
        raise Usage("--line has no segments")
    brief_text = read_brief_input(brief_src)

    with tasks_lock(tf):
        cur = TasksFile(tf.path)
        if cur.errors:
            return fail_grammar(cur)
        if after is not None and after not in cur.by_id:
            raise Usage("unknown task %s" % after)
        id_segs = [s for s in segs if ID_RE.match(s)]
        if len(id_segs) > 1:
            raise Usage("multiple task IDs in --line: %s" % ", ".join(id_segs))
        if id_segs:
            if tid is not None and tid != id_segs[0]:
                raise Usage("--id %s disagrees with %s in --line" % (tid, id_segs[0]))
            tid = id_segs[0]
        elif tid is None:
            max_n = max((t.n for t in cur.tasks()), default=0)
            tid = "T%d" % (max_n + 1)
        if tid in cur.by_id:
            raise Usage("task %s already exists" % tid)

        if segs[0].startswith("[["):
            if not id_segs:
                segs.insert(1, tid)
        else:
            segs.insert(0, "[[%s-briefs/%s]]" % (cur.prefix, tid))
            if not id_segs:
                segs.insert(1, tid)
        ln = TaskLine(0, "- [ ] " + SEP.join(segs))
        if ln.get("status") is None:
            ln.segments.append("status pending")

        raw = list(cur.raw)
        if after is not None:
            anchor = cur.by_id[after]
            ln.cr = anchor.cr
            insert_at = anchor.index + 1
        elif cur.lines:
            anchor = cur.lines[-1]
            ln.cr = anchor.cr
            insert_at = anchor.index + 1
        else:
            insert_at = len(raw) - 1 if raw and raw[-1] == "" else len(raw)
        rendered = ln.render()
        raw.insert(insert_at, rendered)

        brief_dest = os.path.join(cur.dir, "%s-briefs" % cur.prefix, "%s.md" % tid)
        same_brief = (brief_src != "-" and os.path.exists(brief_dest)
                      and os.path.realpath(brief_src) == os.path.realpath(brief_dest))
        if os.path.exists(brief_dest) and not same_brief:
            raise Usage("brief %s already exists" % brief_dest)

        cand = TasksFile(cur.path, text="\n".join(raw), briefs={tid: brief_text})
        res = lint_result(cand, plan=True)
        if res["errors"]:
            return fail_lint(res)

        if not same_brief:
            write_atomic(brief_dest, brief_text)
        write_atomic(cur.path, "\n".join(raw), mode_from=cur.path)

    emit({"ok": True, "id": tid, "brief": brief_dest, "line": rendered.rstrip("\r"),
          "warnings": res["warnings"]})
    return 0


def cmd_amend(tf, tid, pairs, brief_src=None):
    """Amend plan-owned segments of a task line and/or its brief (`scope=...` or `--brief`), lint (--plan),
    and refuse on errors."""
    if not pairs and not brief_src:
        raise Usage("give at least one key=value or --brief")
    line_changes = []
    scope_notes = []
    for pair in pairs:
        if "=" not in pair:
            raise Usage("expected key=value, got %r" % pair)
        key, value = pair.split("=", 1)
        if key == "scope":
            if not value.strip():
                raise Usage("scope cannot be empty")
            scope_notes.append(value)
            continue
        if key in RUNNER_KEYS:
            raise Usage("%s is a runner key; use tasks.py set" % key)
        if key == "needs":
            raise Usage("amend does not change needs; use tasks.py reorder <file> %s --needs" % tid)
        if key not in PLAN_KEYS:
            raise Usage("%s is not an amendable key (one of %s, scope)" % (key, ", ".join(PLAN_KEYS)))
        if "\n" in value or "\r" in value:
            raise Usage("%s value must be a single line" % key)
        if key in FLAG_KEYS:
            v = value.strip().lower()
            if v in ("", "off", "false", "0"):
                line_changes.append((key, ""))
            elif v in ("on", "true", "1"):
                line_changes.append((key, True))
            else:
                raise Usage("%s is a flag (use %s=on or %s=)" % (key, key, key))
        else:
            line_changes.append((key, value))
    brief_text = read_brief_input(brief_src) if brief_src is not None else None

    with tasks_lock(tf):
        cur = TasksFile(tf.path)
        if cur.errors:
            return fail_grammar(cur)
        target = cur.task(tid)
        raw = list(cur.raw)
        ln = TaskLine(target.index, raw[target.index])
        for key, val in line_changes:
            if val == "":
                ln.put(key, "")
            else:
                seg = key if val is True else "%s %s" % (key, val)
                i = ln.find(key)
                if i is not None:
                    ln.segments[i] = seg
                else:
                    pos = next((idx for idx, s in enumerate(ln.segments)
                                if s.split(" ", 1)[0] in RUNNER_KEYS), len(ln.segments))
                    ln.segments.insert(pos, seg)
        raw[ln.index] = ln.render()

        brief_dest = cur.brief_path(target)
        new_brief = brief_text
        if scope_notes:
            if new_brief is None:
                try:
                    with open(brief_dest, encoding="utf-8", newline="") as f:
                        new_brief = f.read()
                except OSError as e:
                    raise Usage("cannot read brief %s: %s" % (brief_dest, e.strerror))
            for note in scope_notes:
                new_brief = amend_brief_scope(new_brief, note)

        cand = TasksFile(cur.path, text="\n".join(raw),
                         briefs={tid: new_brief} if new_brief is not None else None)
        res = lint_result(cand, plan=True)
        if res["errors"]:
            return fail_lint(res)

        if new_brief is not None:
            write_atomic(brief_dest, new_brief)
        if line_changes:
            write_atomic(cur.path, "\n".join(raw), mode_from=cur.path)

    changed = {}
    for key, _ in line_changes:
        changed[key] = (ln.find(key) is not None) if key in FLAG_KEYS else ln.get(key)
    if scope_notes:
        changed["scope"] = scope_notes[-1] if len(scope_notes) == 1 else scope_notes
    if new_brief is not None:
        changed["brief"] = brief_dest
    emit({"ok": True, "id": tid, "changed": changed, "warnings": res["warnings"]})
    return 0


def start_reason(tf, t):
    """Why t counts as started, so its place and needs are history; None when nothing of it exists yet."""
    if t.get("status") != "pending":
        return "%s is %s" % (t.id, t.get("status"))
    if t.get("merged") or t.get("merge_sha"):
        return "%s is merged" % t.id
    if t.get("pr"):
        return "%s has a PR (%s)" % (t.id, t.get("pr"))
    if t.get("attempts"):
        return "%s has already been attempted" % t.id
    return None


def group_start_reason(tf, t):
    """start_reason for t's whole worker group: one agent, one branch. A dispatch makes the worktree first and
    records `running` only once the agent is up, so a worktree counts too."""
    why = next(filter(None, (start_reason(tf, x) for x in tf.group(t))), None)
    if why is None and read_worktree_top(tf, t) is not None:
        why = "%s already has a worktree (it is starting, or a start failed)" % t.id
    return why


def stacked_on(tf, t):
    """The task whose branch the brief of t says its branch starts from, or None."""
    m = re.search(r"Branch:.*?\bfrom\s*`?%s/(T\d+)\b" % re.escape(tf.prefix), tf.read_brief(t))
    return tf.by_id.get(m.group(1)) if m else None


def all_needs(tf, t):
    """The IDs t needs, directly or through another task."""
    seen, todo = set(), [t]
    while todo:
        for nid, _ in todo.pop().needs():
            if nid not in seen:
                seen.add(nid)
                todo.append(tf.by_id[nid])
    return seen


def refresh_plan_table(tf):
    """Replace the Tasks table in the plan file with the current one. Returns the plan's path, or None when
    there is no plan or no such table in it."""
    plan = tf.doc_path("plans", "-plan.md")
    if plan is None:
        return None
    with open(plan, encoding="utf-8", newline="") as f:
        text = f.read()
    new, n = re.subn(r"^%s(?:\r?\n\|[^\n]*)*" % re.escape(TABLE_HEAD), lambda m: table_text(tf), text, count=1, flags=re.M)
    if not n:
        return None
    write_atomic(plan, new, mode_from=plan)
    return plan


def cmd_reorder(tf, tid, before=None, after=None, needs=None, yes=False, request=None):
    """Move a task (with its worker group) before or after another, and/or replace its `needs`, as one write."""
    anchor_id = before or after
    if anchor_id is None and needs is None:
        raise Usage("give --before, --after or --needs")
    if needs is not None:
        parts = [] if needs.strip() in ("", "none") else [p.strip() for p in needs.split(",")]
        for p in parts:
            if not NEED_RE.match(p):
                raise Usage("bad needs entry %r" % p)
        needs = ", ".join(parts)

    with tasks_lock(tf):
        cur = TasksFile(tf.path)
        if cur.errors:
            return fail_grammar(cur)
        t = cur.task(tid)
        why = group_start_reason(cur, t)
        if why:
            raise Refused("%s: too late to change the order or needs of %s" % (why, tid))
        order = cur.tasks()
        old_ids, block = [x.id for x in order], cur.group(t)
        if anchor_id is not None:
            anchor = cur.task(anchor_id)
            if anchor in block:
                raise Usage("%s and %s share worker %s: the group moves as one" % (tid, anchor_id, t.get("worker"))
                            if anchor is not t else "cannot move %s next to itself" % tid)
            why = start_reason(cur, anchor) if before else None
            if why:
                raise Refused("%s: nothing can run before it any more" % why)
            order = [x for x in order if x not in block]
            at = order.index(anchor) + (0 if before else 1)
            order[at:at] = block
        new_ids = [x.id for x in order]
        old_needs = t.get("needs") or ""
        if needs is None:
            needs = old_needs
        if new_ids == old_ids and needs == old_needs:
            raise Usage("nothing to change: %s is already there, with those needs" % tid)

        # The task lines swap places among themselves; every other line of the file stays where it is.
        raw = list(cur.raw)
        for slot, x in zip(cur.tasks(), order):
            ln = TaskLine(slot.index, x.render())
            ln.cr = slot.cr
            if x is t and needs != old_needs:
                if needs and ln.find("needs") is None:
                    ln.segments.insert(ln.segments.index(tid) + 1, "needs " + needs)
                else:
                    ln.put("needs", needs)
            raw[slot.index] = ln.render()
        cand = TasksFile(cur.path, text="\n".join(raw))
        res = lint_result(cand, plan=True)
        if not cand.errors and needs != old_needs:
            base = stacked_on(cand, cand.by_id[tid])
            if base is not None and not all_needs(cand, cand.by_id[tid]) & {x.id for x in cand.group(base)}:
                res["errors"].append("%s: its brief starts its branch from %s's, so it must need %s; amend the brief first"
                                     % (tid, base.id, base.id))
        if res["errors"]:
            return fail_lint(res)

        said = []
        if new_ids != old_ids:
            said.append("Order: %s -> %s" % (", ".join(old_ids), ", ".join(new_ids)))
            if len(block) > 1:
                said.append("%s move together (worker %s)" % (", ".join(x.id for x in block), t.get("worker")))
        if needs != old_needs:
            said.append("%s needs: %s -> %s" % (tid, old_needs or "none", needs or "none"))
        say = ". ".join(said) + "."
        approved = cur.status == "approved"
        if approved and not (yes and request and request.strip()):
            raise Refused("not changed: the plan is approved, so this needs the person's yes "
                          "(--yes --request \"<their words>\"). %s" % say)
        write_atomic(cur.path, "\n".join(raw), mode_from=cur.path)
        plan = refresh_plan_table(cand)

    if approved:
        import watch  # imports this module
        watch.log_event(cur.prefix, {"event": "reordered", "task": tid, "by": "reorder", "why": say,
                                     "request": request})
    emit({"ok": True, "id": tid, "before": old_ids, "after": new_ids,
          "needs": {"before": old_needs or None, "after": needs or None}, "say": say, "plan": plan,
          "warnings": res["warnings"]})
    return 0


def ledger_median(kind, tier, effort):
    """(median dollars, n) of ledger worker lines for kind at tier:effort."""
    vals = []
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            for raw in f:
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(e, dict) or e.get("role") not in (None, "worker"):
                    continue
                if (e.get("kind") or "none") == kind and e.get("tier") == tier and e.get("effort") == effort \
                        and isinstance(e.get("dollars"), (int, float)):
                    vals.append(e["dollars"])
    except OSError:
        pass
    return (statistics.median(vals) if vals else None), len(vals)


def size_card(factors, kind=None):
    """The sizing card for six scores: tier, effort, advisor and the tasks-line segments."""
    c = dict(factors)
    tier, effort, advisor, low_ok = sizing_mapping(c)
    card = "D%d S%d V%d R%d N%d C%d → %s:%s · advisor %s" % (
        c["D"], c["S"], c["V"], c["R"], c["N"], c["C"], tier, effort, advisor)
    segs = ["tier " + tier, "effort " + effort] + (["advisor " + advisor] if advisor != "none" else []) \
        + (["kind " + kind] if kind else [])
    return {"card": card, "tier": tier, "effort": effort, "advisor": advisor,
            "segments": " · ".join(segs), "low_ok": low_ok}


def brief_title(text):
    m = re.search(r"^# T\d+:\s*(.+)$", text, re.M)
    return m.group(1).strip() if m else None


def brief_summary(text):
    """The paragraph under a brief's heading (what the task delivers and why), or None."""
    m = re.search(r"^# T\d+:.*\n\s*\n((?:(?!#|Follow ).*\S.*(?:\n|\Z))+)", text, re.M)
    return " ".join(m.group(1).split()) if m else None


def brief_size(text):
    m = re.search(r"Size:\s*(XS|S|M|L|XL)\b", text)
    return m.group(1) if m else None


TABLE_HEAD = "| ID | Title | Needs | Worker | Repo | Size | Tier | Gate |"


def table_text(tf):
    """The plan's Tasks table, rendered from the tasks file and the briefs."""
    rows = [TABLE_HEAD, "|---|---|---|---|---|---|---|---|"]
    for t in tf.tasks():
        try:
            with open(tf.brief_path(t), encoding="utf-8") as f:
                text = f.read()
        except OSError:
            text = ""
        tier = (t.get("tier") or "?") + (":" + t.get("effort") if t.get("effort") else "")
        if t.get("advisor"):
            tier += " + advisor " + t.get("advisor")
        gate = t.get("gate") or "?"
        gate = "cmd" if gate.startswith("cmd:") else gate
        needs = ", ".join(n for n in (t.get("needs") or "").split(", ") if n) or "none"
        rows.append("| [[%s-briefs/%s\\|%s]] | %s | %s | %s | `%s` | %s | %s | %s |" % (
            tf.prefix, t.id, t.id, (brief_title(text) or "?").replace("|", "/"), needs, t.get("worker") or "-",
            t.get("repo") or "?", brief_size(text) or "?", tier, gate))
    return "\n".join(rows)


def cmd_table(tf):
    if tf.errors:
        return fail_grammar(tf)
    print(table_text(tf))
    return 0


def projected_spend(tf, t):
    """(dollars, source) one attempt at t should cost: the ledger's median for its kind and tier:effort from 5
    runs up, else (None, None)."""
    median, n = ledger_median(t.get("kind") or "none", t.get("tier"), t.get("effort"))
    if median is not None and n >= 5:
        return median, "ledger median, n=%d" % n
    return None, None


def approval_text(tf):
    """What the person approves with the plan and cannot read off the task lines: who may merge each PR once
    pr.toml and the check card have had their say, and what the tasks should cost."""
    lines, total, priced = ["Merge policy and projected spend:"], 0, 0
    for t in tf.tasks():
        last = tf.group(t)[-1]
        if last is not t:
            merge = "no PR of its own (ships with %s)" % last.id
        else:
            try:
                merge = "merge " + merge_settings(tf, t)[0]
                said = t.get("merge") or "never"
                if merge != "merge " + said:
                    why = merge_cap(tf, t)[1] or "pr.toml"
                    merge += " (the line says %s; tightened by %s)" % (said, why)
            except Usage as e:
                merge = "merge unknown: %s" % e
        dollars, source = projected_spend(tf, t)
        if dollars is not None:
            total, priced = total + dollars, priced + 1
        lines.append("- %s: %s · %s" % (t.id, merge, "no cost data yet" if dollars is None
                                        else "$%.2f (%s)" % (dollars, source)))
    count = len(tf.tasks())
    if priced:
        lines.append("Projected: $%.2f%s, at list price, if each passes first time."
                     % (total, "" if priced == count else " for %d of %d tasks" % (priced, count)))
    return "\n".join(lines)


def cmd_approval(tf):
    if tf.errors:
        return fail_grammar(tf)
    print(approval_text(tf))
    return 0


SHELL_WORDS = {"!", "(", "{", "[", "[[", "test", "true", "false", "cd", "set", "export", "exec", "env", "time",
               "source", ".", "if", "for", "while", "command", "builtin", "eval"}


def gate_word(cmd):
    """The program a cmd gate runs first, skipping VAR=value assignments; None for a shell keyword."""
    for word in cmd.strip().split():
        if "=" in word and not word.startswith(("-", "/", ".")) and word.split("=")[0].isidentifier():
            continue
        return None if word in SHELL_WORDS else word
    return None


def lint_plan(tf):
    """Mechanical plan checks, so the plan reviewer reads them instead of re-deriving them."""
    errors, warnings = [], []
    for t in tf.tasks():
        try:
            for nid, _ in t.needs():
                other = tf.by_id.get(nid)
                if other is not None and comes_after(other, t):
                    errors.append("%s: needs %s, which comes after it" % (t.id, nid))
        except ValueError:
            pass
        # A task that is not last in its worker group has no PR of its own.
        if tf.group(t)[-1] is t and t.get("merge") is None:
            errors.append("%s: PR task has no merge (ask the person: auto, ask or never)" % t.id)
        gate = t.get("gate") or ""
        if gate.startswith("cmd:"):
            word = gate_word(gate[4:])
            repo = tf.repo_abs(t.get("repo"))
            if word and not shutil.which(word) and not (repo and os.path.exists(os.path.join(repo, word))):
                warnings.append("%s: the gate's first word %r is not on PATH or in the repo; "
                                "check the task creates it" % (t.id, word))
        try:
            text = tf.read_brief(t)
        except OSError:
            continue
        m = re.search(r"Branch:\s*`?([^`\s,]+)`?", text)
        if m and m.group(1) != "none" and m.group(1) != tf.branch_name(t):
            errors.append("%s: the brief's branch %s is not its group's branch %s; tasks that share a PR "
                          "share a worker" % (t.id, m.group(1), tf.branch_name(t)))
    plan = tf.doc_path("plans", "-plan.md")
    if plan is None:
        warnings.append("no plan file next to the tasks file")
        return errors, warnings
    with open(plan, encoding="utf-8") as f:
        text = f.read()
    m = re.search(r"^## Coverage\s*$(.*?)(?=^## |\Z)", text, re.M | re.S)
    if m is None:
        errors.append("the plan has no '## Coverage' section")
    else:
        rows = [r for r in m.group(1).splitlines() if r.strip().startswith("|")][2:]
        if not rows:
            errors.append("the Coverage table has no rows")
        for r in rows:
            cells = [c.strip() for c in r.strip().strip("|").split("|")]
            ids = re.findall(r"\bT\d+\b", cells[-1]) if cells else []
            if len(cells) < 2 or not cells[0] or not ids:
                errors.append("Coverage row with no task: %s" % r.strip())
            for i in ids:
                if i not in tf.by_id:
                    errors.append("Coverage names %s, which is not a task" % i)
        covered = {i for r in rows for i in re.findall(r"\bT\d+\b", r)}
        for t in tf.tasks():
            if t.id not in covered:
                warnings.append("%s covers no acceptance criterion in the Coverage table" % t.id)
    return errors, warnings


def claude_trusted():
    """Folders Claude Code has an exact trust entry for (read-only)."""
    base = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~")
    try:
        with open(os.path.join(base, ".claude.json"), encoding="utf-8") as f:
            projects = json.load(f).get("projects", {})
    except (OSError, ValueError, AttributeError):
        return set()
    return {p for p, v in projects.items()
            if isinstance(v, dict) and v.get("hasTrustDialogAccepted") is True}


def ask_rules(repo):
    """Permission rules that stop an agent even in auto mode (read-only)."""
    home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    files = ["/etc/claude-code/managed-settings.json",
             "/Library/Application Support/ClaudeCode/managed-settings.json",
             os.path.join(home, "settings.json"),
             os.path.join(repo, ".claude", "settings.json"),
             os.path.join(repo, ".claude", "settings.local.json")]
    rules = []
    for path in files:
        try:
            with open(path, encoding="utf-8") as f:
                found = json.load(f).get("permissions", {}).get("ask", [])
        except (OSError, ValueError, AttributeError):
            continue
        if isinstance(found, list):
            rules.extend(r for r in found if isinstance(r, str) and r not in rules)
    return rules


class Refused(Exception):
    """Exit 4: git would not do it safely, or `reorder` must not (a started task, no yes)."""


def git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True)
    if check and r.returncode:
        raise Refused("git %s: %s" % (" ".join(args), r.stderr.strip()))
    return r.stdout.strip() if r.returncode == 0 else None


def prev_path(tf, t):
    """Where a legacy in-place previous branch was kept before worktrees."""
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.prev" % tf.group(t)[0].id)


def worktree_marker(tf, t):
    """Where the group's Herdr git worktree root path is recorded."""
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.worktree" % tf.group(t)[0].id)


def worktree_of(tf, t):
    """The group's recorded worktree root while that folder exists, else None. Runs no git."""
    try:
        with open(worktree_marker(tf, t), encoding="utf-8") as f:
            path = f.read().strip()
    except OSError:
        return None
    return path if os.path.isdir(path) else None


def herdr_worktrees_config():
    """[worktrees] directory from Herdr's config.toml, if present and readable."""
    path = os.environ.get("HERDR_CONFIG_PATH")
    if not path:
        base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
        path = os.path.join(base, "herdr", "config.toml")
    path = os.path.expanduser(path)
    if not os.path.isfile(path):
        return None
    try:
        data = read_toml(path)
    except Usage:
        return None
    wt = data.get("worktrees") if isinstance(data, dict) else None
    d = wt.get("directory") if isinstance(wt, dict) else None
    return os.path.expanduser(d.strip()) if isinstance(d, str) and d.strip() else None


def worktrees_root():
    """Where Herdr git worktrees live: $HSK_WORKTREES, else Herdr's [worktrees] directory, else ~/.herdr/worktrees."""
    if os.environ.get("HSK_WORKTREES"):
        return os.path.abspath(os.path.expanduser(os.environ["HSK_WORKTREES"]))
    cfg_dir = herdr_worktrees_config()
    if cfg_dir:
        return os.path.abspath(cfg_dir)
    return os.path.abspath(os.path.expanduser("~/.herdr/worktrees"))


def git_repo(tf, t):
    repo = tf.repo_abs(t.get("repo"))
    if repo is None or not os.path.isdir(repo):
        return None
    return repo if git(repo, "rev-parse", "--git-dir", check=False) is not None else None


def repo_top_and_sub(repo):
    """(toplevel_realpath, relative_subfolder_or_dot) for a path inside a git worktree."""
    top = os.path.realpath(git(repo, "rev-parse", "--show-toplevel"))
    rel = os.path.relpath(os.path.realpath(repo), top)
    return top, ("." if rel == "." else rel)


def common_git_dir(repo):
    raw = git(repo, "rev-parse", "--git-common-dir", check=False)
    return os.path.realpath(os.path.join(repo, raw)) if raw else None


def worktree_top_for(tf, t, repo_top):
    """Deterministic Herdr worktree root for task t's group: <worktrees_root>/<repo>/<branch-slug>."""
    branch = tf.branch_name(t)
    repo_name = re.sub(r"[^A-Za-z0-9._-]+", "-", os.path.basename(repo_top) or "repo").strip("-") or "repo"
    slug = re.sub(r"[^A-Za-z0-9._-]+", "-", branch).strip("-") or t.id
    root = worktrees_root()
    candidate = os.path.join(root, repo_name, slug)
    if os.path.isdir(candidate):
        cand_common = common_git_dir(candidate)
        main_common = common_git_dir(repo_top)
        if cand_common and main_common and cand_common != main_common:
            short = hashlib.sha1(repo_top.encode("utf-8")).hexdigest()[:8]
            candidate = os.path.join(root, "%s-%s" % (repo_name, short), slug)
    return candidate


def read_worktree_top(tf, t):
    """The existing worktree root of t's group if it is still a live git checkout on disk, else None."""
    marker = worktree_marker(tf, t)
    try:
        with open(marker, encoding="utf-8") as f:
            wt_top = f.read().strip()
    except OSError:
        wt_top = None
    if wt_top and os.path.isdir(wt_top) and git(wt_top, "rev-parse", "--git-dir", check=False) is not None:
        return wt_top
    repo = git_repo(tf, t)
    if repo is None:
        return None
    repo_top, _ = repo_top_and_sub(repo)
    cand = worktree_top_for(tf, t, repo_top)
    if os.path.isdir(cand) and common_git_dir(cand) == common_git_dir(repo_top):
        return cand
    return None


def task_worktree(tf, t):
    """The worktree working directory for task t (including any repo subfolder), or None when absent."""
    wt_top = read_worktree_top(tf, t)
    if wt_top is None:
        return None
    repo = git_repo(tf, t)
    if repo is None:
        return wt_top
    _, sub = repo_top_and_sub(repo)
    return wt_top if sub == "." else os.path.join(wt_top, sub)


def work_git_repo(tf, t):
    """The git checkout where task t's worker operates: its worktree if created, else the main repo."""
    return task_worktree(tf, t) or git_repo(tf, t)


def kit_paths(tf, repo):
    """This kit's own folders that lie inside the repo (or its main worktree), relative to its root."""
    top = os.path.realpath(git(repo, "rev-parse", "--show-toplevel"))
    roots = [top]
    common = common_git_dir(repo)
    if common and os.path.basename(common) == ".git":
        main_top = os.path.dirname(common)
        if main_top not in roots:
            roots.append(main_top)
    out = []
    for folder in (tf.dir, os.path.join(tf.spec_dir, "specs")):
        real = os.path.realpath(folder)
        for root in roots:
            rel = os.path.relpath(real, root)
            if rel != os.pardir and not rel.startswith(os.pardir + os.sep):
                if rel not in out:
                    out.append(rel)
                break
    return out


def own_files_excluded(tf, repo):
    """Pathspec for everything but this kit's specs and plans, which may live in the repo."""
    return ["--", ":/"] + [":(top,exclude)" + rel for rel in kit_paths(tf, repo)]


def kit_files_differ(tf, repo, old, new):
    """Whether moving between two commits would rewrite or delete the kit's own files."""
    paths = [":(top)" + rel for rel in kit_paths(tf, repo)]
    return bool(paths) and bool(git(repo, "diff", "--no-relative", "--name-only", old, new, "--", *paths))


def switch(tf, repo, *args, to):
    if to and kit_files_differ(tf, repo, "HEAD", to):
        raise Refused("switching to %s would change the specs or plans in %s: they are committed "
                      "there and differ" % (to, repo))
    git(repo, "switch", *args)


def require_clean_dir(tf, repo):
    """Refuse when `repo` has uncommitted changes to tracked files. Untracked files stay."""
    if git(repo, "status", "--porcelain", "--untracked-files=no", *own_files_excluded(tf, repo)):
        raise Refused("%s has uncommitted changes" % repo)
    return repo


def require_repo(tf, t):
    """The task's git repo, with no uncommitted change to a tracked file. Untracked files stay."""
    repo = git_repo(tf, t)
    if repo is None:
        return None
    return require_clean_dir(tf, repo)


def current_branch(repo):
    return git(repo, "symbolic-ref", "--short", "-q", "HEAD", check=False)


def head_of_branch(tf, t):
    repo = git_repo(tf, t)
    if repo is None:
        return None
    return git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + tf.branch_name(t), check=False)


def base_path(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.base" % tf.group(t)[0].id)


def cmd_branch(tf, tid, base):
    """Create or reuse a Herdr git worktree for task tid's group, leaving the main repo untouched."""
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    branch = tf.branch_name(t)
    repo = git_repo(tf, t)
    if repo is None:
        emit({"branch": None, "worktree": None, "created": False})
        return 0
    repo_top, sub = repo_top_and_sub(repo)
    # A group's first attempt starts it afresh, so an older run's base is stale.
    fresh = t is tf.group(t)[0] and not t.get("attempts")

    def record_marker(wt_top):
        os.makedirs(os.path.dirname(worktree_marker(tf, t)), exist_ok=True)
        with open(worktree_marker(tf, t), "w", encoding="utf-8") as f:
            f.write(wt_top + "\n")

    def record_base(wt_top):
        os.makedirs(os.path.dirname(base_path(tf, t)), exist_ok=True)
        with open(base_path(tf, t), "w", encoding="utf-8") as f:
            f.write(git(wt_top, "rev-parse", "HEAD") + "\n")

    def cwd_of(wt_top):
        return wt_top if sub == "." else os.path.join(wt_top, sub)

    wt_top = read_worktree_top(tf, t)
    if wt_top is not None:
        cur = current_branch(wt_top)
        if cur != branch:
            require_clean_dir(tf, wt_top)
            exists = git(repo_top, "rev-parse", "--verify", "-q", "refs/heads/" + branch, check=False)
            if exists:
                switch(tf, wt_top, branch, to=branch)
            else:
                switch(tf, wt_top, "-c", branch, *([base] if base else []), to=base)
        record_marker(wt_top)
        if fresh:
            record_base(wt_top)
        emit({"branch": branch, "worktree": cwd_of(wt_top), "created": False})
        return 0

    git(repo_top, "worktree", "prune", check=False)
    wt_top = worktree_top_for(tf, t, repo_top)
    os.makedirs(os.path.dirname(wt_top), exist_ok=True)
    exists = git(repo_top, "rev-parse", "--verify", "-q", "refs/heads/" + branch, check=False)
    if exists:
        git(repo_top, "worktree", "add", wt_top, branch)
    else:
        git(repo_top, "worktree", "add", "-b", branch, wt_top, base or "HEAD")
    record_marker(wt_top)
    if fresh or not exists:
        record_base(wt_top)
    emit({"branch": branch, "worktree": cwd_of(wt_top), "created": not exists})
    return 0


def remove_worktree(tf, t, force=False):
    """Remove t's group worktree if present. Unless `force`, refuses uncommitted tracked changes."""
    wt_top = read_worktree_top(tf, t)
    marker = worktree_marker(tf, t)
    if wt_top is None:
        if os.path.exists(marker):
            try:
                os.unlink(marker)
            except OSError:
                pass
        return None
    repo = git_repo(tf, t)
    _, sub = repo_top_and_sub(repo) if repo else (wt_top, ".")
    wt_cwd = wt_top if sub == "." else os.path.join(wt_top, sub)
    if not force:
        require_clean_dir(tf, wt_top)
    if repo is not None:
        repo_top, _ = repo_top_and_sub(repo)
        git(repo_top, "worktree", "remove", "--force", wt_top)
        git(repo_top, "worktree", "prune", check=False)
    else:
        shutil.rmtree(wt_top)
    try:
        os.rmdir(os.path.dirname(wt_top))
    except OSError:
        pass
    if os.path.exists(marker):
        try:
            os.unlink(marker)
        except OSError:
            pass
    return wt_cwd


def cleanup_merged_worktree(tf, t):
    """Once a task's PR is recorded `merged` (and no unmerged sibling shares its group), remove its worktree."""
    group = tf.group(t)
    if any(x.get("pr") and not x.get("merged") for x in group):
        return
    try:
        remove_worktree(tf, t, force=True)
    except (Refused, OSError):
        pass


def cmd_restore(tf, tid):
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    removed = remove_worktree(tf, t, force=False)
    if removed is not None:
        emit({"restored": removed, "worktree": removed})
        return 0
    # Legacy fallback for runs started before worktrees that wrote .T<n>.prev.
    try:
        with open(prev_path(tf, t), encoding="utf-8") as f:
            previous = f.read().strip()
    except OSError:
        emit({"restored": None})
        return 0
    repo = require_repo(tf, t)
    if repo is not None:
        is_branch = git(repo, "rev-parse", "--verify", "-q", "refs/heads/" + previous, check=False)
        switch(tf, repo, *([previous] if is_branch else ["--detach", previous]), to=previous)
    os.unlink(prev_path(tf, t))
    emit({"restored": previous})
    return 0


IN_PROGRESS = ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply",
               "BISECT_LOG")


def reset_target(tf, t):
    """(commit, None) to go back to, or (None, why not)."""
    earlier = [x for x in tf.group(t) if x.index < t.index and x.get("status") in PASSED]
    if any(not x.get("head") for x in earlier):
        return None, "a passed task has no recorded commit"
    if earlier:
        return earlier[-1].get("head"), None
    try:
        with open(base_path(tf, t), encoding="utf-8") as f:
            return f.read().strip(), None
    except OSError:
        return None, "no recorded commit to go back to"


def pushed(repo, branch, target):
    """Why the commits after target count as published, or None. Asks the remotes themselves."""
    local = git(repo, "rev-list", target + "..HEAD").split()
    if len(git(repo, "rev-list", target + "..HEAD", "--not", "--remotes").split()) != len(local):
        return "already pushed; resetting would need a force push"
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0")
    if "GIT_SSH_COMMAND" not in env and not git(repo, "config", "core.sshCommand", check=False):
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"  # never wait at a passphrase prompt
    for remote in git(repo, "remote").split():
        try:
            r = subprocess.run(["git", "-C", repo, "ls-remote", remote, "refs/heads/" + branch],
                               capture_output=True, text=True, env=env, timeout=60,
                               stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            r = None
        if r is None or r.returncode:
            return "cannot ask remote %s whether the branch was pushed" % remote
        for line_ in r.stdout.splitlines():
            sha = line_.split()[0]
            if git(repo, "merge-base", "--is-ancestor", sha, target, check=False) is None:
                return "already pushed to %s; resetting would need a force push" % remote
    return None


def reset_refusal(tf, t, repo, branch, target):
    """Every reason not to reset, checked before anything is changed."""
    for name in IN_PROGRESS:
        path = git(repo, "rev-parse", "--git-path", name)
        if os.path.exists(os.path.join(repo, path)):
            return "a merge, rebase, cherry-pick, revert or bisect is in progress"
    if git(repo, "rev-parse", "--verify", "-q", target + "^{commit}", check=False) is None:
        return "the recorded commit %s does not exist" % target
    if git(repo, "merge-base", "--is-ancestor", target, "HEAD", check=False) is None:
        return "the recorded commit is not part of %s any more" % branch
    if kit_files_differ(tf, repo, target, "HEAD"):
        return "the attempt committed the specs or plans; resetting would rewrite them"
    if any(l[:2] in ("1 ", "2 ") and l.split()[2].startswith("S")
           for l in git(repo, "status", "--porcelain=v2").splitlines()) or any(
               "160000" in l.split("\t")[0]
               for l in git(repo, "diff", "--raw", target, "HEAD").splitlines()):
        return "a submodule changed"
    top = git(repo, "rev-parse", "--show-toplevel")
    dropped = git(repo, "diff", "--no-relative", "--name-only", "--no-renames", "-z",
                  "--diff-filter=D", target, "HEAD")
    # Tracked at the target, untracked now, still on disk: the reset would overwrite it.
    gone = git(repo, "diff", "--no-relative", "--name-only", "--no-renames", "-z",
               "--diff-filter=D", "--cached", target)
    for name in set((dropped + "\0" + gone).split("\0")):
        if name and os.path.lexists(os.path.join(top, name)):
            return "%s is no longer tracked but is still on disk; the reset would overwrite it" % name
    if not git(repo, "rev-list", target + "..HEAD"):
        return None  # No commits to discard, so nothing published can be lost.
    return pushed(repo, branch, target)


def snapshot_commit(tf, repo, message):
    """A commit of the tracked and added files as they are now, without the specs and plans.

    Built in a copy of the index, so the checkout and the real index do not change."""
    index = os.path.join(repo, git(repo, "rev-parse", "--git-path", "index"))
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, "index")
        if os.path.exists(index):
            shutil.copy(index, copy)
        env = dict(os.environ, GIT_INDEX_FILE=copy)

        def run(*args):
            r = subprocess.run(["git", "-C", repo] + list(args), capture_output=True, text=True,
                               env=env)
            if r.returncode:
                raise Refused("git %s: %s" % (" ".join(args), r.stderr.strip()))
            return r.stdout.strip()

        run("add", "-u", *own_files_excluded(tf, repo))
        for rel in kit_paths(tf, repo):
            run("reset", "-q", "HEAD", "--", ":(top)" + rel)
        return run("commit-tree", run("write-tree"), "-p", "HEAD", "-m", message)


def cmd_reset(tf, tid):
    """After a killed attempt: back to the last passed commit, keeping the attempt on a branch.

    Untracked files are never moved. Uncommitted changes to tracked files are saved in the
    backup branch's last commit."""
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    repo = work_git_repo(tf, t)
    branch = tf.branch_name(t)

    def skipped(reason):
        emit({"reset": False, "reason": reason})
        return 0

    if repo is None:
        return skipped("not a git repo")
    if current_branch(repo) != branch:
        return skipped("the repo is not on %s" % branch)
    target, reason = reset_target(tf, t)
    reason = reason or reset_refusal(tf, t, repo, branch, target)
    if reason:
        return skipped(reason)

    paths = own_files_excluded(tf, repo)
    changed = set()
    for extra in ([], ["--cached"]):
        out = git(repo, "diff", "--no-relative", "--name-only", "--no-renames", "-z", *extra,
                  "HEAD", *paths)
        changed.update(x for x in out.split("\0") if x)
    top = git(repo, "rev-parse", "--show-toplevel")
    snapshot = snapshot_commit(tf, repo, "%s: %s uncommitted" % (branch, tid)) if changed else ""
    keep = snapshot or git(repo, "rev-parse", "HEAD")
    backup = None
    if keep != git(repo, "rev-parse", target):
        k = 1
        while git(repo, "rev-parse", "--verify", "-q",
                  "refs/heads/%s-failed-%d" % (branch, k), check=False):
            k += 1
        backup = "%s-failed-%d" % (branch, k)
        git(repo, "branch", backup, keep)
    try:
        if changed:
            git(top, "--literal-pathspecs", "restore", "--source=HEAD", "--staged", "--worktree",
                "--", *sorted(changed))
        git(repo, "reset", "--keep", target)
    except Refused:
        # git may have rewritten some files before it failed: return those to HEAD first.
        moved = git(top, "diff", "--no-relative", "--name-only", "--no-renames", "-z",
                    "--diff-filter=a", target, "HEAD", *paths)
        for name in moved.split("\0"):
            if name:
                git(top, "--literal-pathspecs", "restore", "--source=HEAD", "--worktree", "--",
                    name, check=False)
        if snapshot:
            # Put the contents back (they come back staged).
            git(top, "--literal-pathspecs", "restore", "--source=" + snapshot, "--staged",
                "--worktree", "--", *sorted(changed), check=False)
        raise
    left = git(top, "ls-files", "--others", "--exclude-standard", *paths).splitlines()
    emit({"reset": True, "to": target, "backup": backup, "uncommitted": bool(snapshot),
          "untracked": left[:20]})
    return 0


def run_check(tf, t, command, suffix, timeout):
    """Run a shell command in the task's worktree (or repo when none), output to <handoffs>/T<n>-<suffix>.log."""
    return run_timed(tf, t, command, suffix, timeout)[:2]


def run_timed(tf, t, command, suffix, timeout, env=None):
    """Like `run_check`, and also say whether the timeout fired, which the exit code (124) cannot.
    `env` is added to the command's environment."""
    log = os.path.join(os.path.dirname(tf.handoff_path(t)), "%s-%s.log" % (t.id, suffix))
    os.makedirs(os.path.dirname(log), exist_ok=True)
    cwd = task_worktree(tf, t) if suffix == "gate" else None
    cwd = cwd or tf.repo_abs(t.get("repo"))
    if cwd is None or not os.path.isdir(cwd):
        raise Usage("%s: repo %s is not a folder" % (t.id, cwd))
    with open(log, "wb") as f:
        # Its own process group, so a timeout also ends what the command started.
        proc = subprocess.Popen(["bash", "-c", command], cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=f, stderr=subprocess.STDOUT, start_new_session=True,
                                env=dict(os.environ, **(env or {})))
        timed_out = False
        try:
            code = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
            code, timed_out = 124, True
    return code, log, timed_out


TAIL_LINES = 80
EX_TEMPFAIL = 75  # a verify command exits with this when it cannot evaluate
ERROR_RE = re.compile(r"error|fail|traceback|exception|assert|panic|not found|denied|ENOSPC", re.I)


def write_tail(log):
    """<log>.tail.log beside the log: lines that look like errors, then the last 80 lines. Retry and
    triage messages name the tail; the full log stays for the person."""
    try:
        with open(log, encoding="utf-8", errors="replace") as f:
            lines = f.read().splitlines()
    except OSError:
        return None
    last = lines[-TAIL_LINES:]
    head = len(lines) - len(last)
    errors = [("%d: %s" % (i + 1, l)) for i, l in enumerate(lines[:head]) if ERROR_RE.search(l)][-40:]
    out = []
    if errors:
        out += ["# Lines before the tail that look like errors (line: text)"] + errors + [""]
    out += ["# The last %d of %d lines" % (len(last), len(lines))] + last
    tail = log[:-len(".log")] + ".tail.log"
    with open(tail, "w", encoding="utf-8") as f:
        f.write("\n".join(out) + "\n")
    return tail


def cmd_gate(tf, tid, timeout):
    """Run a cmd gate. Output goes to a log, so the coordinator never has to read it."""
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    gate = t.get("gate") or ""
    if not gate.startswith("cmd:"):
        raise Usage("%s has no cmd gate" % tid)
    code, log = run_check(tf, t, gate[4:], "gate", timeout)
    emit({"passed": code == 0, "exit": code, "log": log, "tail": write_tail(log)})
    return 0 if code == 0 else 5


def config_dir():
    return os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "herdr-spec-kit")


def folder_key(repo_abs):
    """The path of a repo under gates/folders/: relative to home when inside it, else the absolute path
    without its leading slash. It mirrors the checkout layout, e.g. code/github.com/<org>/<repo>."""
    home = os.path.normpath(os.path.expanduser("~"))
    if repo_abs == home or repo_abs.startswith(home + os.sep):
        return os.path.relpath(repo_abs, home)
    return repo_abs.lstrip(os.sep)


def gate_rule(tf, t, gate_file=None, toml=False):
    """Which `pr` gate file applies to task t: `pr.md`, or with toml `pr.toml`. Session (--gate-file, else
    gate_override, each only when its suffix fits), then the nearest folder, then the machine, else none.
    A named session file that is missing is reported as missing, never a reason to fall back to a weaker
    rule."""
    name = "pr.toml" if toml else "pr.md"
    base = os.path.join(config_dir(), "gates")
    fits = [p for p in (gate_file, tf.frontmatter("gate_override")) if p and p.endswith(".toml") == toml]
    if fits:
        p = os.path.expanduser(fits[0])
        if not os.path.isabs(p):
            p = os.path.join(tf.dir, p)
        p = os.path.normpath(p)
        if not os.path.isfile(p):
            return {"source": "session", "path": None, "missing": p}
        return {"source": "session", "path": p}
    repo = tf.repo_abs(t.get("repo"))
    if repo:
        key = folder_key(repo)
        folders = os.path.join(base, "folders")
        while key and key != ".":
            p = os.path.join(folders, key, name)
            if os.path.isfile(p):
                return {"source": "folder", "path": p}
            key = os.path.dirname(key)
    p = os.path.join(base, name)
    if os.path.isfile(p):
        return {"source": "machine", "path": p}
    return {"source": "none", "path": None}


def cmd_gate_rule(tf, tid, gate_file, toml=False):
    """Say which `pr` gate rule file (or with toml, which `pr.toml`) applies. Prints the path, never the
    file's text, and never invents a rule."""
    if tf.errors:
        return fail_grammar(tf)
    emit(gate_rule(tf, tf.task(tid), gate_file, toml))
    return 0


DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
DURATION_RE = re.compile(r"^(\d+)([smhd])$")


def parse_duration(value):
    """Seconds in a duration such as "5m", "15m", "1h" or "1d"."""
    m = DURATION_RE.match(value) if isinstance(value, str) else None
    if not m:
        raise Usage("bad duration %r (for example \"15m\", \"4h\" or \"1d\")" % (value,))
    return int(m.group(1)) * DURATION_UNITS[m.group(2)]


# pr.toml: per section, key -> (kind, allowed values or None, default). Durations default as text and load
# as seconds. Kit defaults name no CI vendor or host: [ci."<host>"] tables come only from the person.
PR_TOML = {
    "checks": {
        "require": ("require", ("all", "required", "none"), "all"),
        "on_fail": ("choice", ("fix", "ask"), "fix"),
        "max_fix_rounds": ("count", None, 2),
        "rerun_failed_actions": ("bool", None, False),
    },
    "approval": {
        "require": ("choice", ("forge", "none"), "forge"),
        "feedback": ("choice", ("humans", "bots", "all", "none"), "humans"),
        "bots": ("nonempty_strings", None, []),
        "cleared_by_push": ("bool", None, None),
        "assessment_pattern": ("level_pattern", None, None),
    },
    "merge": {
        "policy": ("choice", MERGE_POLICIES, None),
        "method": ("choice", ("squash", "merge", "rebase", "queue"), "squash"),
        "delete_branch": ("bool", None, False),
        "when": ("string", None, None),
        "after_merge": ("choice", AFTER_MERGE, "none"),
        "on_verify_fail": ("choice", ("block", "revert_pr"), "block"),
    },
    "timing": {
        "no_checks": ("duration", None, "15m"),
        "checks": ("duration", None, "15m"),
        "bot_review": ("duration", None, "20m"),
        "approval": ("duration", None, "4h"),
        "queue": ("duration", None, "30m"),
        "main_ci": ("duration", None, "30m"),
    },
    "hooks": {
        "on_ready": ("string", None, None),
        "on_merged": ("string", None, None),
    },
    "fix": {
        "instructions": ("string", None, None),
        "instructions_file": ("string", None, None),
        "feedback_instructions": ("string", None, None),
        "feedback_instructions_file": ("string", None, None),
        "checks_instructions": ("string", None, None),
        "checks_instructions_file": ("string", None, None),
    },
}
PR_TOML_CI = {k: ("string", None, None) for k in ("mcp", "hint", "log", "rerun")}
PR_TOML_REREQUEST = {"cmd": ("nonempty_string", None, None)}


def read_toml(path):
    """A TOML file parsed, the way kitconfig.load reads config.toml; Usage when it cannot be read."""
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise Usage("cannot read %s: %s" % (path, e.strerror))
    if not data.strip():
        return {}
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise Usage("reading %s needs Python 3.11+ or the tomli package" % path)
    try:
        return tomllib.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise Usage("cannot read %s: %s" % (path, e))


def pr_toml_section(table, spec, where, path):
    if not isinstance(table, dict):
        raise Usage("%s: %s must be a table" % (path, where))
    for k in table:
        if k not in spec:
            raise Usage("%s: %s %s is not a pr.toml key (known: %s)" % (path, where, k, ", ".join(spec)))
    out = {}
    for k, (kind, allowed, default) in spec.items():
        name = "%s %s" % (where, k)
        if k not in table:
            out[k] = parse_duration(default) if kind == "duration" else (list(default) if isinstance(default, list) else default)
            continue
        v = table[k]
        if kind == "choice":
            ok = isinstance(v, str) and v in allowed
            want = "one of %s" % ", ".join('"%s"' % a for a in allowed)
        elif kind == "require":
            ok = (isinstance(v, str) and v in allowed) or (
                isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v))
            want = "one of %s, or a list of check names" % ", ".join('"%s"' % a for a in allowed)
        elif kind == "count":
            ok = isinstance(v, int) and not isinstance(v, bool) and v >= 0
            want = "a whole number >= 0"
        elif kind == "bool":
            ok = isinstance(v, bool)
            want = "true or false"
        elif kind == "strings":
            ok = isinstance(v, list) and all(isinstance(x, str) for x in v)
            want = "a list of strings"
        elif kind == "nonempty_strings":
            ok = isinstance(v, list) and all(isinstance(x, str) and x.strip() for x in v)
            want = "a list of non-empty strings"
        elif kind == "string":
            ok = isinstance(v, str)
            want = "a string"
        elif kind == "nonempty_string":
            ok = isinstance(v, str) and bool(v.strip())
            want = "a non-empty string"
        elif kind == "level_pattern":
            try:
                ok = isinstance(v, str) and "level" in re.compile(v).groupindex
            except re.error:
                ok = False
            want = "a regular expression with a named group `level`, such as \"Risk:\\s*(?P<level>low|medium|high)\""
        else:  # duration
            ok = isinstance(v, str) and bool(DURATION_RE.match(v))
            want = 'a duration such as "15m", "4h" or "1d"'
            if ok:
                v = parse_duration(v)
        if not ok:
            raise Usage("%s: %s is %r; it must be %s" % (path, name, v, want))
        out[k] = v
    return out


def pr_toml(tf, t, gate_file=None):
    """(settings, source, path): the task's pr.toml validated, with a default for every key; with no file,
    the defaults. Unknown keys and bad values raise Usage naming the key."""
    if isinstance(t, str):
        t = tf.task(t)
    found = gate_rule(tf, t, gate_file, toml=True)
    if found.get("missing"):
        raise Usage("the session pr.toml %s does not exist" % found["missing"])
    path = found["path"]
    data = read_toml(path) if path else {}
    where_file = path or "pr.toml"
    for k in data:
        if k not in PR_TOML and k != "ci":
            raise Usage("%s: [%s] is not a pr.toml table (known: %s, ci)" % (where_file, k, ", ".join(PR_TOML)))
    settings = {}
    for section, spec in PR_TOML.items():
        raw_sec = data.get(section, {})
        if section == "approval" and isinstance(raw_sec, dict) and "rerequest" in raw_sec:
            raw_sec = {k: v for k, v in raw_sec.items() if k != "rerequest"}
        settings[section] = pr_toml_section(raw_sec, spec, "[%s]" % section, where_file)
    raw_app = data.get("approval", {})
    rereq = raw_app.get("rerequest", {}) if isinstance(raw_app, dict) else {}
    if not isinstance(rereq, dict):
        raise Usage('%s: [approval.rerequest] must hold [approval.rerequest."<bot>"] tables' % where_file)
    settings["approval"]["rerequest"] = {
        bot: pr_toml_section(v, PR_TOML_REREQUEST, '[approval.rerequest."%s"]' % bot, where_file)
        for bot, v in rereq.items()
    }
    ci = data.get("ci", {})
    if not isinstance(ci, dict):
        raise Usage('%s: [ci] must hold [ci."<host>"] tables' % where_file)
    settings["ci"] = {host: pr_toml_section(v, PR_TOML_CI, '[ci."%s"]' % host, where_file) for host, v in ci.items()}
    order = ("checks", "approval", "merge", "timing", "ci", "hooks", "fix")
    return {k: settings[k] for k in order}, found["source"], path


def verify_result(code, timed_out):
    """`unknown` means the check could not be evaluated; it is never a pass."""
    if timed_out or code == EX_TEMPFAIL:
        return "unknown"
    return "pass" if code == 0 else "fail"


STEP_RE = re.compile(r"^STEP \d+ .+: (pass|fail|unknown)\b")


def step_lines(log):
    with open(log, encoding="utf-8", errors="replace") as f:
        return [l for l in f.read().split("\n") if STEP_RE.match(l)]


def check_command(spec):
    """(kb, card name, shell command, why) for the `<card> <args>` of a check. `why` says why the card may
    not run, and then there is no command."""
    try:
        words = shlex.split(spec)
        name, args = words[0], words[1:]
    except (ValueError, IndexError):
        raise Usage("bad verify check: %r" % spec)
    try:
        config, kb = kb_config()
        kb = os.path.abspath(kb)  # the script runs in the task's repo
        card = None if "/" in name or ".." in name else profiles.read_card(kb, name)
        if card is None:
            return kb, name, None, "card %s is missing" % name
        if card["status"] != "approved":
            return kb, name, None, "card %s is %s, not approved" % (name, card["status"] or "without a status")
        errors, _, script = profiles.inspect_card(kb, name, profiles.deny_list(config))
    except profiles.Error as e:
        raise Usage(str(e))
    path = os.path.join(kb, "checks", card["run"])
    if errors:
        why = "card %s fails lint: %s" % (name, "; ".join(errors))
    elif len(args) != len(card["params"]):
        why = "card %s takes %d args, got %d" % (name, len(card["params"]), len(args))
    elif hashlib.sha256(script).hexdigest() != card["sha256"]:
        why = "card %s: the script's sha256 is not the approved one; approve the card again" % name
    elif not os.access(path, os.X_OK):
        why = "card %s: script %s is not executable" % (name, path)
    else:
        return kb, name, " ".join(shlex.quote(w) for w in [path] + args), None
    return kb, name, None, why


def cmd_verify(tf, tid, timeout, phase="after"):
    """Run a task's verify command or check card; an `after` pass records `verified`, nothing else does."""
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    verify = t.get("verify") or ""
    card = env = None
    if verify.startswith("check:"):
        kb, card, command, why = check_command(verify[6:])
        if why:
            print("tasks.py: verify refused for %s: %s" % (tid, why), file=sys.stderr)
            emit({"result": "refused", "why": why, "passed": False})
            return 5
        env = {"HSK_VERIFY_PHASE": phase}
    elif not verify.startswith("cmd:") or verify == "cmd:":
        raise Usage("%s has no verify segment" % tid)
    elif phase != "after":
        raise Usage("%s: --phase before needs a verify check:, not cmd:" % tid)
    else:
        command = verify[4:]
    suffix = "verify" if phase == "after" else "verify-before"
    code, log, timed_out = run_timed(tf, t, command, suffix, timeout, env)
    result = verify_result(code, timed_out)
    outcome = {"result": result, "timed_out": timed_out, "passed": result == "pass", "exit": code, "log": log}
    if card:
        outcome["steps"] = step_lines(log)
        row = {"card": card, "task": tid, "tasks_file": tf.path, "pr": verify_pr(tf, t), "phase": phase,
               "result": result, "exit": code, "date": now_utc().strftime(TIME_FMT)}
        try:
            profiles.append_history(kb, row)
        except profiles.Error as e:
            # The check did run: report its result rather than lose it.
            print("tasks.py: %s" % e, file=sys.stderr)
    if result != "pass":
        if timed_out:
            what = "unknown for %s (timed out after %ds)" % (tid, timeout)
        elif result == "unknown":
            what = "unknown for %s (exit %d: cannot evaluate)" % (tid, code)
        else:
            what = "failed for %s (exit %d)" % (tid, code)
        print("tasks.py: verify %s; log: %s" % (what, log), file=sys.stderr)
        emit(outcome)
        return 5
    if phase != "after":
        emit(outcome)
        return 0
    stamp = now_utc().strftime(TIME_FMT)
    t = tf.update(tid, lambda ln: ln.put("verified", stamp))
    out = tf.obj(t)
    out.update(outcome)
    emit(out)
    return 0


# Dollars per 1M tokens (input, output), the long-prompt rate where there is one, and the cache-read
# multiplier of the input price. Checked against platform.claude.com/docs/en/about-claude/pricing on
# 2026-12-23; matches skills/run/cost-guidance.md. Longest prefix wins. Writes cost 1.25x input (5 min)
# and 2x (1 hour) on every model. Reads cost 0.05x on Opus 5.6, Opus 5.5, Sonnet 5.6 and Sonnet 5.5,
# 0.025x on Fable and Mythos 5.1 and 5.2, and 0.1x on every other model. Haiku 5.5 is dearer for a request whose prompt
# exceeds 100k tokens, reads and writes included.
PRICES_DATE = "2026-12-23"
PRICES = (
    ("claude-haiku-5-5", (0.10, 0.50), (0.50, 2.50), 0.1),
    ("claude-haiku-4-5", (1.0, 5.0), None, 0.1),
    ("claude-sonnet-5-6", (2.0, 10.0), None, 0.05),
    ("claude-sonnet-5-5", (2.0, 10.0), None, 0.05),
    ("claude-sonnet-5", (2.0, 10.0), None, 0.1),
    ("claude-sonnet-4-6", (3.0, 15.0), None, 0.1),
    ("claude-sonnet-4-5", (3.0, 15.0), None, 0.1),
    ("claude-opus-5-6", (4.0, 20.0), None, 0.05),
    ("claude-opus-5-5", (4.0, 20.0), None, 0.05),
    ("claude-opus-5", (5.0, 25.0), None, 0.1),
    ("claude-opus-4-8", (5.0, 25.0), None, 0.1),
    ("claude-opus-4-7", (5.0, 25.0), None, 0.1),
    ("claude-opus-4-6", (5.0, 25.0), None, 0.1),
    ("claude-opus-4-5", (5.0, 25.0), None, 0.1),
    ("claude-fable-5-2", (8.0, 40.0), None, 0.025),
    ("claude-mythos-5-2", (8.0, 40.0), None, 0.025),
    ("claude-fable-5-1", (10.0, 50.0), None, 0.025),
    ("claude-mythos-5-1", (10.0, 50.0), None, 0.025),
    ("claude-fable-5", (10.0, 50.0), None, 0.1),
    ("claude-mythos-5", (10.0, 50.0), None, 0.1),
)
LONG_PROMPT = 100000


def price_of(model, prompt_tokens):
    """(input, output, cache-read multiplier) for a request, or None for an unknown model."""
    best = None
    for row in PRICES:
        if (model or "").startswith(row[0]) and (best is None or len(row[0]) > len(best[0])):
            best = row
    if best is None:
        return None
    _, base, long_rate, read = best
    pin, pout = long_rate if long_rate and prompt_tokens > LONG_PROMPT else base
    return pin, pout, read


def parse_iso(value):
    try:
        d = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=datetime.timezone.utc)


def read_requests(paths, since):
    """One usage dict per unique requestId at or after `since`: the entry with the most output.

    `paths` is the session's transcript and the ones that follow a /clear (probe V3)."""
    best = {}
    for path in paths:
        read_file_requests(path, since, best)
    return list(best.values())


def advisor_calls(usage):
    """Advisor token counts from `usage.iterations` (probe V4): they are not in the top-level usage."""
    out = []
    for it in usage.get("iterations") or []:
        if isinstance(it, dict) and it.get("type") == "advisor_message":
            cc = it.get("cache_creation") or {}
            w5, w1 = cc.get("ephemeral_5m_input_tokens"), cc.get("ephemeral_1h_input_tokens")
            if w5 is None and w1 is None:
                w5, w1 = it.get("cache_creation_input_tokens") or 0, 0
            out.append({"model": it.get("model"), "input": it.get("input_tokens") or 0, "w5": w5 or 0,
                        "w1": w1 or 0, "read": it.get("cache_read_input_tokens") or 0,
                        "output": it.get("output_tokens") or 0})
    return out


def follow_clear(first):
    """The transcripts of a session: `first`, then each file whose `derived-from` record names the
    previous one with `via: clear` (probe V3), in the same project folder."""
    chain, seen = [first], {first}
    folder = os.path.dirname(first)
    candidates = {}
    for path in glob.glob(os.path.join(glob.escape(folder), "*.jsonl")):
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                for _ in range(20):
                    try:
                        e = json.loads(f.readline())
                    except ValueError:
                        continue
                    if isinstance(e, dict) and e.get("type") == "derived-from":
                        for src in e.get("sessions") or []:
                            if isinstance(src, dict) and src.get("via") == "clear":
                                candidates[path] = src.get("id")
                        break
        except OSError:
            pass
    while True:
        cur = os.path.basename(chain[-1])[:-len(".jsonl")]
        nxt = next((p for p, src in sorted(candidates.items()) if src == cur and p not in seen), None)
        if nxt is None:
            return chain
        chain.append(nxt)
        seen.add(nxt)


def subagent_files(path):
    """The transcripts of a session's Claude Code subagents: <project>/<session>/subagents/*.jsonl."""
    folder = os.path.join(path[:-len(".jsonl")], "subagents")
    return sorted(glob.glob(os.path.join(glob.escape(folder), "**", "*.jsonl"), recursive=True))


def transcript_files(first):
    """Every transcript of a session: the /clear chain, each with its subagents' files."""
    out = []
    for path in follow_clear(first):
        out.append(path)
        out.extend(subagent_files(path))
    return out


def find_transcript(session):
    """The first transcript file of a session id, or None."""
    if not session:
        return None
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    found = glob.glob(os.path.join(glob.escape(config), "projects", "*", glob.escape(session) + ".jsonl"))
    return found[0] if found else None


SYNTHETIC_MODEL = "<synthetic>"


def read_file_requests(path, since, best):
    with open(path, encoding="utf-8", errors="replace") as f:
        for raw in f:
            try:
                e = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(e, dict) or e.get("type") != "assistant":
                continue
            rid = e.get("requestId")
            msg = e.get("message")
            usage = msg.get("usage") if isinstance(msg, dict) else None
            if not rid or not isinstance(usage, dict):
                continue
            if msg.get("model") == SYNTHETIC_MODEL:
                # A tool call made from Code Mode's code: written as an assistant entry with zero usage,
                # sometimes with a requestId of its own. Not a request.
                continue
            ts = parse_iso(e.get("timestamp"))
            if since is not None and (ts is None or ts < since):
                continue
            cc = usage.get("cache_creation") or {}
            w5 = cc.get("ephemeral_5m_input_tokens")
            w1 = cc.get("ephemeral_1h_input_tokens")
            total_w = usage.get("cache_creation_input_tokens") or 0
            if w5 is None and w1 is None:
                w5, w1 = total_w, 0
            rec = {"model": msg.get("model"), "input": usage.get("input_tokens") or 0,
                   "w5": w5 or 0, "w1": w1 or 0, "read": usage.get("cache_read_input_tokens") or 0,
                   "output": usage.get("output_tokens") or 0, "advisor": advisor_calls(usage)}
            if rid not in best or rec["output"] >= best[rid]["output"]:
                best[rid] = rec


def call_dollars(r):
    rate = price_of(r["model"], r["input"] + r["read"] + r["w5"] + r["w1"])
    if rate is None:
        return None
    pin, pout, read = rate
    return (r["input"] * pin + r["w5"] * pin * 1.25 + r["w1"] * pin * 2 + r["read"] * pin * read
            + r["output"] * pout) / 1e6


def request_dollars(r):
    """The request plus its advisor calls, or None if any model has no price."""
    parts = [call_dollars(c) for c in [r] + r.get("advisor", [])]
    return None if any(x is None for x in parts) else sum(parts)


def spec_info(tf):
    """(spec name without -spec, tags) from the tasks file's `spec:` wikilink."""
    name = tf.prefix
    for l in tf.raw[:20]:
        m = re.match(r'^spec:\s*"?\[\[(.+?)\]\]"?\s*$', l.rstrip("\r"))
        if m:
            name = m.group(1)
            break
    tags = []
    path = os.path.join(tf.spec_dir, "specs", name + ".md")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().split("\n")
    except OSError:
        lines = []
    if lines and lines[0].strip() == "---":
        end = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"), len(lines))
        fm = lines[1:end]
        for i, l in enumerate(fm):
            m = re.match(r"^tags:\s*(.*)$", l)
            if not m:
                continue
            rest = m.group(1).strip()
            if rest.startswith("["):
                tags = [x.strip().strip("'\"") for x in rest.strip("[]").split(",") if x.strip()]
            elif rest:
                tags = [rest.strip("'\"")]
            else:
                for l2 in fm[i + 1:]:
                    m2 = re.match(r"^\s*-\s+(.*)$", l2)
                    if not m2:
                        break
                    tags.append(m2.group(1).strip().strip("'\""))
            break
    return (name[:-5] if name.endswith("-spec") else name), tags


def ledger_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "herdr-spec-kit", "ledger.jsonl")


def inbox_path(prefix):
    """The run's inbox: the one stop that needs the person, written by hsk tick, cleared by their answer."""
    return os.path.join(os.path.dirname(ledger_path()), "runs", prefix, "inbox.json")


def read_inbox(tf):
    """{event, task, kind, say, time}, or None."""
    d = read_json(inbox_path(tf.prefix))
    return d if isinstance(d, dict) and d else None


def cmd_cost(tf, tid, result):
    if tf.errors:
        return fail_grammar(tf)
    t = tf.task(tid)
    spec, tags = spec_info(tf)
    attempts = t.get("attempts")
    tokens = attempts.split(">") if attempts else []
    tier, _, effort = (tokens[-1] if tokens else "").partition(":")
    started = parse_time(t.get("started"))
    session = t.get("session")
    found = find_transcript(session)
    entry = {"spec": spec, "tags": tags, "role": "worker", "run": tf.prefix, "session": session or None,
             "billing": billing(), "task": t.id, "kind": t.get("kind") or None, "repo": t.get("repo"),
             "attempt": len(tokens), "tier": tier or None, "effort": effort or None,
             "advisor": attempt_advisor(t), "requests": None, "input": None, "cache_write_5m": None,
             "cache_write_1h": None, "cache_read": None, "output": None, "dollars": None,
             "minutes": round((now_utc() - started).total_seconds() / 60, 1) if started else None,
             "result": result, "triage": t.get("triage") or None}
    if not found:
        entry["note"] = "no transcript"
    else:
        reqs = read_requests(transcript_files(found), started)
        entry.update(requests=len(reqs), input=sum(r["input"] for r in reqs),
                     cache_write_5m=sum(r["w5"] for r in reqs), cache_write_1h=sum(r["w1"] for r in reqs),
                     cache_read=sum(r["read"] for r in reqs), output=sum(r["output"] for r in reqs))
        costs = [request_dollars(r) for r in reqs]
        if any(c is None for c in costs):
            unknown = sorted({c["model"] or "?" for r, x in zip(reqs, costs) if x is None
                              for c in [r] + r["advisor"] if call_dollars(c) is None})
            entry["note"] = "unknown model: " + ", ".join(unknown)
        else:
            entry["dollars"] = round(sum(costs), 6)
    path = ledger_path()
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    # The ledger has the whole entry; the caller needs only this.
    emit({k: entry.get(k) for k in ("task", "attempt", "result", "requests", "dollars")
          if entry.get(k) is not None or k == "dollars"} | ({"note": entry["note"]} if "note" in entry else {}))
    return 0


def billing():
    """`[ledger] billing` from the config: subscription, api or cursor; None if unreadable."""
    try:
        import kitconfig
        return kitconfig.Config().billing()
    except Exception:
        return None


def attempt_advisor(t):
    """The advisor of the task's latest attempt: its own `advisor` segment, else Opus when the ladder
    moved it from haiku to sonnet (step 4c adds an Opus advisor), else None."""
    if t.get("advisor"):
        return t.get("advisor")
    tiers = [a.split(":")[0] for a in (t.get("attempts") or "").split(">") if a]
    if len(tiers) >= 2 and tiers[-1] == "sonnet" and "haiku" in tiers[:-1]:
        return "opus"
    return None


def session_chain(session):
    """The session id and the ids of sessions that followed it through `/clear` (probe V3)."""
    found = find_transcript(session)
    if not found:
        return [session]
    return [os.path.basename(p)[:-len(".jsonl")] for p in follow_clear(found)]


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def ledger_dollars(tf):
    """({task: ledger dollars}, tasks with a ledger line) for this tasks file's spec."""
    spec = spec_info(tf)[0]
    dollars, seen = {}, set()
    try:
        with open(ledger_path(), encoding="utf-8") as f:
            for raw in f:
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(e, dict) and e.get("spec") == spec and e.get("task") \
                        and e.get("role") in (None, "worker"):
                    seen.add(e["task"])
                    d = e.get("dollars")
                    dollars[e["task"]] = dollars.get(e["task"], 0) + (d if isinstance(d, (int, float)) else 0)
    except OSError:
        pass
    return dollars, seen


def live_cost(tf, t, dollars, seen):
    """(dollars, context percent) of a task: its ledger dollars, plus for a running task its status-line
    session cost (following /clear) beyond what the ledger already holds. A waiting task (its PR's checks
    still running) has no ledger line until they settle, so its session cost shows meanwhile."""
    cost = dollars.get(t.id) if t.id in seen else None
    pct = None
    live = t.get("status") == "running" or (t.get("status") == "waiting" and t.id not in seen)
    if live and t.get("session"):
        state = os.path.dirname(ledger_path())
        recs = [read_json(os.path.join(state, "sessions", s + ".json")) for s in session_chain(t.get("session"))]
        recs = [r for r in recs if r]
        costs = [r["cost"] for r in recs if isinstance(r.get("cost"), (int, float))]
        if costs:
            ledger = dollars.get(t.id, 0)
            cost = ledger + max(0, sum(costs) - ledger)
        p = recs[-1].get("context_pct") if recs else None
        pct = p if isinstance(p, (int, float)) else None
    return cost, pct


def merge_wait_pr(tf, nid, kind):
    """The PR a `@merged` or `@verified` edge is still waiting on, else None."""
    if kind == "pr-ready" or edge_met(tf, nid, kind):
        return None
    pred = tf.by_id[nid]
    return pred.get("pr") if kind == "merged" else verify_pr(tf, pred)


def waits(tf):
    """{task id: what it waits on}, as the board shows it."""
    tasks = tf.tasks()
    status = {t.id: t.get("status") for t in tasks}
    res = {}
    for t in tasks:
        if status[t.id] == "pending":
            unmet = [i for i, k in t.needs() if status.get(i) not in PASSED]
            if unmet:
                res[t.id] = ", ".join(unmet)
            else:
                prs = [merge_wait_pr(tf, i, k) for i, k in t.needs()]
                prs = [pr for pr in prs if pr]
                if prs:
                    res[t.id] = "PR " + prs[0]
        elif status[t.id] in PASSED and t.get("verify") and not t.get("verified"):
            res[t.id] = "PR " + (verify_pr(tf, t) or "-")
        elif status[t.id] == "blocked":
            res[t.id] = "person"
        elif status[t.id] == "waiting":
            w = read_json(os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.watch.json" % t.id)) or {}
            if isinstance(w.get("summary"), str) and w["summary"].strip():
                res[t.id] = w["summary"].strip()
            elif t.get("pr"):
                res[t.id] = "PR " + t.get("pr")
    return res


def board_lines(tf):
    dollars, seen = ledger_dollars(tf)
    tasks = tf.tasks()
    status = {t.id: t.get("status") for t in tasks}
    notes = waits(tf)
    out = [run_header(tf)]
    inbox = read_inbox(tf)
    if inbox and inbox.get("say"):
        out[0] += "  inbox: %s" % inbox["say"]
    for t in tasks:
        cost, pct = live_cost(tf, t, dollars, seen)
        ctx = "-" if pct is None else "%d" % round(pct)
        tier = t.get("tier") or "?"
        if t.get("effort"):
            tier += ":" + t.get("effort")
        note = notes.get(t.id, "")
        out.append("%s  %s  %s  %s  ctx %s%%  %s" % (
            t.id, status[t.id] or "pending", tier, "$-" if cost is None else "$%.2f" % cost, ctx, note))
    return [l.rstrip() for l in out]


def run_header(tf):
    """The run's total from the session registry (hsk cost), every role included."""
    try:
        import ledger
        import kitconfig
        try:
            billing = kitconfig.Config().billing()
        except Exception:
            billing = None
        res, _ = ledger.run_cost(tf.prefix, billing)
    except Exception:
        return "%s  run total $-" % tf.prefix
    roles = len(res["roles"])
    if not roles:
        return "%s  run total $-" % tf.prefix
    more = "  + %d unpriced" % len(res["unpriced"]) if res["unpriced"] else ""
    return "%s  run total $%.2f  %d roles%s" % (tf.prefix, res["dollars"], roles, more)


def cmd_board(tf, watch, interval):
    if tf.errors:
        return fail_grammar(tf)
    if not watch:
        print("\n".join(board_lines(tf)))
        return 0
    try:
        while True:
            print("\033[2J\033[H" + "\n".join(board_lines(TasksFile(tf.path))), flush=True)
            time.sleep(interval)
    except KeyboardInterrupt:
        return 0


def cmd_stats(kind, role=None):
    """Print one text line per (kind, tier:effort) group of the ledger's worker lines, largest first, at
    most 30. With a role: that role's lines (from the phase-end freezes), per model:effort."""
    path = ledger_path()
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read().splitlines()
    except OSError:
        print("no ledger")
        return 0
    groups = {}
    for ln in raw:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if not isinstance(e, dict):
            continue
        r = e.get("role") or "worker"
        if r != (role or "worker"):
            continue
        k = (e.get("kind") or "none") if r == "worker" else r
        if kind is not None and k != kind:
            continue
        tier = e.get("tier") if r == "worker" else e.get("model")
        te = "%s:%s" % (tier, e["effort"]) if e.get("effort") else str(tier)
        groups.setdefault((k, te), []).append(e)

    def nums(rows, key):
        return [r[key] for r in rows if isinstance(r.get(key), (int, float)) and not isinstance(r.get(key), bool)]

    out = []
    for (k, te), rows in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))[:30]:
        first = [r for r in rows if r.get("attempt") == 1]
        passed = ("%d%%" % round(100.0 * sum(r.get("result") == "pass" for r in first) / len(first))) if first else "-"
        dollars = nums(rows, "dollars")
        reqs = sorted(nums(rows, "requests"))
        p75 = str(reqs[max(0, math.ceil(0.75 * len(reqs)) - 1)]) if reqs else "-"
        out.append("%s  %s  n=%d  first-try pass=%s  median $%s  p75 requests=%s" % (
            k, te, len(rows), passed,
            "%.4f" % statistics.median(dollars) if dollars else "-", p75))
    if out:
        print("\n".join(out))
    return 0


def cmd_repos(tf):
    if tf.errors:
        return fail_grammar(tf)
    trusted = claude_trusted()
    repos = []
    for t in tf.tasks():
        path = tf.repo_abs(t.get("repo"))
        if path is None:
            continue
        entry = next((r for r in repos if r["repo_abs"] == path), None)
        if entry is None:
            entry = {"repo_abs": path, "tasks": [], "trusted": path in trusted,
                     "ask_rules": ask_rules(path)}
            repos.append(entry)
        entry["tasks"].append(t.id)
    emit({"repos": repos})
    return 0


def main(argv=None):
    p = Parser(prog="tasks.py", description="Read and update a herdr-spec-kit tasks file.")
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("next", help="the next thing to do")
    s.add_argument("file")
    s.add_argument("--merged", default="", help="comma-separated IDs whose PRs are merged")
    s = sub.add_parser("get", help="one task as JSON")
    s.add_argument("file")
    s.add_argument("id")
    s = sub.add_parser("set", help="change runner-owned segments of one task")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("pairs", nargs="+", metavar="key=value")
    s = sub.add_parser("add", help="add a task line and its brief, lint (--plan), refuse on errors")
    s.add_argument("file")
    s.add_argument("--after", default=None, help="insert after this task ID (default: after the last task)")
    s.add_argument("--id", default=None, help="explicit task ID T<n> (default: next unused number)")
    s.add_argument("--line", required=True, help="task segments separated by ' · '")
    s.add_argument("--brief", required=True, help="path to the brief markdown file (or '-' for stdin)")
    s = sub.add_parser("amend", help="amend plan-owned segments or brief scope of a task, lint (--plan), refuse on errors")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("rest", nargs=argparse.REMAINDER, metavar="[--brief <path>] [key=value...]")
    s = sub.add_parser("reorder", help="move a task that has not started and/or replace its needs, lint (--plan), "
                                       "refuse on errors")
    s.add_argument("file")
    s.add_argument("id")
    g = s.add_mutually_exclusive_group()
    g.add_argument("--before", default=None, help="run it right before this task ID")
    g.add_argument("--after", default=None, help="run it right after this task ID")
    s.add_argument("--needs", default=None, help="the whole new list, such as \"T1, T3@merged\", or none")
    s.add_argument("--yes", action="store_true", help="the person said yes (required once the file is approved)")
    s.add_argument("--request", default=None, help="the person's words asking for the change, unedited; logged")
    s = sub.add_parser("lint", help="check the file and its briefs")
    s.add_argument("file")
    s.add_argument("--plan", action="store_true", help="also the mechanical plan checks (Coverage, branches, needs order, gate programs)")
    s = sub.add_parser("table", help="the plan's Tasks table, from the tasks file and the briefs")
    s.add_argument("file")
    s = sub.add_parser("approval", help="each task's effective merge policy and projected spend, for the plan's approval")
    s.add_argument("file")
    s = sub.add_parser("repos", help="each repo: tasks, Claude Code trust and ask rules")
    s.add_argument("file")
    s = sub.add_parser("branch", help="create or reuse a Herdr git worktree on the task's branch")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--base", default="")
    s = sub.add_parser("restore", help="remove the task's git worktree (or restore a legacy branch)")
    s.add_argument("file")
    s.add_argument("id")
    s = sub.add_parser("reset", help="undo a killed attempt, keeping it on a backup branch")
    s.add_argument("file")
    s.add_argument("id")
    s = sub.add_parser("gate", help="run a cmd gate, logging its output")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--timeout", type=int, default=1800)
    s = sub.add_parser("gate-rule", help="which pr gate rule file applies: session, folder, machine or none")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--gate-file", default=None, help="session override for this run; wins over gate_override")
    s.add_argument("--toml", action="store_true", help="the pr.toml PR policy file instead of the pr.md rule")
    s = sub.add_parser("verify", help="run a task's post-merge verify command, logging its output")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--timeout", type=int, default=1800)
    s.add_argument("--phase", choices=("before", "after"), default="after",
                   help="before: the pre-merge trial of a check card; changes no task")
    s = sub.add_parser("cost", help="append one attempt's token and dollar cost to the ledger")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--result", required=True, choices=("pass", "fail", "timeout", "exit"))
    s = sub.add_parser("board", help="one line per task: status, tier, cost, context, what it waits on")
    s.add_argument("file")
    s.add_argument("--watch", action="store_true")
    s.add_argument("--interval", type=float, default=2.0)
    s = sub.add_parser("stats", help="summarise the cost ledger per kind and tier:effort")
    s.add_argument("--kind", default=None)
    s.add_argument("--role", default=None, help="a role's lines (spec, planner, coordinator...) per model:effort")
    try:
        a = p.parse_args(argv)
        if not a.cmd:
            raise Usage("a command is required: next, get, set, add, amend, reorder, lint, table, approval, repos, branch, restore, reset, gate, gate-rule, verify, cost, board or stats")
        if a.cmd == "stats":
            return cmd_stats(a.kind, a.role)
        tf = TasksFile(a.file)
        if a.cmd == "next":
            merged = {m.strip() for m in a.merged.split(",") if m.strip()}
            return cmd_next(tf, merged)
        if a.cmd == "get":
            return cmd_get(tf, a.id)
        if a.cmd == "set":
            return cmd_set(tf, a.id, a.pairs)
        if a.cmd == "add":
            return cmd_add(tf, a.line, a.brief, a.after, a.id)
        if a.cmd == "amend":
            brief, pairs, i = None, [], 0
            while i < len(a.rest):
                tok = a.rest[i]
                if tok == "--brief":
                    if i + 1 >= len(a.rest):
                        raise Usage("--brief requires a path")
                    brief = a.rest[i + 1]
                    i += 2
                elif tok.startswith("--brief="):
                    brief = tok[len("--brief="):]
                    i += 1
                elif tok in ("-h", "--help"):
                    sub.choices["amend"].print_help()
                    return 0
                elif tok.startswith("-"):
                    raise Usage("unrecognized argument %r" % tok)
                else:
                    pairs.append(tok)
                    i += 1
            return cmd_amend(tf, a.id, pairs, brief)
        if a.cmd == "reorder":
            return cmd_reorder(tf, a.id, a.before, a.after, a.needs, a.yes, a.request)
        if a.cmd == "repos":
            return cmd_repos(tf)
        if a.cmd == "branch":
            return cmd_branch(tf, a.id, a.base)
        if a.cmd == "restore":
            return cmd_restore(tf, a.id)
        if a.cmd == "gate":
            return cmd_gate(tf, a.id, a.timeout)
        if a.cmd == "gate-rule":
            return cmd_gate_rule(tf, a.id, a.gate_file, a.toml)
        if a.cmd == "verify":
            return cmd_verify(tf, a.id, a.timeout, a.phase)
        if a.cmd == "reset":
            return cmd_reset(tf, a.id)
        if a.cmd == "cost":
            return cmd_cost(tf, a.id, a.result)
        if a.cmd == "board":
            return cmd_board(tf, a.watch, a.interval)
        if a.cmd == "table":
            return cmd_table(tf)
        if a.cmd == "approval":
            return cmd_approval(tf)
        return lint(tf, a.plan)
    except Usage as e:
        print("tasks.py: %s" % e, file=sys.stderr)
        return 1
    except Refused as e:
        print("tasks.py: %s" % e, file=sys.stderr)
        return 4


if __name__ == "__main__":
    sys.exit(main())
