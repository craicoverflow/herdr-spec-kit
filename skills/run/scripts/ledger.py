"""The whole-session ledger: which sessions belong to a run, and what they cost.

Registry: $XDG_STATE_HOME/herdr-spec-kit/runs/<key>/sessions.jsonl, one JSON line per event, written
only by scripts. <key> is the spec prefix, or the draft's short name before the spec is named
(`link` ties the short name to the prefix). Lines:

  launched agent  {run, role, session, coordinator_session, term, program, model, effort, task, round,
                   label, since}; a later line with the same session adds fields (e.g. term).
  coordinator     {run, role: coordinator, session, program, since, until: null, term}: a window opened by
                   a state-changing command (term: its Herdr terminal, when it has one);
                   {run, role: coordinator, session, until, close: true} ends it.

runs/<key>/run.json names the run's tasks file, spec and repos (`record_run`); env.json beside it holds the
coordinator's PATH and folders, for commands that run outside Herdr (`restore_env`).

Cost is computed from the Claude Code transcripts ($CLAUDE_CONFIG_DIR/projects/*/<session>.jsonl), never
written by a model: each launched session with its /clear chain and subagents, each coordinator window
with its session's subagents, de-duplicated by requestId. Agents on other CLIs are listed unpriced.
`freeze` writes runs/<key>/cost.json and adds one ledger line per role session, because transcripts are
deleted after 30 days. Standard library only, Python 3.9+.
"""

import datetime
import glob
import json
import os
import re
import time

import tasks

KEY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,120}$")
ROLE_ORDER = ("coordinator", "spec", "idea", "spec-review", "planner", "plan-review", "worker",
              "code-review", "triage", "worker-agent")
BILLED_BY = {"agent": "Cursor", "cursor-agent": "Cursor", "codex": "OpenAI", "agy": "Google"}


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def stamp(t=None):
    return (t or now()).strftime(tasks.TIME_FMT)


def state_dir():
    return os.path.dirname(tasks.ledger_path())


def check_key(key):
    if not key or not KEY_RE.match(key):
        raise ValueError("bad run key %r: a spec prefix or short name" % key)
    return key


def run_dir(key):
    return os.path.join(state_dir(), "runs", check_key(key))


def drive_path(key):
    """runs/<key>/drive.json: last_change_ts, fingerprint, idle."""
    return os.path.join(run_dir(key), "drive.json")


def read_drive(key):
    d = tasks.read_json(drive_path(key))
    return d if isinstance(d, dict) else {}


def write_drive(key, **kv):
    """Merge kv into drive.json (a value of None removes the key); returns the new dict."""
    d = read_drive(key)
    for k, v in kv.items():
        if v is None:
            d.pop(k, None)
        else:
            d[k] = v
    os.makedirs(run_dir(key), exist_ok=True)
    tmp = drive_path(key) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f)
    os.replace(tmp, drive_path(key))
    return d


def note_change(key):
    """Something in the run changed: restart the idle clock."""
    return write_drive(key, last_change_ts=time.time(), idle=None)


def run_meta_path(key):
    """runs/<key>/run.json: tasks_file, spec, repos."""
    return os.path.join(run_dir(key), "run.json")


def read_run_meta(key):
    return tasks.read_json(run_meta_path(key))


def record_run(tf):
    """Write run.json when it is missing or differs, and env.json. Runs no subprocess; a failed write is ignored."""
    record_env(tf.prefix)
    try:
        repos = {tf.repo_abs(t.get("repo")) for t in tf.tasks()}
        meta = {"tasks_file": tf.path, "spec": tf.doc_path("specs", "-spec.md"),
                "repos": sorted(repos - {None})}
        if read_run_meta(tf.prefix) == meta:
            return
        path = run_meta_path(tf.prefix)
        os.makedirs(run_dir(tf.prefix), exist_ok=True)
        with open(path + ".tmp", "w", encoding="utf-8") as f:
            json.dump(meta, f)
        os.replace(path + ".tmp", path)
    except OSError:
        pass


# What a command outside Herdr (a timer, cron, the Herdr app) may lack, taken from the last one run inside it.
RUN_ENV = ("PATH", "CLAUDE_CONFIG_DIR", "HSK_CONFIG", "XDG_CONFIG_HOME", "HSK_WORKTREES")


def env_path(key):
    """runs/<key>/env.json: RUN_ENV as the run's coordinator had it."""
    return os.path.join(run_dir(key), "env.json")


def record_env(key, env=None):
    """Inside Herdr, keep RUN_ENV for later commands outside it. An agent's own hsk calls are skipped."""
    env = os.environ if env is None else env
    if not env.get("HC_TERMINAL_ID") or env.get("HSK_ROLE"):
        return
    kept = {k: env[k] for k in RUN_ENV if env.get(k)}
    if tasks.read_json(env_path(key)) == kept:
        return
    try:
        os.makedirs(run_dir(key), exist_ok=True)
        tmp = "%s.%d.tmp" % (env_path(key), os.getpid())
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(kept, f)
        os.replace(tmp, env_path(key))
    except OSError:
        pass


def restore_env(key, env=None):
    """Outside Herdr, take what is missing from env.json: unset variables, and PATH's folders after the ones
    already there. systemd and cron start with a PATH that has neither hc nor claude. hc finds its server
    without any HC_ variable (checked on 0.1.23)."""
    env = os.environ if env is None else env
    if env.get("HC_TERMINAL_ID"):
        return
    kept = tasks.read_json(env_path(key))
    for k in RUN_ENV if isinstance(kept, dict) else ():
        v = kept.get(k)
        if not isinstance(v, str) or not v:
            continue
        if k == "PATH":
            have = [p for p in (env.get("PATH") or "").split(os.pathsep) if p]
            env["PATH"] = os.pathsep.join(have + [p for p in v.split(os.pathsep) if p and p not in have])
        else:
            env.setdefault(k, v)


def append(key, record):
    folder = run_dir(key)
    os.makedirs(folder, exist_ok=True)
    # seq: when it was written, in nanoseconds. Stamps are whole seconds; seq orders records that
    # share one (an open and a close written in the same second by `hsk approve`).
    record = dict(record, run=key, seq=time.time_ns())
    with open(os.path.join(folder, "sessions.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n")
    return record


def read_lines(path):
    try:
        with open(path, encoding="utf-8") as f:
            raw = f.read().splitlines()
    except OSError:
        return []
    out = []
    for ln in raw:
        try:
            e = json.loads(ln)
        except ValueError:
            continue
        if isinstance(e, dict):
            out.append(e)
    return out


def linked_keys(key):
    """The key and every short name linked to it."""
    keys = [key]
    for path in sorted(glob.glob(os.path.join(glob.escape(state_dir()), "runs", "*", "link"))):
        try:
            with open(path, encoding="utf-8") as f:
                target = f.read().strip()
        except OSError:
            continue
        name = os.path.basename(os.path.dirname(path))
        if target == key and name not in keys:
            keys.append(name)
    return keys


def link(short, prefix):
    """Tie a draft's short name to the spec prefix it became."""
    if short == prefix:
        return
    folder = run_dir(short)
    os.makedirs(folder, exist_ok=True)
    with open(os.path.join(folder, "link"), "w", encoding="utf-8") as f:
        f.write(check_key(prefix) + "\n")


def records(key):
    out = []
    for k in linked_keys(key):
        out.extend(read_lines(os.path.join(run_dir(k), "sessions.jsonl")))
    return out


def register(key, role, session, program="claude", **fields):
    """Register a launched agent. The caller is the coordinator, or an agent the kit started."""
    rec = {"role": role, "session": session, "coordinator_session": coordinator_session(),
           "program": program, "since": stamp()}
    rec.update({k: v for k, v in fields.items() if v is not None})
    return append(key, rec)


def update(key, session, **fields):
    """Add fields (term, label...) to a registered session."""
    return append(key, dict({"session": session, "update": True, "time": stamp()},
                            **{k: v for k, v in fields.items() if v is not None}))


def coordinator_session():
    """The coordinator's Claude Code session id, as seen from here: an agent the kit started carries it
    in HSK_COORDINATOR_SESSION; the coordinator itself has CLAUDE_CODE_SESSION_ID."""
    if os.environ.get("HSK_ROLE"):
        return os.environ.get("HSK_COORDINATOR_SESSION") or None
    return os.environ.get("CLAUDE_CODE_SESSION_ID") or None


def open_window(key):
    """Called by state-changing commands only. Opens a window for the calling coordinator session on
    this run, closing its window on any other run first. Agents the kit started (HSK_ROLE set) are
    not coordinators and open nothing. A coordinator with no session id (not Claude Code) is
    registered once as program unknown. The record carries its Herdr terminal (HC_TERMINAL_ID)."""
    if os.environ.get("HSK_ROLE"):
        return None
    sid = os.environ.get("CLAUDE_CODE_SESSION_ID")
    term = os.environ.get("HC_TERMINAL_ID")
    where = {"term": term} if term else {}
    if not sid:
        if not any(r.get("role") == "coordinator" and r.get("program") == "unknown" for r in records(key)):
            return append(key, dict({"role": "coordinator", "session": None, "program": "unknown", "since": stamp(),
                                     "until": None}, **where))
        return None
    index = os.path.join(state_dir(), "coordinators", sid + ".json")
    current = tasks.read_json(index)
    if current and current.get("run") == key:
        return None
    t = stamp()
    if current and current.get("run"):
        try:
            append(current["run"], {"role": "coordinator", "session": sid, "until": t, "close": True})
        except ValueError:
            pass
    os.makedirs(os.path.dirname(index), exist_ok=True)
    with open(index, "w", encoding="utf-8") as f:
        json.dump({"run": key, "since": t}, f)
    return append(key, dict({"role": "coordinator", "session": sid, "program": "claude", "since": t,
                             "until": None}, **where))


def close_windows(key):
    """Close every coordinator window open on this run (at the phase-end freeze)."""
    t = stamp()
    keys = linked_keys(key)
    for path in glob.glob(os.path.join(glob.escape(state_dir()), "coordinators", "*.json")):
        cur = tasks.read_json(path)
        if cur and cur.get("run") in keys:
            sid = os.path.basename(path)[:-len(".json")]
            append(cur["run"], {"role": "coordinator", "session": sid, "until": t, "close": True})
            os.unlink(path)


def sessions(recs):
    """(launched, windows): launched agents merged by session; coordinator windows [since, until)."""
    launched, order = {}, []
    windows, open_ = [], {}
    # Records come from several files (a short name's and its prefix's): take them in time order, so a
    # close record cannot end a window that opens after it. At one time, in the order they were written
    # (seq; older records without one keep their file order).
    def when(r):
        t = (r.get("until") if r.get("close") else (r.get("time") if r.get("update") else r.get("since"))) or ""
        return (t, r.get("seq") or 0)
    for r in sorted(recs, key=when):
        if r.get("role") == "coordinator":
            sid = r.get("session")
            if r.get("close"):
                w = open_.pop(sid, None)
                if w is not None:
                    w["until"] = r.get("until")
            elif sid is None or sid not in open_:
                w = dict(r)
                windows.append(w)
                if sid is not None:
                    open_[sid] = w
            continue
        sid = r.get("session")
        key = sid or ("%s-%s-%s" % (r.get("role"), r.get("term"), r.get("since")))
        if r.get("update"):
            if key in launched:
                launched[key].update({k: v for k, v in r.items() if k not in ("update", "since", "run", "seq")})
            continue
        if key not in launched:
            launched[key] = dict(r)
            order.append(key)
    return [launched[k] for k in order], windows


# A wait longer than this between two requests outlives a 5-minute prompt cache.
LONG_WAIT = 300

# Parsed transcripts, by path: (mtime, size, [(rid, time, record, sent)]). Keeps `board --watch` cheap.
_CACHE = {}
# The runs whose disk cache is loaded, by key: ({path: (mtime, size)} as on disk, paths asked for since).
_OPEN = {}
CACHE_VERSION = 1


def cost_cache_path(key):
    """runs/<key>/cost-cache.json: _CACHE's entries for the transcripts this run's reports priced."""
    return os.path.join(run_dir(key), "cost-cache.json")


def _cached_time(value):
    if value is None:
        return None
    parsed = tasks.parse_iso(value)
    if parsed is None:
        raise ValueError("bad time %r" % (value,))
    return parsed


def _cached_usage(rec):
    for u in [rec] + rec["advisor"]:
        if not isinstance(u["model"], (str, type(None))) or \
                not all(isinstance(u[k], (int, float)) for k in ("input", "w5", "w1", "read", "output")):
            raise ValueError("bad usage record")
    return rec


def _read_cost_cache(key):
    """{path: _CACHE entry}; empty when the file is missing, unreadable or the wrong shape."""
    data = tasks.read_json(cost_cache_path(key))
    try:
        if data["v"] != CACHE_VERSION:
            return {}
        return {path: (mtime, size, [(rid, _cached_time(at), _cached_usage(rec), _cached_time(sent))
                                     for rid, at, rec, sent in reqs])
                for path, (mtime, size, reqs) in data["files"].items()}
    except (TypeError, ValueError, KeyError, AttributeError):
        return {}


def load_cost_cache(key):
    """Fill _CACHE from the run's disk cache; pair with save_cost_cache."""
    stored = _read_cost_cache(key)
    for path, hit in stored.items():
        _CACHE.setdefault(path, hit)
    _OPEN[key] = ({path: hit[:2] for path, hit in stored.items()}, set())


def save_cost_cache(key):
    """Write the run's disk cache when its transcripts changed since the load. Never fails."""
    stored, asked = _OPEN.pop(key)
    keep = {path: _CACHE[path] for path in set(stored) | asked if path in _CACHE and os.path.exists(path)}
    if {path: hit[:2] for path, hit in keep.items()} == stored:
        return

    def iso(t):
        return None if t is None else t.isoformat()

    files = {path: [mtime, size, [[rid, iso(at), rec, iso(sent)] for rid, at, rec, sent in reqs]]
             for path, (mtime, size, reqs) in keep.items()}
    path = cost_cache_path(key)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    try:
        os.makedirs(run_dir(key), exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"v": CACHE_VERSION, "files": files}, f, separators=(",", ":"))
        os.replace(tmp, path)
    except OSError:
        pass


def file_requests(path):
    for _, asked in _OPEN.values():
        asked.add(path)
    try:
        st = os.stat(path)
    except OSError:
        return []
    hit = _CACHE.get(path)
    if hit and hit[0] == st.st_mtime and hit[1] == st.st_size:
        return hit[2]
    best = {}
    try:
        tasks.read_file_requests(path, None, best)
    except OSError:
        return []
    # time: the request's first assistant entry. sent: when it was sent, which is the last entry
    # written before that one (the prompt or tool result that started it), if it is not an assistant
    # entry; else the first assistant entry. Answer time is then not counted as waiting.
    times, sent = {}, {}
    last = None
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            for raw in f:
                if '"timestamp"' not in raw:
                    continue
                try:
                    e = json.loads(raw)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                ts = tasks.parse_iso(e.get("timestamp")) if e.get("timestamp") else None
                rid = e.get("requestId")
                if rid and e.get("type") == "assistant":
                    if rid not in times:
                        times[rid] = ts
                        sent[rid] = last if last is not None and ts is not None and last <= ts else ts
                    last = None
                elif ts is not None:
                    last = ts
    except OSError:
        pass
    out = [(rid, times.get(rid), rec, sent.get(rid)) for rid, rec in best.items()]
    _CACHE[path] = (st.st_mtime, st.st_size, out)
    return out


def session_files(session, follow):
    first = tasks.find_transcript(session)
    if not first:
        return []
    if follow:
        return tasks.transcript_files(first)
    return [first] + tasks.subagent_files(first)


def empty_totals():
    return {"requests": 0, "input": 0, "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0,
            "output": 0, "dollars": 0.0, "unpriced_models": [], "first": None, "last": None,
            "long_waits": 0, "rewritten_after_wait": 0, "longest_wait_s": None}


def add_waits(tot, reqs):
    """Waits between consecutive requests of one transcript: reqs are (sent, record). A wait over
    LONG_WAIT seconds outlives a 5-minute cache; the request after it shows what was written again."""
    reqs = sorted((x for x in reqs if x[0] is not None), key=lambda x: x[0])
    for (a, _), (b, rec) in zip(reqs, reqs[1:]):
        gap = (b - a).total_seconds()
        if tot["longest_wait_s"] is None or gap > tot["longest_wait_s"]:
            tot["longest_wait_s"] = round(gap)
        if gap > LONG_WAIT:
            tot["long_waits"] += 1
            tot["rewritten_after_wait"] += rec["w5"] + rec["w1"]


def add_request(tot, ts, rec):
    tot["requests"] += 1
    tot["input"] += rec["input"]
    tot["cache_write_5m"] += rec["w5"]
    tot["cache_write_1h"] += rec["w1"]
    tot["cache_read"] += rec["read"]
    tot["output"] += rec["output"]
    d = tasks.request_dollars(rec)
    if d is None:
        tot["unpriced_models"] = sorted(set(tot["unpriced_models"]) | {rec["model"] or "?"})
    else:
        tot["dollars"] += d
    if ts:
        tot["first"] = ts if tot["first"] is None or ts < tot["first"] else tot["first"]
        tot["last"] = ts if tot["last"] is None or ts > tot["last"] else tot["last"]


def price(files, since, until, seen):
    """Totals of the requests in files inside [since, until), skipping requestIds in `seen`."""
    tot = empty_totals()
    for path in files:
        mine = []
        for rid, ts, rec, sent in file_requests(path):
            if rid in seen:
                continue
            if since is not None and (ts is None or ts < since):
                continue
            if until is not None and ts is not None and ts >= until:
                continue
            seen.add(rid)
            add_request(tot, ts, rec)
            mine.append((sent, rec))
        add_waits(tot, mine)
    return tot


def frozen_entries(key):
    data = tasks.read_json(os.path.join(run_dir(key), "cost.json"))
    out = {}
    for e in (data or {}).get("sessions", []):
        out[(e.get("role"), e.get("session"), e.get("since"))] = e
    return out


def finish_line(base, tot):
    line = dict(base)
    minutes = None
    if tot["first"] and tot["last"]:
        minutes = round((tot["last"] - tot["first"]).total_seconds() / 60, 1)
    line.update({k: tot[k] for k in ("requests", "input", "cache_write_5m", "cache_write_1h", "cache_read", "output",
                                     "long_waits", "rewritten_after_wait", "longest_wait_s")})
    line["dollars"] = None if tot["unpriced_models"] else round(tot["dollars"], 6)
    line["minutes"] = minutes
    if tot["unpriced_models"]:
        line["note"] = "unknown model: " + ", ".join(tot["unpriced_models"])
    return line


def session_lines(recs, frozen=None):
    """One priced line per launched session and per coordinator window."""
    frozen = frozen or {}
    launched, windows = sessions(recs)
    seen, out = set(), []
    for r in launched:
        if r.get("failed"):
            continue  # registered, but the agent never started: no line, not a phantom $0
        base = {k: r.get(k) for k in ("run", "role", "session", "coordinator_session", "term", "program",
                                      "model", "effort", "task", "round", "label", "since")}
        program = r.get("program") or "claude"
        if program != "claude":
            base.update(dollars=None, requests=None, billed_by=BILLED_BY.get(program, program))
            out.append(base)
            continue
        files = session_files(r.get("session"), follow=True)
        if not files:
            old = frozen.get((r.get("role"), r.get("session"), r.get("since")))
            out.append(dict(old, frozen=True) if old else dict(base, requests=None, dollars=None,
                                                                 note="not measured: no transcript"))
            continue
        out.append(finish_line(base, price(files, None, None, seen)))
    for w in windows:
        base = {k: w.get(k) for k in ("run", "role", "session", "program", "since", "until")}
        if not w.get("session"):
            out.append(dict(base, requests=None, dollars=None, note="coordinator not measured (no Claude Code session id)"))
            continue
        # Follow /clear: the window's bounds keep other phases out.
        files = session_files(w["session"], follow=True)
        if not files:
            old = frozen.get(("coordinator", w["session"], w.get("since")))
            out.append(dict(old, frozen=True) if old else dict(base, requests=None, dollars=None,
                                                             note="not measured: no transcript"))
            continue
        tot = price(files, tasks.parse_iso(w.get("since")), tasks.parse_iso(w.get("until")) if w.get("until") else None, seen)
        out.append(finish_line(base, tot))
    return out


def summarise(lines, billing):
    """Per-role totals, priced Claude lines apart from unpriced other CLIs."""
    roles = {}
    unpriced = []
    for ln in lines:
        if ln.get("billed_by"):
            unpriced.append({k: ln.get(k) for k in ("role", "program", "model", "round", "task", "billed_by")})
            continue
        r = roles.setdefault(ln.get("role"), {"role": ln.get("role"), "sessions": 0, "requests": 0, "dollars": 0.0,
                                              "cache_write_5m": 0, "cache_write_1h": 0, "cache_read": 0,
                                              "input": 0, "minutes": 0.0, "models": [], "rounds": [], "tasks": [],
                                              "long_waits": 0, "rewritten_after_wait": 0, "longest_wait_s": None})
        r["sessions"] += 1
        for k in ("requests", "cache_write_5m", "cache_write_1h", "cache_read", "input", "minutes", "long_waits",
                  "rewritten_after_wait"):
            if isinstance(ln.get(k), (int, float)):
                r[k] += ln[k]
        w = ln.get("longest_wait_s")
        if isinstance(w, (int, float)) and (r["longest_wait_s"] is None or w > r["longest_wait_s"]):
            r["longest_wait_s"] = w
        if ln.get("dollars") is None and ln.get("requests") is None:
            r["unmeasured"] = r.get("unmeasured", 0) + 1
        elif ln.get("dollars") is None:
            r["dollars"] = None
            r["unpriced"] = True
        elif r["dollars"] is not None:
            r["dollars"] += ln["dollars"]
        m = ln.get("model")
        if m:
            m = m + (":" + ln["effort"] if ln.get("effort") else "")
            if m not in r["models"]:
                r["models"].append(m)
        if ln.get("round") is not None and ln["round"] not in r["rounds"]:
            r["rounds"].append(ln["round"])
        if ln.get("task") and ln["task"] not in r["tasks"]:
            r["tasks"].append(ln["task"])
    total = sum(r["dollars"] for r in roles.values() if isinstance(r["dollars"], (int, float)))
    out = []
    for role in sorted(roles, key=lambda x: (ROLE_ORDER.index(x) if x in ROLE_ORDER else 99, str(x))):
        r = roles[role]
        if isinstance(r["dollars"], float):
            r["dollars"] = round(r["dollars"], 4)
        r["share"] = round(100 * r["dollars"] / total) if total and isinstance(r["dollars"], (int, float)) else None
        reads = r["cache_read"]
        prompt = reads + r["cache_write_5m"] + r["cache_write_1h"] + r["input"]
        r["cache_hit"] = round(100 * reads / prompt) if prompt else None
        r["minutes"] = round(r["minutes"], 1)
        for k in ("models", "rounds", "tasks"):
            if not r[k]:
                del r[k]
        out.append(r)
    return {"billing": billing, "dollars": round(total, 4), "roles": out, "unpriced": unpriced,
            "unmeasured": sum(r.get("unmeasured", 0) for r in out),
            "minutes": round(sum(r["minutes"] for r in out), 1)}


def run_cost(key, billing):
    lines = session_lines(records(key), frozen_entries(key))
    out = summarise(lines, billing)
    out["run"] = key
    return out, lines


def session_cost(session, billing):
    """Everything one coordinator session drove, across runs."""
    lines, runs = [], []
    for folder in sorted(glob.glob(os.path.join(glob.escape(state_dir()), "runs", "*"))):
        key = os.path.basename(folder)
        recs = read_lines(os.path.join(folder, "sessions.jsonl"))
        mine = [r for r in recs if r.get("coordinator_session") == session
                or (r.get("role") == "coordinator" and r.get("session") == session)]
        if not mine:
            continue
        runs.append(key)
        lines.extend(session_lines(mine, frozen_entries(key)))
    out = summarise(lines, billing)
    out.update(session=session, runs=runs)
    return out, lines


def freeze(key, billing, phase=None):
    """Close the coordinator windows, write cost.json and add a ledger line per role session that has
    none yet. Worker attempts already have their own lines (tasks.py cost)."""
    close_windows(key)
    out, lines = run_cost(key, billing)
    folder = run_dir(key)
    os.makedirs(folder, exist_ok=True)
    data = dict(out, frozen=stamp(), sessions=lines)
    tmp = os.path.join(folder, "cost.json.tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, os.path.join(folder, "cost.json"))
    have = set()
    for e in read_lines(tasks.ledger_path()):
        if e.get("run") == key:
            have.add((e.get("role"), e.get("session"), e.get("since")))
    added = 0
    with open(tasks.ledger_path(), "a", encoding="utf-8") as f:
        for ln in lines:
            if ln.get("role") == "worker" or ln.get("frozen"):
                continue
            k = (ln.get("role"), ln.get("session"), ln.get("since"))
            if k in have:
                continue
            entry = {"run": key, "phase": phase, "billing": billing, "result": None}
            entry.update({x: ln.get(x) for x in ("role", "session", "coordinator_session", "program", "model", "effort",
                                                  "task", "round", "since", "until", "requests", "input", "cache_write_5m",
                                                  "cache_write_1h", "cache_read", "output", "dollars", "minutes",
                                                  "long_waits", "rewritten_after_wait", "longest_wait_s",
                                                  "billed_by", "note")})
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            added += 1
    out["frozen"] = data["frozen"]
    out["ledger_lines"] = added
    return out


LABELS = {"api": "at API list price", "subscription": "notional, at API list price (subscription)",
          "cursor": "at API list price (Claude part only)"}


def duration(seconds):
    return "%d s" % seconds if seconds < 120 else "%.1f min" % (seconds / 60.0)


def text(out):
    """The person's view of `hsk cost`."""
    head = out.get("run") or "session %s" % out.get("session")
    lines = ["%s   $%.2f %s   %s min of agent time" % (head, out["dollars"], LABELS.get(out["billing"], ""), out["minutes"])]
    for r in out["roles"]:
        if r.get("unmeasured") and not r["requests"]:
            lines.append("  %-12s not measured (%d sessions)" % (r["role"], r["unmeasured"]))
            continue
        d = "$%.2f" % r["dollars"] if isinstance(r["dollars"], (int, float)) else "$?"
        extra = []
        if r.get("tasks"):
            extra.append("%d tasks" % len(r["tasks"]))
        if r.get("rounds"):
            extra.append("%d rounds" % len(r["rounds"]))
        if r.get("cache_hit") is not None:
            extra.append("cache hit %d%%" % r["cache_hit"])
        extra.append("1h writes %d, 5m writes %d" % (r["cache_write_1h"], r["cache_write_5m"]))
        if r.get("longest_wait_s") is not None:
            extra.append("waits over 5 min %d (%d written after), longest %s" % (
                r.get("long_waits") or 0, r.get("rewritten_after_wait") or 0, duration(r["longest_wait_s"])))
        lines.append("  %-12s %-14s %7s %4s %5d req   %s" % (
            r["role"], ",".join(r.get("models", [])) or "-", d,
            ("%d%%" % r["share"]) if r.get("share") is not None else "", r["requests"], "   ".join(extra)))
    if out.get("unmeasured"):
        lines.append("  %d sessions not measured (no transcript); not in the total" % out["unmeasured"])
    for u in out["unpriced"]:
        lines.append("  + %s on %s (%s)%s, billed by %s" % (
            u["role"], u["program"], u.get("model") or "?", " round %s" % u["round"] if u.get("round") else "",
            u["billed_by"]))
    return "\n".join(lines)
