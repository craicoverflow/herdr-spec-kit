#!/usr/bin/env python3
"""Read and update a herdr-spec-kit tasks file (plans/<prefix>-tasks.md).

A task line may carry an optional `effort <level>` segment (planner-written). `attempts` records
each attempt as `<tier>` or `<tier>:<effort>`, so cost can be reviewed afterwards.

The only code that parses or writes task lines. Standard library only, Python 3.9+.

    tasks.py next <tasks-file> [--merged T4,T7]
    tasks.py get  <tasks-file> T<n>
    tasks.py set  <tasks-file> T<n> <key>=<value>...
    tasks.py lint <tasks-file>
    tasks.py repos <tasks-file>

JSON goes to stdout, errors to stderr. Exit codes: 0 ok, 1 usage error or unknown task,
2 grammar or lint errors, 3 tasks file not approved (next only).
"""

import argparse
import datetime
import json
import os
import re
import shutil
import sys
import tempfile

SEP = " · "
# tab: written by runs before 0.4.0 (sub-agents have no tab); kept so those files still parse.
KEYWORDS = ("needs", "repo", "tier", "effort", "gate", "status", "attempts", "owner", "pr", "tab", "term", "started")
RUNNER_KEYS = ("status", "attempts", "owner", "pr", "tab", "term", "started")
STATUSES = ("pending", "running", "waiting", "done", "blocked")
TIERS = ("haiku", "sonnet", "opus")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
TIME_FMT = "%Y-%m-%dT%H:%M:%SZ"

CHECKBOX_RE = re.compile(r"^- \[( |x)\] ")
ID_RE = re.compile(r"^T(\d+)$")
NEED_RE = re.compile(r"^T(\d+)(?:@(pr-ready|merged))?$")
LINK_RES = (re.compile(r"^\[\[.+-briefs/T(\d+)\]\]$"), re.compile(r"^\[\[.+-plan#Task (\d+)\]\]$"))
HANDOFF_RE = re.compile(r"^## Handoff\s*$", re.M)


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


class TasksFile:
    def __init__(self, path):
        self.path = os.path.abspath(path)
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
        if not self.raw or self.raw[0].rstrip("\r") != "---":
            return None
        for l in self.raw[1:]:
            l = l.rstrip("\r")
            if l == "---":
                return None
            if l.startswith("status:"):
                return l[len("status:"):].strip().strip("\"'")
        return None

    def tasks(self):
        return sorted(self.by_id.values(), key=lambda t: t.n)

    def task(self, tid):
        if tid not in self.by_id:
            raise Usage("unknown task %s" % tid)
        return self.by_id[tid]

    def brief_path(self, t):
        return os.path.join(self.dir, "%s-briefs" % self.prefix, "%s.md" % t.id)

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
        return {
            "id": t.id,
            "n": t.n,
            "checked": t.checked,
            "link": t.link(),
            "needs": needs,
            "repo": t.get("repo"),
            "repo_abs": self.repo_abs(t.get("repo")),
            "tier": t.get("tier"),
            "effort": t.get("effort"),
            "gate": gate_obj,
            "status": t.get("status"),
            "attempts": attempts.split(">") if attempts else [],
            "pr": t.get("pr") or None,
            "owner": t.get("owner") or None,
            "tab": t.get("tab") or None,
            "term": t.get("term") or None,
            "started": started or None,
            "elapsed_seconds": int((now_utc() - st).total_seconds()) if st else None,
            "spec": self.doc_path("specs", "-spec.md"),
            "plan": self.doc_path("plans", "-plan.md"),
            "tasks": self.path,
            "brief": self.brief_path(t),
            "handoff": handoff,
            "handoff_exists": os.path.isfile(handoff),
        }

    def write_line(self, t):
        self.raw[t.index] = t.render()
        fd, tmp = tempfile.mkstemp(dir=self.dir, prefix=".tasks-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write("\n".join(self.raw))
            shutil.copymode(self.path, tmp)
            os.replace(tmp, self.path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise


def emit(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=False))


def fail_grammar(tf):
    for e in tf.errors:
        print(e, file=sys.stderr)
    return 2


def cmd_next(tf, merged):
    if tf.status != "approved":
        print("%s is not approved (status: %s); run plan first" % (tf.path, tf.status),
              file=sys.stderr)
        return 3
    if tf.errors:
        return fail_grammar(tf)
    tasks = tf.tasks()
    status = {t.id: t.get("status") for t in tasks}

    def ids(s):
        return [t.id for t in tasks if status[t.id] == s]

    def met(nid, kind):
        return nid in merged if kind == "merged" else status[nid] == "done"

    pending = [t for t in tasks if status[t.id] == "pending"]
    merge_pending = []
    ready = None
    for t in pending:
        unmet = [(i, k) for i, k in t.needs() if not met(i, k)]
        if not unmet and ready is None:
            ready = t
        elif unmet and all(k == "merged" and status[i] == "done" for i, k in unmet):
            for i, _ in unmet:
                merge_pending.append({"id": t.id, "needs": i, "pr": tf.by_id[i].get("pr") or None})

    running, blocked, waiting = ids("running"), ids("blocked"), ids("waiting")
    task = None
    if running:
        state, task = "running", tf.by_id[running[0]]
    elif blocked:
        state = "blocked"
    elif ready is not None:
        state, task = "ready", ready
    elif pending or waiting:
        state = "wait"
    else:
        state = "complete"
    emit({
        "state": state,
        "task": tf.obj(task) if task else None,
        "running": running,
        "blocked": blocked,
        "waiting": waiting,
        "merge_pending": merge_pending,
        "pending": len(pending),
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
        elif key == "started" and value:
            if value == "now":
                value = now_utc().strftime(TIME_FMT)
            elif parse_time(value) is None:
                raise Usage("started must be now or YYYY-MM-DDTHH:MM:SSZ")
        changes.append((key, value))

    given = {k for k, _ in changes}
    if ("status", "pending") in changes:
        # A pending task has no live attempt: drop the last one's owner, tab, term and start time.
        changes += [(k, "") for k in ("owner", "tab", "term", "started") if k not in given]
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
    t.checked = t.get("status") == "done"
    if t.get("status") == "running":
        os.makedirs(os.path.dirname(tf.handoff_path(t)), exist_ok=True)
    tf.write_line(t)
    emit(tf.obj(t))
    return 0


def lint(tf):
    errors = list(tf.errors)
    warnings = []
    for t in tf.lines:
        if t.id is None:
            continue
        name = t.id

        def err(msg):
            errors.append("%s: %s" % (name, msg))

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
            elif tier == "haiku":
                err("haiku has no effort setting")
        elif tier in TIERS and tier != "haiku":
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
        if t.checked != (status == "done"):
            err("box is %s but status is %s; tick the box if and only if status done"
                % ("ticked" if t.checked else "unticked", status))
        brief = tf.brief_path(t)
        try:
            with open(brief, encoding="utf-8") as f:
                text = f.read()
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

    emit({"ok": not errors, "errors": errors, "warnings": warnings})
    return 2 if errors else 0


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
            entry = {"repo_abs": path, "tasks": [], "trusted": path in trusted}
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
    s = sub.add_parser("lint", help="check the file and its briefs")
    s.add_argument("file")
    s = sub.add_parser("repos", help="each repo, its tasks, and whether Claude Code trusts it")
    s.add_argument("file")
    try:
        a = p.parse_args(argv)
        if not a.cmd:
            raise Usage("a command is required: next, get, set, lint or repos")
        tf = TasksFile(a.file)
        if a.cmd == "next":
            merged = {m.strip() for m in a.merged.split(",") if m.strip()}
            return cmd_next(tf, merged)
        if a.cmd == "get":
            return cmd_get(tf, a.id)
        if a.cmd == "set":
            return cmd_set(tf, a.id, a.pairs)
        if a.cmd == "repos":
            return cmd_repos(tf)
        return lint(tf)
    except Usage as e:
        print("tasks.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
