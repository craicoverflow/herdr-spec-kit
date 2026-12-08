#!/usr/bin/env python3
"""hsk: the kit's mechanics as commands, so no model follows a recipe or reads the config.

Every command reads the config itself (kitconfig.py), prints one line of compact JSON (or, where
it says so, text for a person) and exits non-zero with a one-line reason on stderr. tasks.py stays
the only reader and writer of the tasks file; hsk imports it. Standard library only, Python 3.9+.

    hsk argv --role <role> --run <key> [...]        the full argv of an agent the kit starts; registers it
    hsk cost <key> [--freeze [--phase p]] [--text]  what a run cost, by role
    hsk cost --session [<id>] [--text]              what one coordinator session drove, across runs
    hsk link <short-name> <prefix>                  tie a draft's short name to its spec prefix

Exit codes: 0 ok, 1 usage or a refused step, 2 bad config, 3 the agent or gate failed (see output).
"""

import argparse
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "..", "..", "review", "scripts"))

import adapters  # noqa: E402
import hcio  # noqa: E402
import kitconfig  # noqa: E402
import ledger  # noqa: E402
import tasks  # noqa: E402

KIT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
HSK = os.path.abspath(__file__)
REVIEW_ROLES = ("spec-review", "plan-review", "code-review")
CACHE_1H_ROLES = ("spec", "idea", "planner")


class Fail(Exception):
    """Exit 1 with a one-line reason."""


class Event(Exception):
    """A non-zero exit that still prints its JSON (an agent or a gate failed)."""

    def __init__(self, obj, code=3):
        super().__init__(obj.get("reason", ""))
        self.obj, self.code = obj, code


def out(obj):
    print(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def read_text(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError as e:
        raise Fail("cannot read %s: %s" % (path, e.strerror))


def write_text(path, text):
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def stdin_text():
    data = sys.stdin.read()
    if not data.strip():
        raise Fail("nothing on stdin")
    return data


# ---------------------------------------------------------------- argv

def kit_env(role, key, drafts=None):
    """The variables every agent the kit starts carries, so its own hsk calls know their run."""
    env = ["HSK_RUN=%s" % key, "HSK_ROLE=%s" % role, "HSK=%s" % HSK]
    if os.environ.get("PATH"):
        # An agent started by the hc core may lack hc and claude on its PATH (probe 2): pass ours.
        env.append("PATH=%s" % os.environ["PATH"])
    cs = ledger.coordinator_session()
    if cs:
        env.append("HSK_COORDINATOR_SESSION=%s" % cs)
    if drafts:
        env.append("HSK_DRAFTS=%s" % os.path.abspath(drafts))
    if role in CACHE_1H_ROLES:
        # Long waits on the person and on reviewers: keep the prompt cache for an hour.
        env.append("CLAUDE_CODE_PROMPT_CACHE_TTL=1h")
    return env


def base_argv(cfg, role, model=None, effort=None, round_=None):
    """(argv before the kit's additions, effort to apply, label)."""
    if role in ("spec", "idea", "planner", "triage"):
        m, e = cfg.role_model(role)
        return ["claude", "--model", model or m], effort or e, None
    if role == "worker":
        if not model:
            raise Fail("a worker needs --model (the tier's model)")
        return ["claude", "--model", model], effort, None
    if role == "spec-review":
        import reviewers
        try:
            r = reviewers.resolve(cfg.data, round_ or 1)
        except reviewers.ConfigError as e:
            raise kitconfig.ConfigError(str(e))
        return list(r["argv"]), effort, r["label"]
    if role in ("plan-review", "code-review"):
        argv = cfg.get("review", "argv")
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
            raise kitconfig.ConfigError("[review] argv must be a non-empty list of strings")
        if any("{prompt}" in a for a in argv):
            raise kitconfig.ConfigError("[review] argv cannot hold {prompt}")
        if role == "code-review" and effort not in (None, "low", "medium"):
            raise Fail("a review takes effort low or medium only")
        return list(argv), effort, os.path.basename(argv[0])
    raise Fail("unknown role %r" % role)


def make_argv(cfg, role, key, prompt, model=None, effort=None, round_=None, task=None, drafts=None,
              settings=None, session=None, register=True):
    """Build an agent's argv and register its session. Returns a dict with argv, session, program."""
    base, eff, label = base_argv(cfg, role, model, effort, round_)
    prog = adapters.program_of(base)
    ad = adapters.adapter(prog)
    if ad["session_id"] and not session:
        session = str(uuid.uuid4())
    if not ad["session_id"]:
        session = None
    extra = cfg.get("workers", "extra_args") if role == "worker" else []
    if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
        raise kitconfig.ConfigError("[workers] extra_args must be a list of strings")
    if "--disable-slash-commands" in extra:
        raise kitconfig.ConfigError("[workers] extra_args: --disable-slash-commands breaks /clear and /effort")
    try:
        argv, info = adapters.build(base, role, prompt, session=session, effort=eff,
                                    lean=cfg.lean(role) if ad["lean"] else None,
                                    env=kit_env(role, key, drafts), settings=settings, extra_args=extra)
    except adapters.AdapterError as e:
        raise kitconfig.ConfigError(str(e))
    model_used = info.get("model")
    if register:
        ledger.open_window(key)
        ledger.register(key, role, session, program=prog, model=model_used, effort=eff, task=task,
                        round=round_, label=label)
    return {"argv": argv, "session": session, "program": prog, "model": model_used, "effort": eff,
            "label": label or prog, "billed_by": info["billed_by"]}


def cmd_argv(a, cfg):
    prompt = read_text(a.prompt_file).strip() if a.prompt_file else a.prompt
    if not prompt:
        raise Fail("give --prompt or --prompt-file")
    settings = json.loads(a.settings) if a.settings else None
    r = make_argv(cfg, a.role, a.run, prompt, model=a.model, effort=a.effort, round_=a.round, task=a.task,
                  drafts=a.drafts, settings=settings, session=a.session)
    if a.print == "argv":
        print(json.dumps(r["argv"]))
    elif a.print == "sh":
        print(" ".join(shlex.quote(x) for x in r["argv"]))
    else:
        out(r)
    return 0


# ---------------------------------------------------------------- cost

def cmd_cost(a, cfg):
    billing = cfg.billing()
    if a.session is not None:
        sid = a.session or os.environ.get("CLAUDE_CODE_SESSION_ID")
        if not sid:
            raise Fail("no session id: give one, or run this from Claude Code")
        res, _ = ledger.session_cost(sid, billing)
    elif not a.run:
        raise Fail("give a run key (spec prefix or short name) or --session")
    elif a.freeze:
        res = ledger.freeze(a.run, billing, a.phase)
    else:
        res, _ = ledger.run_cost(a.run, billing)
    if a.text:
        print(ledger.text(res))
    else:
        out(res)
    return 0


def cmd_link(a, cfg):
    ledger.link(a.short, a.prefix)
    out({"ok": True, "linked": a.short, "to": a.prefix})
    return 0


# ---------------------------------------------------------------- run: helpers

NO_TIMERS = "End your turn now. Leave no background command, sleep or timer running."
DEBUG_PROTOCOL = ("Debugging protocol: reproduce, localise, rank at most three hypotheses, test the cheapest, fix, "
                  "re-run the full gate; after two failed hypotheses report blocked with the evidence.")


def stamp():
    return tasks.now_utc().strftime(tasks.TIME_FMT)


def call_tasks(fn, *args):
    """Run a tasks.py command in-process: (exit code, its JSON output)."""
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = fn(*args)
    text = buf.getvalue().strip()
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        data = {"text": text}
    return code, data


def load(path, tid):
    tf = tasks.TasksFile(path)
    if tf.errors:
        raise Fail("%s has grammar errors; run tasks.py lint" % path)
    return tf, tf.task(tid)


def tset(path, tid, **kv):
    tf = tasks.TasksFile(path)
    code, data = call_tasks(tasks.cmd_set, tf, tid, ["%s=%s" % (k, v) for k, v in kv.items()])
    if code:
        raise Fail("tasks set %s failed" % tid)
    return data


def cost(path, tid, result):
    call_tasks(tasks.cmd_cost, tasks.TasksFile(path), tid, result)


def tokens(t):
    a = t.get("attempts")
    return [x.partition(":") for x in a.split(">")] if a else []


def escalated(t):
    """Whether the latest attempt is a tier-up (ladder step 4c)."""
    tk = tokens(t)
    return len(tk) >= 2 and tk[-1][0] != tk[-2][0]


def run_key(tf):
    return tf.prefix


def state_file(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.wait.json" % t.id)


def save_wait(tf, t, **kv):
    path = state_file(tf, t)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_text(path, json.dumps(kv))


def read_wait(tf, t):
    return tasks.read_json(state_file(tf, t)) or {}


def since_turn(term, status):
    """The turn a just-started message runs in: turns count up at each turn's end."""
    _, s, _, _, turn = hcio.state(term)
    return turn if s == "working" else max(0, turn - 1)


def settle_slash(term):
    """Let a slash command finish before the next send."""
    for _ in range(10):
        time.sleep(hcio.poll())
        if hcio.state(term)[1] != "working":
            return


def brief_base(text):
    m = re.search(r"Branch:\s*`?([^`\s,]+)`?(?:,?\s*from\s*`?([^`\s]+?)`?[\s.,]*$)?", text, re.M)
    if not m:
        return None
    return "none" if m.group(1) == "none" else m.group(2)


def handoff_status(text):
    m = re.search(r"\*\*Status:\*\*\s*(done|blocked)", text)
    return m.group(1) if m else None


def fresh_file(path, since):
    """Whether path exists and was written at or after `since` (a datetime), with a second of slack."""
    try:
        mtime = os.path.getmtime(path)
    except OSError:
        return False
    return since is None or mtime >= since.timestamp() - 1


def statusline_settings():
    return {"statusLine": {"type": "command",
                           "command": "python3 %s" % os.path.join(HERE, "statusline.py")}}


# ---------------------------------------------------------------- run: dispatch

def worker_message(tf, t, o, branch, handover=False, context=None):
    rules = tasks.ask_rules(o["repo_abs"]) if o["repo_abs"] else []
    parts = ["Follow %s/skills/build/SKILL.md." % KIT,
             ("Next task: read %s and do exactly what it says. Same branch." if handover
              else "Read %s and do exactly what it says. Branch: " + (branch or "none") + ".") % o["brief"],
             "Task: %s. Spec: %s. Plan: %s. Tasks: %s. Coordinator: %s." % (
                 t.id, o["spec"] or "none", o["plan"] or "none", o["tasks"], hcio.me())]
    if rules:
        parts.append("Avoid commands matching: %s." % ", ".join(rules))
    if context:
        parts.append(context)
    return " ".join(parts)


def dispatch(path, tid, cfg, escalate=False, context=None):
    """Start a task's attempt: a fresh agent, or a hand-over to the group's live agent."""
    tf, t = load(path, tid)
    o = tf.obj(t)
    with open(o["brief"], encoding="utf-8") as f:
        base = brief_base(f.read())
    try:
        code, br = call_tasks(tasks.cmd_branch, tf, tid, "" if base in (None, "none") else base)
    except tasks.Refused as e:
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "git refused the branch: %s" % e}
    branch = br.get("branch")
    ledger.open_window(run_key(tf))
    me = hcio.me()
    tk = tokens(t)
    if escalate:
        last_tier, _, last_effort = tk[-1] if tk else (o["worker_tier"], "", o["effort"] or "")
        if last_tier == "opus":
            raise Fail("no tier above opus")
        tier = tasks.TIERS[tasks.TIERS.index(last_tier) + 1]
        effort = last_effort or o["effort"]
        advisor = "opus" if last_tier == "haiku" else o["advisor"]
    else:
        tier, effort, advisor = o["worker_tier"], o["effort"], o["advisor"]
    wt = o["worker_term"]
    if not escalate and wt and hcio.alive(wt):
        if o["worker_owner"] == me:
            return handover(path, tf, t, o, wt, effort, branch)
        hcio.end(wt)
    for attempt in (1, 2):
        start = stamp()
        settings = statusline_settings()
        if advisor:
            settings["advisorModel"] = advisor
        r = make_argv(cfg, "worker", run_key(tf), worker_message(tf, t, o, branch, context=context),
                      model=cfg.tier_model(tier), effort=effort, task=tid, settings=settings)
        started = hcio.start(r["argv"], "t%d-%s" % (t.n, re.sub(r"[^a-z0-9-]", "", tid.lower())),
                             o["repo_abs"] or tf.dir, mode="hc", notify=True, keep=True, outlive=True)
        term = started["term"]
        ledger.update(run_key(tf), r["session"], term=term)
        res, info = hcio.confirm_start(term)
        if res == "dialog" and "trust" in (info.get("msg") or "").lower():
            hcio.end(term)
            tset(path, tid, status="blocked", owner="", term="", started="")
            call_tasks(tasks.cmd_restore, tasks.TasksFile(path), tid)
            return {"event": "trust", "folder": o["repo_abs"],
                    "say": "Trust this folder once: cd %s && claude, accept the prompt, exit." % o["repo_abs"]}
        if res in ("started", "dialog"):
            break
        hcio.end(term)
        if attempt == 2:
            tset(path, tid, status="blocked")
            return {"event": "blocked", "why": "the agent did not start twice (%s)" % res}
    token = tier + (":" + effort if effort else "")
    tset(path, tid, status="running", attempts="+" + token, owner=me, term=term, tab="", started=start,
         session=r["session"], triage="")
    save_wait(tf, t, kind="report", turn=0)
    out_ = {"event": "started", "term": term, "attempt": token, "branch": branch, "session": r["session"]}
    if res == "dialog":
        out_.update(event="dialog", kind=info.get("kind"), msg=info.get("msg"), screen=hcio.screen(term))
    return out_


def handover(path, tf, t, o, term, effort, branch):
    """The next task of a group on its live agent: /clear (unless carry), /effort when it differs, the
    Next task message. The model stays; the session id is the group's."""
    group_prev = [x for x in tf.group(t) if x.n < t.n and x.get("term") == term]
    prev = group_prev[-1] if group_prev else None
    last = tokens(prev)[-1] if prev and tokens(prev) else ("", "", "")
    tier = last[0] or o["worker_tier"]
    start = stamp()
    if not o["carry"]:
        hcio.send(term, "/clear", raw=True)
        settle_slash(term)
    if effort and effort != last[2]:
        hcio.send(term, "/effort %s" % effort, raw=True)
        settle_slash(term)
    hcio.send(term, worker_message(tf, t, o, branch, handover=True))
    res, _ = hcio.confirm_start(term, since_turn=hcio.state(term)[4])
    token = tier + (":" + effort if effort else "")
    tset(path, t.id, status="running", attempts="+" + token, owner=hcio.me(), term=term, tab="", started=start,
         session=(prev.get("session") if prev else "") or "", triage="")
    save_wait(tf, t, kind="report", turn=since_turn(term, None))
    return {"event": "started", "term": term, "attempt": token, "branch": branch, "handover": True,
            "cleared": not o["carry"]}


def cmd_dispatch(a, cfg):
    out(dispatch(a.file, a.id, cfg))
    return 0


# ---------------------------------------------------------------- run: wait

def budget_check(tf, t):
    budget = tasks.brief_budget(tf, t)
    if not budget:
        return None
    marker = os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.budget" % t.id)

    def check():
        tf2 = tasks.TasksFile(tf.path)
        t2 = tf2.task(t.id)
        dollars, seen = tasks.ledger_dollars(tf2)
        live, _ = tasks.live_cost(tf2, t2, dollars, seen)
        if live is None:
            return None
        ratio = live / budget
        try:
            fired = float(open(marker).read().strip() or 0)
        except (OSError, ValueError):
            fired = 0
        step = int(ratio // 3) * 3
        if ratio >= 3 and step > fired:
            write_text(marker, str(step))
            return {"event": "over_budget", "task": t.id, "cost": round(live, 2), "budget": budget,
                    "ratio": round(ratio, 1), "say": "%s at %g× budget ($%.2f of $%.2f)" % (t.id, round(ratio, 1), live, budget)}
        return None
    return check


def cmd_wait(a, cfg):
    tf, t = load(a.file, a.id)
    o = tf.obj(t)
    term = o["term"]
    if not term:
        raise Fail("%s has no running agent (no term)" % a.id)
    w = read_wait(tf, t)
    started = tasks.parse_time(o["started"])
    since = tasks.parse_time(w.get("since")) or started
    if w.get("kind") == "gate":
        sent = tasks.parse_time(w.get("sent"))
        deadline = (sent.timestamp() if sent else time.time()) + 60 * (cfg.get("gates", "pr", "timeout_minutes") or 120)
        gate_file = os.path.join(os.path.dirname(o["handoff"]), "%s-gate.md" % t.id)

        def report():
            if not fresh_file(gate_file, sent):
                return None
            text = read_text(gate_file).strip()
            ok = text.startswith("gate: pass")
            return {"event": "gate_pass" if ok else "gate_fail", "text": text}
        nudge = ("No gate report received. Run python3 \"$HSK\" finish %s %s --gate pass|fail with the reason on "
                 "stdin, then end your turn." % (o["tasks"], t.id))
    else:
        deadline = (started.timestamp() if started else time.time()) + 60 * cfg.timeout_minutes()

        def report():
            if not fresh_file(o["handoff"], since):
                return None
            text = read_text(o["handoff"])
            st = handoff_status(text)
            if st == "blocked":
                return {"event": "blocked", "why": text.strip()}
            return {"event": "done"} if st == "done" else None
        nudge = ("No report received. Write your handoff and run python3 \"$HSK\" finish %s %s --status done|blocked "
                 "< <handoff file>, then end your turn." % (o["tasks"], t.id))
    r = hcio.wait_report(term, deadline, w.get("turn", 0), report, nudge, budget_check(tf, t))
    ev = r["event"]
    if ev == "blocked":
        tset(a.file, a.id, status="blocked")
    elif ev == "dialog" and r.get("kind") != "permission":
        tset(a.file, a.id, status="blocked")
    elif ev in ("exited", "silent", "timeout"):
        result = {"exited": "exit", "silent": "fail", "timeout": "timeout"}[ev]
        r = {"event": "failed", "reason": ev, "result": result,
             "next": "python3 %s triage %s %s --result %s" % (HSK, o["tasks"], t.id, result)}
    out(r)
    return 0


# ---------------------------------------------------------------- run: settle, ladder, triage

def pass_task(path, tid, record_cost=True):
    if record_cost:
        cost(path, tid, "pass")
    data = tset(path, tid, status="done")
    tf, t = load(path, tid)
    o = tf.obj(t)
    res = {"event": "pass", "task": tid, "head": data.get("changed", {}).get("head")}
    if o["last_in_group"]:
        hcio.end(o["term"])
        code, rr = call_tasks(tasks.cmd_restore, tf, tid)
        res.update(ended=o["term"], restored=rr.get("restored"))
    else:
        res["kept"] = o["term"]
    return res


def fail_task(path, tid, cfg, result, gate=None):
    """The ladder after a failed attempt: step 2 (same agent, effort up), else triage (step 3)."""
    tf, t = load(path, tid)
    tk = tokens(t)
    if result == "fail" and len(tk) == 1:
        cost(path, tid, "fail")
        o = tf.obj(t)
        tier, _, eff = tk[-1]
        cur = eff or o["effort"] or "medium"
        nxt = tasks.EFFORTS[min(tasks.EFFORTS.index(cur) + 1, len(tasks.EFFORTS) - 1)]
        start = stamp()
        hcio.send(o["term"], "/effort %s" % nxt, raw=True)
        settle_slash(o["term"])
        g = gate or {}
        msg = ("Follow %s/skills/build/SKILL.md. gate: fail. %s exited %s. Output: %s (full log: %s). %s Fix it on the "
               "same branch, update the handoff, then report again with python3 \"$HSK\" finish %s %s --status done." % (
                   KIT, (o["gate"] or {}).get("cmd") or "The gate", g.get("exit", "?"), g.get("tail") or g.get("log"),
                   g.get("log"), DEBUG_PROTOCOL, o["tasks"], tid))
        hcio.send(o["term"], msg)
        tset(path, tid, attempts="+%s:%s" % (tier, nxt), started=start, triage="")
        save_wait(tf, t, kind="report", turn=since_turn(o["term"], None))
        return {"event": "retry", "task": tid, "attempt": "%s:%s" % (tier, nxt)}
    return triage(path, tid, cfg, result, gate)


def triage(path, tid, cfg, result, gate=None):
    tf, t = load(path, tid)
    o = tf.obj(t)
    tk = tokens(t)
    if len(tk) >= 3 or escalated(t):
        cost(path, tid, result)
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "failed again after %s; step 5 of the ladder" % ">".join(
            "".join(x) for x in tk)}
    handoffs = os.path.dirname(o["handoff"])
    log = os.path.join(handoffs, "%s-gate.log" % tid)
    tail = os.path.join(handoffs, "%s-gate.tail.log" % tid)
    out_path = os.path.join(handoffs, "%s-triage.md" % tid)
    if os.path.exists(out_path):
        os.unlink(out_path)
    prompt = ("Follow %s/skills/run/triage.md. Task: %s. Brief: %s. Handoff: %s. Gate log tail: %s. Repo: %s.%s "
              "Write the result with python3 \"$HSK\" submit --out %s, then end your turn." % (
                  KIT, tid, o["brief"], o["handoff"] if o["handoff_exists"] else "none",
                  tail if os.path.exists(tail) else (log if os.path.exists(log) else "none"), o["repo_abs"],
                  " Worker terminal: %s." % o["term"] if result in ("timeout", "exit") and o["term"] else "",
                  out_path))
    r = make_argv(cfg, "triage", run_key(tf), prompt, task=tid)
    started = hcio.start(r["argv"], "triage-%s" % tid.lower(), o["repo_abs"] or tf.dir, notify=False, keep=True)
    term = started["term"]
    ledger.update(run_key(tf), r["session"], term=term)

    def report():
        if not os.path.exists(out_path):
            return None
        first = read_text(out_path).strip().splitlines()[:1]
        m = re.match(r"^class:\s*(brief|environment|flaky|capability)\s*$", first[0]) if first else None
        return {"event": "triage", "class": m.group(1) if m else None}
    tr = hcio.wait_report(term, time.time() + 600, 0, report, None)
    hcio.end(term)
    cls = tr.get("class") if tr.get("event") == "triage" else None
    if not cls:
        cost(path, tid, result)
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "triage gave no valid class (%s)" % tr.get("event")}
    tset(path, tid, triage=cls)
    cost(path, tid, result)
    reason = "\n".join(read_text(out_path).strip().splitlines()[1:]).strip()
    if cls in ("brief", "environment"):
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "class": cls, "why": reason, "triage": out_path}
    if cls == "flaky":
        if (o["gate"] or {}).get("kind") != "cmd":
            tset(path, tid, status="blocked")
            return {"event": "blocked", "task": tid, "class": cls, "why": "flaky on a non-cmd gate: " + reason}
        code, g = call_tasks(tasks.cmd_gate, tasks.TasksFile(path), tid, 1800)
        if g.get("passed"):
            res = pass_task(path, tid, record_cost=False)
            res["class"] = "flaky"
            return res
    return escalate(path, tid, cfg, cls, out_path)


def escalate(path, tid, cfg, cls, triage_path):
    """Ladder step 4c: a new agent one tier up at the same effort, after `tasks reset`."""
    tf, t = load(path, tid)
    o = tf.obj(t)
    tier = tokens(t)[-1][0] if tokens(t) else o["worker_tier"]
    if tier == "opus":
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "class": cls, "why": "capability, and opus is the top tier",
                "triage": triage_path}
    if o["term"]:
        hcio.end(o["term"])
    try:
        code, rs = call_tasks(tasks.cmd_reset, tasks.TasksFile(path), tid)
    except tasks.Refused as e:
        tset(path, tid, status="blocked", term="", owner="", started="")
        return {"event": "blocked", "task": tid, "why": "tasks reset refused: %s" % e,
                "next_tier": tasks.TIERS[tasks.TIERS.index(tier) + 1]}
    handoffs = os.path.dirname(o["handoff"])
    tail = os.path.join(handoffs, "%s-gate.tail.log" % tid)
    ctx = ["Retry after triage (%s): %s." % (cls, triage_path)]
    if os.path.exists(tail):
        ctx.append("Last gate output: %s." % tail)
    if o["handoff_exists"]:
        ctx.append("Previous handoff: %s." % o["handoff"])
    if rs.get("reset"):
        ctx.append("%s is back at the last passed commit." % o["branch"])
        if rs.get("backup"):
            ctx.append("The failed attempt is on branch %s (its last commit holds the uncommitted changes if there "
                       "were any). Never check out its specs/ or plans/." % rs["backup"])
        if rs.get("untracked"):
            ctx.append("These untracked files were left in place: %s." % ", ".join(rs["untracked"]))
    else:
        ctx.append("No reset was done (%s). Check the branch before you build on it." % rs.get("reason"))
    res = dispatch(path, tid, cfg, escalate=True, context=" ".join(ctx))
    res.update(class_=cls, reset=rs)
    res["class"] = res.pop("class_")
    if res.get("event") == "started":
        res["event"] = "escalated"
    return res


def cmd_settle(a, cfg):
    tf, t = load(a.file, a.id)
    o = tf.obj(t)
    if a.gate_result:
        out(pass_task(a.file, a.id) if a.gate_result == "pass" else fail_task(a.file, a.id, cfg, "fail"))
        return 0
    if not o["handoff_exists"]:
        raise Fail("no handoff at %s" % o["handoff"])
    text = read_text(o["handoff"])
    if handoff_status(text) != "done":
        raise Fail("the handoff does not say done")
    m = re.search(r"\*\*PR:\*\*\s*(https?://\S+)", text)
    if m:
        tset(a.file, a.id, pr=m.group(1))
    kind = (o["gate"] or {}).get("kind")
    if kind == "cmd":
        code, g = call_tasks(tasks.cmd_gate, tf, a.id, a.timeout)
        out(pass_task(a.file, a.id) if g.get("passed") else fail_task(a.file, a.id, cfg, "fail", g))
        return 0
    if kind == "pr":
        code, rule = call_tasks(tasks.cmd_gate_rule, tf, a.id, a.gate_file)
        pr = m.group(1) if m else o["pr"]
        if not rule.get("path") or not pr:
            tset(a.file, a.id, status="waiting")
            why = ("no pr gate rule (%s)" % (rule.get("missing") or "none found")) if not rule.get("path") \
                else "the handoff names no PR"
            out({"event": "waiting", "task": a.id, "why": why})
            return 0
        text = read_text(rule["path"]).replace("{pr}", pr)
        sent = stamp()
        turn = hcio.send(o["term"], "Follow %s/skills/build/SKILL.md. %s\nReport with python3 \"$HSK\" finish %s %s "
                         "--gate pass|fail (the reason on stdin), then end your turn." % (KIT, text.strip(), o["tasks"], a.id))
        save_wait(tf, t, kind="gate", sent=sent, turn=turn)
        out({"event": "gate_sent", "task": a.id, "rule": rule["path"], "source": rule.get("source"), "pr": pr})
        return 0
    tset(a.file, a.id, status="waiting")
    out({"event": "waiting", "task": a.id, "why": "manual gate: the person confirms it passed"})
    return 0


def cmd_triage(a, cfg):
    out(triage(a.file, a.id, cfg, a.result))
    return 0


def cmd_answer(a, cfg):
    """The person's answer to a blocked worker, word for word; the task runs again."""
    tf, t = load(a.file, a.id)
    o = tf.obj(t)
    if not o["term"] or not hcio.alive(o["term"]):
        raise Fail("%s has no live agent; set it pending and dispatch again" % a.id)
    words = sys.stdin.read()
    if words.endswith("\n"):
        words = words[:-1]
    if not words.strip():
        raise Fail("no words on stdin")
    since = stamp()
    turn = hcio.send(o["term"], words)
    tset(a.file, a.id, status="running")
    save_wait(tf, t, kind="report", turn=turn, since=since)
    out({"ok": True, "task": a.id, "sent": len(words), "next": "python3 %s wait %s %s" % (HSK, o["tasks"], a.id)})
    return 0


def cmd_end(a, cfg):
    hcio.end(a.term, tab=a.tab, pane=a.pane)
    out({"ok": True, "ended": a.term})
    return 0


# ---------------------------------------------------------------- inside a worker or reviewer

def tree_dirty(tf, t):
    repo = tasks.git_repo(tf, t)
    if repo is None:
        return []
    r = subprocess.run(["git", "-C", repo, "status", "--porcelain"] + tasks.own_files_excluded(tf, repo),
                       capture_output=True, text=True)
    return [l[3:] for l in r.stdout.splitlines() if l.strip()]


def cmd_finish(a, cfg):
    tf, t = load(a.file, a.id)
    text = stdin_text()
    handoffs = os.path.dirname(tf.handoff_path(t))
    if a.gate:
        path = os.path.join(handoffs, "%s-gate.md" % t.id)
        write_text(path, ("gate: %s %s" % (a.gate, text.strip())).strip() + "\n")
        out({"ok": True, "path": path, "next": NO_TIMERS})
        return 0
    if not a.status:
        raise Fail("give --status done|blocked, or --gate pass|fail")
    lines = text.strip().splitlines()
    if len(lines) > 15:
        raise Fail("the handoff has %d lines; at most 15" % len(lines))
    st = handoff_status(text)
    if st is None:
        lines.insert(1 if lines and lines[0].startswith("#") else 0, "**Status:** %s" % a.status)
    elif st != a.status:
        raise Fail("the handoff says %s, not %s" % (st, a.status))
    if a.status == "done":
        dirty = tree_dirty(tf, t)
        if dirty:
            raise Fail("the tree is not clean; commit or remove: %s" % ", ".join(dirty[:10]))
    write_text(tf.handoff_path(t), "\n".join(lines) + "\n")
    out({"ok": True, "path": tf.handoff_path(t), "next": NO_TIMERS})
    return 0


def cmd_submit(a, cfg):
    text = stdin_text()
    write_text(a.out, text.rstrip() + "\n")
    out({"ok": True, "path": os.path.abspath(a.out), "next": NO_TIMERS})
    return 0


# ---------------------------------------------------------------- phase agents (coordinator side)

ROLE_FILES = {"spec": "skills/spec/agent.md", "planner": "skills/plan/planner.md"}
ROLE_NAMES = {"spec": "spec", "planner": "plan", "idea": "idea"}


def drafts_of(path):
    return os.path.dirname(os.path.abspath(path))


def read_dispatch(path):
    d = {}
    for ln in read_text(path).splitlines():
        k, _, v = ln.partition(":")
        if v:
            d[k.strip()] = v.strip()
    if not d.get("term"):
        raise Fail("%s names no term" % path)
    d["path"] = os.path.abspath(path)
    d["drafts"] = os.path.dirname(d["path"])
    d["key"] = d.get("run") or os.path.basename(path)[:-len("-dispatch.md")]
    return d


def write_dispatch(path, d):
    keys = ("term", "tab", "started", "session", "role", "run", "turn")
    write_text(path, "".join("%s: %s\n" % (k, d[k]) for k in keys if d.get(k) not in (None, "")))


def event_path(drafts, key):
    return os.path.join(drafts, "%s-event.json" % key)


def cmd_agent_start(a, cfg):
    brief = os.path.abspath(a.brief)
    drafts = drafts_of(brief)
    folder = os.path.dirname(os.path.dirname(drafts))
    key = a.run
    me = hcio.me()
    if a.role == "idea":
        prompt = ("Follow the herdr-spec-kit:idea-refine skill on the idea in %s. Coordinator: %s. You never talk to the "
                  "person directly. Skip examples.md. For each question, run python3 \"$HSK\" ask with the question on "
                  "stdin and end your turn: the reply comes back as the coordinator's next message. After the skill's "
                  "last step, run python3 \"$HSK\" done with the one-pager on stdin and stop. %s" % (brief, me, NO_TIMERS))
    else:
        prompt = "Read %s/%s and follow it. Brief: %s. Coordinator: %s." % (KIT, ROLE_FILES[a.role], brief, me)
    r = make_argv(cfg, a.role, key, prompt, model=a.model, effort=a.effort, drafts=drafts)
    mode = "tab" if cfg.agent_tabs() else "hc"
    s = hcio.start(r["argv"], "%s-%s" % (ROLE_NAMES[a.role], key), folder, mode=mode, notify=True, keep=True,
                   outlive=True)
    ledger.update(key, r["session"], term=s["term"])
    res, info = hcio.confirm_start(s["term"])
    d = {"term": s["term"], "tab": s.get("tab") or "none", "started": stamp(), "session": r["session"],
         "role": a.role, "run": key, "turn": 0}
    dpath = os.path.join(drafts, "%s-dispatch.md" % key)
    write_dispatch(dpath, d)
    ev = {"event": "started", "dispatch": dpath, "term": s["term"], "tab": d["tab"], "model": r["model"],
          "effort": r["effort"]}
    if res == "dialog":
        ev.update(event="dialog", kind=info.get("kind"), msg=info.get("msg"), screen=hcio.screen(s["term"]))
    elif res != "started":
        ev.update(event=res)
    out(ev)
    return 0


def agent_event(d, timeout):
    ep = event_path(d["drafts"], d["key"])

    def report():
        e = tasks.read_json(ep)
        if not e:
            return None
        e = dict(e)
        if e.get("path") and os.path.exists(e["path"]):
            e["text"] = read_text(e["path"])
        return e
    r = report()
    if r:
        return r
    nudge = ("No report received. Run python3 \"$HSK\" ask, done or done --blocked with your text on stdin, then "
             "end your turn.")
    return hcio.wait_report(d["term"], time.time() + timeout, int(d.get("turn") or 0), report, nudge)


def cmd_agent_wait(a, cfg):
    d = read_dispatch(a.dispatch)
    r = agent_event(d, a.timeout)
    if r.get("event") == "silent":
        r = {"event": "silent", "why": "the agent ended two turns with no report"}
    out(r)
    return 0


def cmd_agent_reply(a, cfg):
    d = read_dispatch(a.dispatch)
    words = sys.stdin.read()
    if words.endswith("\n"):
        words = words[:-1]
    if not words.strip():
        raise Fail("no words on stdin")
    ep = event_path(d["drafts"], d["key"])
    if os.path.exists(ep):
        os.unlink(ep)
    turn = hcio.send(d["term"], words)
    d["turn"] = turn
    write_dispatch(d["path"], d)
    if not a.wait:
        out({"ok": True, "sent": len(words)})
        return 0
    return cmd_agent_wait(argparse.Namespace(dispatch=a.dispatch, timeout=a.timeout), cfg)


def remove_key_files(drafts, key):
    for p in os.listdir(drafts) if os.path.isdir(drafts) else []:
        if p.startswith(key + "-"):
            try:
                os.unlink(os.path.join(drafts, p))
            except OSError:
                pass
    try:
        os.rmdir(drafts)
    except OSError:
        pass


def cmd_agent_end(a, cfg):
    d = read_dispatch(a.dispatch)
    hcio.end(d["term"], tab=None if d.get("tab") in (None, "none") else d["tab"])
    if not a.keep_files:
        remove_key_files(d["drafts"], d["key"])
    out({"ok": True, "ended": d["term"]})
    return 0


def set_status(path, value):
    """Set `status:` in a file's frontmatter: the only edit the coordinator makes to these files."""
    text = read_text(path)
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        raise Fail("%s has no frontmatter" % path)
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            break
        if lines[i].startswith("status:"):
            lines[i] = "status: %s" % value
            write_text(path, "\n".join(lines))
            return
    raise Fail("%s has no status line" % path)


def cmd_approve(a, cfg):
    path = os.path.abspath(a.path)
    name = os.path.basename(path)
    if a.what == "spec":
        if not name.endswith("-spec.md"):
            raise Fail("%s is not specs/<name>-spec.md" % path)
        prefix = name[:-len("-spec.md")]
        files = [path]
    else:
        if not name.endswith("-plan.md"):
            raise Fail("%s is not plans/<prefix>-plan.md" % path)
        prefix = name[:-len("-plan.md")]
        files = [path] + ([os.path.join(os.path.dirname(path), prefix + "-tasks.md")] if a.tasks else [])
    for f in files:
        set_status(f, "approved")
    ended = None
    if a.dispatch:
        d = read_dispatch(a.dispatch)
        hcio.end(d["term"], tab=None if d.get("tab") in (None, "none") else d["tab"])
        ended = d["term"]
        remove_key_files(d["drafts"], d["key"])
        ledger.link(d["key"], prefix)
    ledger.open_window(prefix)
    res = ledger.freeze(prefix, cfg.billing(), "spec" if a.what == "spec" else "plan")
    out({"ok": True, "approved": files, "ended": ended, "run": prefix, "cost": res["dollars"],
         "billing": res["billing"], "next": "Tell the person: type /clear, then run /herdr-spec-kit:%s."
         % ("plan" if a.what == "spec" else "run")})
    return 0


# ---------------------------------------------------------------- inside the spec agent or the planner

def agent_drafts(a):
    key = getattr(a, "key", None) or os.environ.get("HSK_RUN")
    drafts = getattr(a, "drafts", None) or os.environ.get("HSK_DRAFTS")
    if not key or not drafts:
        raise Fail("no run: give the short name and --drafts, or run inside an agent the kit started")
    return key, drafts


def cmd_ask(a, cfg):
    key, drafts = agent_drafts(a)
    path = os.path.join(drafts, "%s-ask.md" % key)
    write_text(path, stdin_text())
    write_text(event_path(drafts, key), json.dumps({"event": "ask", "path": path, "time": stamp()}))
    out({"ok": True, "path": path, "next": "End your turn now. The person's reply comes as the coordinator's next "
                                           "message. Leave no background command or timer running."})
    return 0


def cmd_done(a, cfg):
    key, drafts = agent_drafts(a)
    path = os.path.join(drafts, "%s-%s.md" % (key, "blocked" if a.blocked else "result"))
    write_text(path, stdin_text())
    write_text(event_path(drafts, key), json.dumps({"event": "blocked" if a.blocked else "done", "path": path,
                                                    "time": stamp()}))
    out({"ok": True, "path": path, "next": NO_TIMERS})
    return 0


def review_paths(drafts, key, target, n, check):
    stem = "%s-review-%s" % (key, "check" if check else n) if target == "spec" else "%s-plan-review-%s" % (key, n)
    tri = "%s-triage-%s" % (key, "check" if check else n) if target == "spec" else "%s-plan-triage-%s" % (key, n)
    return os.path.join(drafts, stem + ".md"), os.path.join(drafts, tri + ".md"), \
        os.path.join(drafts, "%s-round-%s%s.json" % (key, target, "-check" if check else "-%d" % n))


def cmd_review_round(a, cfg):
    key, drafts = agent_drafts(a)
    target = os.path.abspath(a.path)
    n = 2 if a.check else a.round
    review, triage_file, state = review_paths(drafts, key, a.target, n, a.check)
    os.makedirs(drafts, exist_ok=True)
    left = [p for p in os.listdir(drafts) if p.startswith(key + "-") and re.search(
        r"-(plan-)?(review|triage)-", p) and p.endswith(".md")]
    if left:
        raise Fail("earlier review files are still in %s: %s; run hsk review finish first" % (drafts, ", ".join(left)))
    if a.target == "spec" and n == 1 and not a.check:
        result = os.path.join(drafts, "%s-result.md" % key)
        if os.path.exists(result):
            os.unlink(result)
    mode = {"spec": "spec.md", "plan": "plan.md"}[a.target]
    words = ["Follow %s/skills/review/%s on %s." % (KIT, mode, target)]
    if a.target == "plan":
        words.append("Round: %d." % n)
    words.append("Read-only: never edit it. Read every input with python3 \"$HSK\" bundle --%s %s." % (a.target, target))
    if a.check:
        words.append("Targeted check of these sections only: %s." % a.check)
    elif a.changed:
        words.append("Changed since the last round: %s. Check these closely for regressions, and still review the "
                     "whole spec." % a.changed)
    words.append("Write the review with python3 \"$HSK\" submit --out %s (the review on stdin), then end your turn. "
                 "Message nobody." % review)
    role = "spec-review" if a.target == "spec" else "plan-review"
    r = make_argv(cfg, role, key, " ".join(words), round_=n if role == "spec-review" else None)
    mode_ = "pane" if cfg.agent_tabs() else "hc"
    s = hcio.start(r["argv"], "review-%d-%s" % (n, key), os.path.dirname(os.path.dirname(drafts)), mode=mode_,
                   notify=False, keep=True)
    if r["session"]:
        ledger.update(key, r["session"], term=s["term"])

    def report():
        return {"event": "review"} if os.path.exists(review) and os.path.getsize(review) else None
    w = hcio.wait_report(s["term"], time.time() + a.timeout, 0, report, None)
    hcio.end(s["term"], pane=s.get("pane"))
    ok = w.get("event") == "review"
    info = {"target": a.target, "name": os.path.basename(target)[:-3], "round": n, "check": bool(a.check),
            "label": r["label"], "program": r["program"], "status": "ok" if ok else "failed",
            "review": review, "triage": triage_file}
    write_text(state, json.dumps(info))
    res = {"event": "review" if ok else "failed", "round": n, "label": r["label"], "program": r["program"]}
    if ok:
        res["text"] = read_text(review)
    else:
        res["why"] = w.get("event")
    out(res)
    return 0


def cmd_review_finish(a, cfg):
    key, drafts = agent_drafts(a)
    n = 2 if a.check else a.round
    found = None
    for target in ("spec", "plan"):
        p = review_paths(drafts, key, target, n, a.check)[2]
        if os.path.exists(p):
            found = p
    if not found:
        raise Fail("no review round %s to finish; run hsk review round first" % n)
    info = json.loads(read_text(found))
    triage_lines = sys.stdin.read() if info["status"] == "ok" else ""
    if info["status"] == "ok":
        write_text(info["triage"], triage_lines.strip() + ("\n" if triage_lines.strip() else ""))
    import reviewers
    ns = argparse.Namespace(name=info["name"], round=n, check=info["check"], label=info["label"],
                            program=info["program"], status=info["status"],
                            review=info["review"] if os.path.exists(info["review"]) else None,
                            triage=info["triage"] if info["status"] == "ok" else None)
    try:
        rec = reviewers.record(ns)
    except reviewers.ConfigError as e:
        raise Fail(str(e))
    os.unlink(found)
    e = rec["entry"]
    out({"ok": True, "round": n, "status": e["status"], "blockers": e.get("blockers"), "suggestions": e.get("suggestions")})
    return 0


def wikilinks(text):
    return re.findall(r"\[\[([^\]|#]+)(?:[#|][^\]]*)?\]\]", text)


def bundle_text(paths):
    parts = []
    for label, p in paths:
        try:
            body = read_text(p)
        except Fail:
            body = "(missing)"
        parts.append("===== %s: %s =====\n%s" % (label, p, body.rstrip()))
    return "\n\n".join(parts)


def profiles(spec, section):
    script = os.path.join(KIT, "skills", "review", "scripts", "profiles.py")
    r = subprocess.run([sys.executable, script, "show", "--spec", spec, "--section", section],
                       capture_output=True, text=True)
    return r.stdout.strip() or r.stderr.strip() or "(no matching profiles)"


def cmd_bundle(a, cfg):
    if a.spec:
        spec = os.path.abspath(a.spec)
        text = read_text(spec)
        folder = os.path.dirname(spec)
        paths = [("spec", spec)]
        for name in wikilinks(text):
            p = os.path.join(folder, name + ".md")
            if os.path.exists(p) and p not in [x[1] for x in paths]:
                paths.append(("builds on", p))
        body = bundle_text(paths)
        body += "\n\n===== profile Review checks =====\n" + profiles(spec, "Review")
        print(body)
        return 0
    plan = os.path.abspath(a.plan)
    prefix = os.path.basename(plan)[:-len("-plan.md")]
    plans = os.path.dirname(plan)
    spec = os.path.join(os.path.dirname(plans), "specs", prefix + "-spec.md")
    tasks_file = os.path.join(plans, prefix + "-tasks.md")
    paths = [("spec", spec), ("plan", plan), ("tasks", tasks_file)]
    briefs = os.path.join(plans, prefix + "-briefs")
    for b in sorted(os.listdir(briefs) if os.path.isdir(briefs) else [], key=lambda x: int(re.sub(r"\D", "", x) or 0)):
        paths.append(("brief", os.path.join(briefs, b)))
    body = bundle_text(paths)
    tf = tasks.TasksFile(tasks_file)
    code, lint = call_tasks(tasks.lint, tf, True)
    tiers = {t: cfg.tier_model(t) for t in tasks.TIERS}
    body += "\n\n===== tasks.py lint --plan =====\n" + json.dumps(lint, indent=1)
    body += "\n\n===== tier models (config) =====\n" + json.dumps(tiers)
    body += "\n\n===== profile Plan rules =====\n" + profiles(spec, "Plan")
    body += "\n\n===== profile Build rules =====\n" + profiles(spec, "Build")
    print(body)
    return 0


def cmd_size(a, cfg):
    f = {}
    for tok in a.factors:
        m = re.match(r"^([DSVRNC])([0-2])$", tok)
        if not m or m.group(1) in f:
            raise Fail("factors are D, S, V, R, N, C, each 0, 1 or 2, once: got %r" % tok)
        f[m.group(1)] = int(m.group(2))
    if len(f) != 6:
        raise Fail("give all six factors: D S V R N C")
    out(tasks.size_card(f, a.kind))
    return 0


def cmd_baseline(a, cfg):
    repo = os.path.abspath(os.path.expanduser(a.repo))
    if not a.cmd:
        raise Fail("give the command after --")
    logs = os.path.abspath("logs")
    os.makedirs(logs, exist_ok=True)
    log = os.path.join(logs, "baseline-%s-%s.log" % (os.path.basename(repo), stamp().replace(":", "")))
    with tempfile.TemporaryDirectory(prefix="hsk-baseline-") as tmp:
        work = os.path.join(tmp, os.path.basename(repo))
        r = subprocess.run(["git", "clone", "--quiet", repo, work], capture_output=True, text=True)
        if r.returncode:
            raise Fail("git clone %s: %s" % (repo, r.stderr.strip()))
        if a.ref:
            r = subprocess.run(["git", "-C", work, "checkout", "--quiet", a.ref], capture_output=True, text=True)
            if r.returncode:
                raise Fail("git checkout %s: %s" % (a.ref, r.stderr.strip()))
        cmd = a.cmd[1:] if a.cmd[0] == "--" else a.cmd
        with open(log, "wb") as f:
            try:
                p = subprocess.run(["bash", "-c", shlex.join(cmd) if len(cmd) > 1 else cmd[0]], cwd=work, stdout=f,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=a.timeout)
                code = p.returncode
            except subprocess.TimeoutExpired:
                code = 124
    with open(log, encoding="utf-8", errors="replace") as f:
        tail = f.read().splitlines()[-20:]
    out({"exit": code, "log": log, "tail": tail})
    return 0


# ---------------------------------------------------------------- main

def parser():
    p = argparse.ArgumentParser(prog="hsk", description="herdr-spec-kit mechanics.")
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("argv", help="the full argv of an agent the kit starts; registers its session")
    s.add_argument("--role", required=True, choices=kitconfig.ROLES)
    s.add_argument("--run", required=True, help="spec prefix, or the draft's short name")
    s.add_argument("--model")
    s.add_argument("--effort", choices=kitconfig.EFFORTS)
    s.add_argument("--round", type=int)
    s.add_argument("--task")
    s.add_argument("--drafts", help="the drafts folder its hsk ask/done calls write to")
    s.add_argument("--settings", help="extra --settings JSON (merged into the one --settings)")
    s.add_argument("--session", help="use this session id instead of a new one")
    s.add_argument("--prompt")
    s.add_argument("--prompt-file")
    s.add_argument("--print", choices=("json", "argv", "sh"), default="json")
    s.set_defaults(fn=cmd_argv)

    s = sub.add_parser("cost", help="what a run, or a coordinator session, cost by role")
    s.add_argument("run", nargs="?")
    s.add_argument("--session", nargs="?", const="", default=None)
    s.add_argument("--freeze", action="store_true", help="phase end: close windows, write cost.json and ledger lines")
    s.add_argument("--phase", choices=("spec", "plan", "run"))
    s.add_argument("--text", action="store_true", help="a table for the person instead of JSON")
    s.set_defaults(fn=cmd_cost)

    s = sub.add_parser("link", help="tie a draft's short name to the spec prefix it became")
    s.add_argument("short")
    s.add_argument("prefix")
    s.set_defaults(fn=cmd_link)

    # Phase agents, coordinator side.
    ag = sub.add_parser("agent", help="start, wait on, reply to and end the spec agent, planner or idea agent")
    asub = ag.add_subparsers(dest="agent_cmd")
    s = asub.add_parser("start", help="start it with its brief; writes the dispatch file")
    s.add_argument("--role", required=True, choices=("spec", "planner", "idea"))
    s.add_argument("--run", required=True, help="the short name (spec, idea) or the spec prefix (planner)")
    s.add_argument("--brief", required=True)
    s.add_argument("--model")
    s.add_argument("--effort", choices=kitconfig.EFFORTS)
    s.set_defaults(fn=cmd_agent_start)
    s = asub.add_parser("wait", help="one event: ask, done, blocked, dialog, exited, silent or timeout, with its text")
    s.add_argument("dispatch")
    s.add_argument("--timeout", type=int, default=1800)
    s.set_defaults(fn=cmd_agent_wait)
    s = asub.add_parser("reply", help="send the person's words from stdin, unedited")
    s.add_argument("dispatch")
    s.add_argument("--wait", action="store_true", help="then wait for the next event")
    s.add_argument("--timeout", type=int, default=1800)
    s.set_defaults(fn=cmd_agent_reply)
    s = asub.add_parser("end", help="close its tab or terminal and delete its draft files")
    s.add_argument("dispatch")
    s.add_argument("--keep-files", action="store_true")
    s.set_defaults(fn=cmd_agent_end)

    s = sub.add_parser("approve", help="status: approved on the person's yes, end the agent, freeze the cost")
    s.add_argument("what", choices=("spec", "plan"))
    s.add_argument("path")
    s.add_argument("--tasks", action="store_true", help="the yes covers the tasks file too")
    s.add_argument("--dispatch", help="the agent's dispatch file, to end it")
    s.set_defaults(fn=cmd_approve)

    # Inside the spec agent, the idea agent or the planner.
    for name, fn, h in (("ask", cmd_ask, "write a question for the person (stdin); end your turn after"),
                        ("done", cmd_done, "write the result (stdin), or --blocked and why; end your turn after")):
        s = sub.add_parser(name, help=h)
        s.add_argument("key", nargs="?", help="default: $HSK_RUN")
        s.add_argument("--drafts", help="default: $HSK_DRAFTS")
        if name == "done":
            s.add_argument("--blocked", action="store_true")
        s.set_defaults(fn=fn)
    rv = sub.add_parser("review", help="a review round of the spec or plan, and its triage")
    rsub = rv.add_subparsers(dest="review_cmd")
    s = rsub.add_parser("round", help="start a fresh reviewer, wait, close it; prints the review")
    s.add_argument("round", type=int)
    s.add_argument("--target", required=True, choices=("spec", "plan"))
    s.add_argument("path")
    s.add_argument("--changed", help="round two: the headings changed since round one")
    s.add_argument("--check", metavar="HEADINGS", help="the targeted check of these sections only")
    s.add_argument("--timeout", type=int, default=1200)
    s.add_argument("--drafts")
    s.set_defaults(fn=cmd_review_round)
    s = rsub.add_parser("finish", help="triage lines on stdin (B1 accept: why); records the round, moves its files")
    s.add_argument("round", type=int)
    s.add_argument("--check", action="store_true")
    s.add_argument("--drafts")
    s.set_defaults(fn=cmd_review_finish)
    s = sub.add_parser("bundle", help="every input of a spec or plan review in one read (text)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--spec")
    g.add_argument("--plan")
    s.set_defaults(fn=cmd_bundle)
    s = sub.add_parser("submit", help="write a review or triage result (stdin) to --out")
    s.add_argument("--out", required=True)
    s.set_defaults(fn=cmd_submit)
    s = sub.add_parser("size", help="the sizing card for six scores: D1 S0 V1 R0 N0 C1")
    s.add_argument("factors", nargs=6)
    s.add_argument("--kind")
    s.set_defaults(fn=cmd_size)
    s = sub.add_parser("baseline", help="run a build or test command on a clean clone, outside the repo")
    s.add_argument("--repo", required=True)
    s.add_argument("--ref")
    s.add_argument("--timeout", type=int, default=3600)
    s.add_argument("cmd", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_baseline)

    # Run.
    for name, fn, h in (("dispatch", cmd_dispatch, "start the task's attempt: fresh agent or hand-over"),
                        ("wait", cmd_wait, "wait for the task's report: done, blocked, dialog, failed, over_budget"),
                        ("settle", cmd_settle, "after done: record the PR, run the gate, pass or step down the ladder"),
                        ("triage", cmd_triage, "after a timeout, exit or silent end: triage and the ladder")):
        s = sub.add_parser(name, help=h)
        s.add_argument("file")
        s.add_argument("id")
        if name == "settle":
            s.add_argument("--gate-file", default=None)
            s.add_argument("--gate-result", choices=("pass", "fail"), help="the pr gate's confirmed answer")
            s.add_argument("--timeout", type=int, default=1800)
        if name == "triage":
            s.add_argument("--result", required=True, choices=("fail", "timeout", "exit"))
        s.set_defaults(fn=fn)
    s = sub.add_parser("finish", help="a worker's report: the handoff (stdin) with --status, or --gate pass|fail")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--status", choices=("done", "blocked"))
    s.add_argument("--gate", choices=("pass", "fail"))
    s.set_defaults(fn=cmd_finish)
    s = sub.add_parser("answer", help="send the person's answer (stdin) to a blocked task's agent; it runs again")
    s.add_argument("file")
    s.add_argument("id")
    s.set_defaults(fn=cmd_answer)
    s = sub.add_parser("end", help="end an agent: close its tab or pane, kill, wait, remove")
    s.add_argument("term")
    s.add_argument("--tab")
    s.add_argument("--pane")
    s.set_defaults(fn=cmd_end)
    return p


def main(argv=None):
    p = parser()
    try:
        a = p.parse_args(argv)
    except SystemExit as e:
        return 1 if e.code else 0
    if not getattr(a, "fn", None):
        p.print_usage(sys.stderr)
        return 1
    try:
        cfg = kitconfig.Config()
        return a.fn(a, cfg)
    except Event as e:
        out(e.obj)
        return e.code
    except kitconfig.ConfigError as e:
        print("hsk: config: %s" % e, file=sys.stderr)
        return 2
    except (Fail, tasks.Usage, ValueError) as e:
        print("hsk: %s" % e, file=sys.stderr)
        return 1
    except tasks.Refused as e:
        print("hsk: git refused: %s" % e, file=sys.stderr)
        return 4
    except hcio.HcError as e:
        print("hsk: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
