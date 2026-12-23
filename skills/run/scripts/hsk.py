#!/usr/bin/env python3
"""hsk: the kit's mechanics as commands, so no model follows a recipe or reads the config.

Every command reads the config itself (kitconfig.py), prints one line of compact JSON (or, where
it says so, text for a person) and exits non-zero with a one-line reason on stderr. tasks.py stays
the only reader and writer of the tasks file; hsk imports it. Standard library only, Python 3.9+.

    hsk argv --role <role> --run <key> [...]        the full argv of an agent the kit starts; registers it
    hsk cost <key> [--freeze [--phase p]] [--text]  what a run cost, by role
    hsk cost --session [<id>] [--text]              what one coordinator session drove, across runs
    hsk link <short-name> <prefix>                  tie a draft's short name to its spec prefix
    hsk coordinator [--effort <level>]              the shell line that starts the person's lean coordinator
    hsk mod install                                 link the control-room mod into the Herdr app
    hsk mod sync                                    the same, silently and only where the app is (a hook)
    hsk stop <tasks-file> [T<n>]                    stop the run, or one task's agent
    hsk escalate <tasks-file> T<n>                  end a task's agent and dispatch it one tier up
    hsk review task <tasks-file> T<n> [--with <id>]  a fresh code reviewer on one task, waited for
    hsk review close <tasks-file> T<n> <k>          mark that review as read
    hsk diff <tasks-file> T<n>                      what one task changed; read-only
    hsk diff <tasks-file> T<n> --files              every file it, or its PR, changes, with line counts
    hsk diff <tasks-file> T<n> --path <p> --base <sha> --head <sha>  the patch of one of those files
    hsk long -- <cmd>                               run a slow command detached; call again while it says running
    hsk long --stop                                 end this agent's jobs and drop results never handed over
    hsk watch <tasks-file> [--once]                 poll waiting PRs (no tokens) until an event needs the coordinator
    hsk pr-rule <tasks-file> T<n>                   run the pr.md rule once, in a fresh agent, on a green PR
    hsk fix <tasks-file> T<n> [--yes] [--note <text> | --request <text>]  one fix or person-requested change round on a PR
    hsk merge <tasks-file> T<n> [--yes]             re-check a ready PR on the forge, then merge or enqueue it
    hsk tick <tasks-file>                           one step of the run (inside Herdr or from cron), then exit
    hsk drive <tasks-file> [--interval SECONDS]     step the run until the person is needed, it is finished or paused
    hsk report <tasks-file>                         the whole run as one JSON line; read-only (report.py)
    hsk runs                                        every known run as one JSON line; read-only

Exit codes: 0 ok, 1 usage or a refused step, 2 bad config, 3 the agent or gate failed (see output).
"""

import argparse
import contextlib
import datetime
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
import tempfile
import time
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "..", "..", "review", "scripts"))

import adapters  # noqa: E402
import criteria  # noqa: E402
import hcio  # noqa: E402
import kitconfig  # noqa: E402
import ledger  # noqa: E402
import report  # noqa: E402
import tasks  # noqa: E402
import watch  # noqa: E402

# One copy of this module, whether run as a script or imported: driver.py imports it as `hsk`.
sys.modules.setdefault("hsk", sys.modules[__name__])
import driver  # noqa: E402

KIT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
HSK = os.path.abspath(__file__)
TASKS_PY = os.path.join(HERE, "tasks.py")
MOD = "herdr-spec-kit-control-room"
REVIEW_ROLES = ("spec-review", "plan-review", "code-review")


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

def kit_env(role, key, drafts=None, cfg=None, extra=None, program="claude"):
    """The variables every agent the kit starts carries, so its own hsk calls know their run."""
    env = ["HSK_RUN=%s" % key, "HSK_ROLE=%s" % role, "HSK=%s" % HSK]
    if cfg is not None:
        # The parsed config, so hsk inside the agent needs no TOML reader (Python 3.9, 3.10).
        env.append("%s=%s" % (kitconfig.ENV_JSON, json.dumps(cfg.data, separators=(",", ":"), sort_keys=True)))
    env += ["%s=%s" % kv for kv in sorted((extra or {}).items())]
    # An agent started by the hc core may lack hc and claude on its PATH (probe 2): pass ours. The
    # state and Claude folders too, so its busy marker, registrations and transcripts land where this
    # coordinator reads them.
    for var in ("PATH", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR"):
        if os.environ.get(var):
            env.append("%s=%s" % (var, os.environ[var]))
    cs = ledger.coordinator_session()
    if cs:
        env.append("HSK_COORDINATOR_SESSION=%s" % cs)
    if drafts:
        env.append("HSK_DRAFTS=%s" % os.path.abspath(drafts))
    if program == "claude":
        # Always set, so a run behaves the same on a subscription (default 1h) and an API key (default
        # 5m): 1h for roles that wait on the person or a review round, 5m for the rest ([cache]).
        env.append("CLAUDE_CODE_PROMPT_CACHE_TTL=%s" % (cfg or kitconfig.Config({})).cache_ttl(role))
    return env


def base_argv(cfg, role, model=None, effort=None, round_=None):
    """(argv before the kit's additions, effort to apply, label)."""
    if role in ("spec", "idea", "planner", "triage"):
        m, e = cfg.role_model(role)
        argv = cfg.planner_argv() if role == "planner" else None
        if argv:
            # Another CLI: its argv names the model; a --model given here replaces that one.
            return adapters.with_model(argv, model), effort or e, None
        return ["claude", "--model", model or m], effort or e, None
    if role == "worker":
        argv = cfg.worker_argv()
        if argv:
            return argv, None, None
        if not model:
            raise Fail("a worker needs --model (the tier's model)")
        return ["claude", "--model", model], effort, None
    if role == "spec-review":
        import reviewers
        cfg.preset()  # refuses an unknown `cost`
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


def allow_kb(cfg, argv, create=True):
    """Let the planner write draft check cards: the KB is outside its folder. --add-dir takes every value
    up to the next option, so it goes right after the program, never last where it would take the prompt."""
    try:
        kb = os.path.abspath(tasks.profiles.kb_dir(cfg.data))
        if create:
            os.makedirs(os.path.join(kb, "checks"), exist_ok=True)
    except (tasks.profiles.Error, OSError) as e:
        raise kitconfig.ConfigError("[kb] dir: %s" % e)
    at = adapters.program_index(argv) + 1
    argv[at:at] = ["--add-dir", kb]


def make_argv(cfg, role, key, prompt, model=None, effort=None, round_=None, task=None, drafts=None,
              settings=None, session=None, register=True, env_extra=None, resume=None, code_mode=False, dry_run=False):
    """Build an agent's argv and register its session. Returns a dict with argv, session, program."""
    base, eff, label = base_argv(cfg, role, model, effort, round_)
    prog = adapters.program_of(base)
    ad = adapters.adapter(prog)
    if resume:
        session = resume
    if ad["session_id"] and not session:
        session = str(uuid.uuid4())
    if not ad["session_id"]:
        session = None
    extra = cfg.get("workers", "extra_args") if role == "worker" and prog == "claude" else []
    if not isinstance(extra, list) or not all(isinstance(a, str) for a in extra):
        raise kitconfig.ConfigError("[workers] extra_args must be a list of strings")
    if "--disable-slash-commands" in extra:
        raise kitconfig.ConfigError("[workers] extra_args: --disable-slash-commands breaks /clear and /effort")
    if any(a == "--tools" or a.startswith("--tools=") for a in extra):
        raise kitconfig.ConfigError("[workers] extra_args: set the tool list with [lean.worker] tools")
    if prog != "claude":
        code_mode = False
    if session:
        # The agent's busy marker key: its start session, which the coordinator keeps with the task or
        # in the dispatch file (hcio.busy_path).
        env_extra = dict(env_extra or {}, HSK_BUSY=session)
    try:
        # A resume gets the same lean flags as the start, --tools included: the list depends only on the
        # role and the config, so the cached prefix still matches.
        argv, info = adapters.build(base, role, prompt, session=session, effort=eff, resume=resume,
                                    lean=cfg.lean(role) if ad["lean"] else None,
                                    env=kit_env(role, key, drafts, cfg, env_extra, prog), settings=settings,
                                    extra_args=extra, code_mode=code_mode)
    except adapters.AdapterError as e:
        raise kitconfig.ConfigError(str(e))
    if role == "planner" and prog == "claude":
        allow_kb(cfg, argv, create=not dry_run)
    model_used = info.get("model")
    if register and not resume:
        ledger.open_window(key)
        ledger.register(key, role, session, program=prog, model=model_used, effort=eff, task=task,
                        round=round_, label=label, code_mode=True if info.get("code_mode") else None)
    return {"argv": argv, "session": session, "program": prog, "model": model_used, "effort": eff,
            "label": label or prog, "billed_by": info["billed_by"], "code_mode": bool(info.get("code_mode"))}


def cmd_argv(a, cfg):
    prompt = read_text(a.prompt_file).strip() if a.prompt_file else a.prompt
    if not prompt:
        raise Fail("give --prompt or --prompt-file")
    settings = json.loads(a.settings) if a.settings else None
    if a.code_mode and a.role != "worker":
        raise Fail("--code-mode is for workers only")
    r = make_argv(cfg, a.role, a.run, prompt, model=a.model, effort=a.effort, round_=a.round, task=a.task,
                  drafts=a.drafts, settings=settings, session=a.session, code_mode=a.code_mode)
    if a.print == "argv":
        print(json.dumps(r["argv"]))
    elif a.print == "sh":
        print(" ".join(shlex.quote(x) for x in r["argv"]))
    else:
        out(r)
    return 0


def coordinator_argv(cfg, effort=None, prompt=None):
    """The argv of the person's coordinator session: [coordinator] model and effort (else the haiku
    tier's model and low; `effort` beats both) and the
    coordinator's lean start ([lean.coordinator] overrides it), built by the agents' own code so the
    two cannot drift. Never --disable-slash-commands: the person types the kit's skills there.
    With `prompt`, its first message, the argv is one to run as it is (the control room does)."""
    lean = cfg.lean(kitconfig.COORDINATOR)
    model, configured = cfg.role_model(kitconfig.COORDINATOR)
    effort = effort or configured
    base = ["claude", "--model", model or cfg.tier_model("haiku")]
    try:
        argv, _ = adapters.build(base, kitconfig.COORDINATOR, prompt, effort=effort, lean=lean,
                                 # It waits on agents for long stretches: an hour on every login.
                                 env=["CLAUDE_CODE_PROMPT_CACHE_TTL=1h"])
    except adapters.AdapterError as e:
        raise kitconfig.ConfigError(str(e))
    if prompt:
        return argv
    # For the person to type: the bare program name, and no leading `env`.
    argv = ["claude" if x == adapters.claude_path() else x for x in argv]
    return argv[1:] if argv[0] == "env" else argv


# ---------------------------------------------------------------- mod

def mod_paths():
    """(Herdr's home, the control room's link in it, the folder of this kit it should point at)."""
    home = os.path.expanduser("~/.config/herdr-app")
    return home, os.path.join(home, "mods", MOD), os.path.join(KIT, "mods", MOD)


def install_mod():
    """Link the control room into Herdr and tell it where python3 and hsk.py are; True when
    either changed. A real file or folder at the link path is the person's: refused, untouched."""
    home, link, target = mod_paths()
    linked = os.path.islink(link)
    if not linked and os.path.lexists(link):
        raise Fail("%s is not a symlink; move it away, then run hsk mod install again" % link)
    changed = not linked or os.readlink(link) != target
    if changed:
        os.makedirs(os.path.dirname(link), exist_ok=True)
        # Made beside it and renamed over it, so two sessions starting at once cannot collide.
        tmp = "%s.%d" % (link, os.getpid())
        os.symlink(target, tmp)
        os.replace(tmp, link)
    kit_json = os.path.join(home, "data", MOD, "kit.json")
    text = json.dumps({"python": sys.executable, "hsk": HSK}, separators=(",", ":"))
    try:
        with open(kit_json, encoding="utf-8") as f:
            old = f.read()
    except (OSError, ValueError):
        old = None
    if old != text:
        write_text(kit_json, text)
        changed = True
    return changed


def cmd_mod_install(a, cfg):
    _, link, target = mod_paths()
    try:
        changed = install_mod()
    except OSError as e:
        raise Fail("cannot install the mod: %s" % e)
    out({"ok": True, "changed": changed, "link": link, "target": target})
    return 0


def cmd_mod_sync(a, cfg):
    """Install or update the control room where the Herdr app is, for the plugin's session-start hook:
    silent, idempotent and never a failure. A machine without the app is left alone."""
    if os.path.isdir(mod_paths()[0]):
        try:
            install_mod()
        except (Fail, OSError):
            pass
    return 0


def repoint_mod():
    """Point an existing control-room link at this kit (an update moves the plugin's folder).
    Silent, never creates a missing link, and never fails its caller."""
    _, link, target = mod_paths()
    try:
        if os.path.islink(link) and os.readlink(link) != target:
            install_mod()
    except OSError:
        pass


def cmd_coordinator(a, cfg):
    if a.prompt:
        out({"argv": coordinator_argv(cfg, a.effort, a.prompt)})
        return 0
    repoint_mod()
    print(" ".join(shlex.quote(x) for x in coordinator_argv(cfg, a.effort)))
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
    code, data = call_tasks(tasks.cmd_set, tf, tid, ["%s=%s" % (k, "" if v is None else v) for k, v in kv.items()])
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


def agent_name(what, tf):
    """The hc name of a task's agent. A task ID is only unique in its own plan, so the name carries the
    plan's too. `what` leads, so it survives the 32-character limit; a cut name ends in a hash of the
    plan, so long plan names with the same start still differ."""
    key = run_key(tf)
    name = hcio.norm_name("%s-%s" % (what, key))
    if len(what) + 1 + len(key) <= 32:
        return name
    return "%s-%s" % (name[:27].rstrip("-."), hashlib.sha256(key.encode()).hexdigest()[:4])


def state_file(tf, t):
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.wait.json" % t.id)


def watch_file(tf, t):
    """The PR watcher's sidecar: its stage, fix rounds and the board's summary."""
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.watch.json" % t.id)


def save_wait(tf, t, **kv):
    path = state_file(tf, t)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    write_text(path, json.dumps(kv))


def read_wait(tf, t):
    return tasks.read_json(state_file(tf, t)) or {}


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


def report_marker(tf, t):
    """Written by a successful `hsk finish --status`, never by the worker's own file writes."""
    return os.path.join(os.path.dirname(tf.handoff_path(t)), ".%s.report" % t.id)


def submit_marker(path):
    """Written by `hsk submit` after the file it names is complete."""
    path = os.path.abspath(path)
    return os.path.join(os.path.dirname(path), ".%s.ok" % os.path.basename(path))


def marker_since(path, since_ts):
    """The marker's JSON when it was written after since_ts (a time.time() value), else None."""
    m = tasks.read_json(path)
    if not m or not isinstance(m.get("ts"), (int, float)):
        return None
    return m if since_ts is None or m["ts"] >= since_ts else None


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

def owner():
    """Who drives the run's agents: this terminal, or `tick` outside Herdr (hsk tick from cron or a timer)."""
    return hcio.me(optional=True) or "tick"


def run_label(tf):
    """The label an agent started outside Herdr carries in place of a parent."""
    return "hsk.run=%s" % run_key(tf)


def worker_message(tf, t, o, branch, handover=False, context=None):
    """The worker's start message. It works from the brief; the spec, plan and tasks paths are a labelled
    fallback."""
    rules = tasks.ask_rules(o["repo_abs"]) if o["repo_abs"] else []
    parts = ["Follow %s/skills/build/SKILL.md." % KIT,
             ("Next task: read %s and do exactly what it says. Same branch." if handover
              else "Read %s and do exactly what it says. Branch: " + (branch or "none") + ".") % o["brief"],
             "Task: %s. Spec: %s. Plan: %s. Tasks: %s. Coordinator: %s." % (
                 t.id, o["spec"] or "none", o["plan"] or "none", o["tasks"], owner()),
             "Work from the brief; read the spec, plan or tasks only if it leaves the intent open."]
    if rules:
        parts.append("Avoid commands matching: %s." % ", ".join(rules))
    if context:
        parts.append(context)
    return " ".join(parts)


def worker_settings(advisor):
    settings = statusline_settings()
    if advisor:
        settings["advisorModel"] = advisor
    return settings


def work_cwd(tf, o):
    return o.get("worktree") or o.get("repo_abs") or tf.dir


def branch_note(tf, t, kept=True):
    """Where the worktree (or repo) is left while an agent or PR is active."""
    o = tf.obj(t)
    wt = o.get("worktree")
    note = {"branch": o.get("branch"), "repo": o.get("repo_abs"),
            "restore": "python3 %s restore %s %s" % (TASKS_PY, o["tasks"], t.id)}
    if wt:
        note["worktree"] = wt
    if kept and o.get("branch") and (wt or o.get("repo_abs")):
        if wt:
            note["say"] = "Worktree %s is on branch %s; `tasks restore` removes it." % (wt, o["branch"])
        else:
            note["say"] = ("%s is on branch %s while the agent is kept; `tasks restore` takes it back."
                           % (o["repo_abs"], o["branch"]))
    return note


def restore(path, tid):
    """Put the repo back on the branch it was on: no agent of this task is left running."""
    try:
        code, rr = call_tasks(tasks.cmd_restore, tasks.TasksFile(path), tid)
    except tasks.Refused as e:
        return {"restored": False, "why": str(e)}
    return {"restored": rr.get("restored")}


def blocked(path, tid, why, kept=True, **extra):
    tset(path, tid, status="blocked")
    tf, t = load(path, tid)
    ev = dict({"event": "blocked", "task": tid, "why": why}, **extra)
    if kept:
        ev.update(branch_note(tf, t))
    else:
        ev.update(restore(path, tid))
    # On one line, since the board prints it: the reason first, then where the branch is left.
    ev["say"] = " ".join(("%s is blocked: %s %s" % (tid, why, ev.get("say") or "")).split())
    return ev


CODE_MODE_SAY = ("Code Mode is set in the kit's config but not accepted in Claude Code yet, so workers run without "
                 "it. To turn it on, run `CLAUDE_CODE_EXPERIMENTAL_CODE_MODE=1 claude` once, pick \"Yes, turn on "
                 "Code Mode\" and exit.")


def code_mode_for(cfg, o, model):
    """(on, why) for a fresh worker of task o on `model`: [workers] code_mode and the task's `code`
    segment decide whether it is wanted; it is then on only if the person has accepted Code Mode in
    Claude Code (else its opt-in dialog would hold the worker, unseen by hc) and the model can run it.
    why is None when Code Mode is not wanted, else a short reason when it is wanted but off."""
    w_argv = cfg.worker_argv()
    if w_argv and adapters.program_of(w_argv) != "claude":
        return False, None
    setting = cfg.code_mode()
    task = o.get("code")
    wanted = (setting is True and task != "off") or (setting == "task" and task == "on")
    if not wanted:
        return False, None
    if not kitconfig.code_mode_accepted():
        return False, "not accepted"
    if not adapters.code_mode_model(model):
        return False, "model %s cannot run Code Mode" % model
    return True, None


def session_code_mode(key, session):
    """Whether a worker session runs Code Mode, from the ledger: its start, then any banner update
    (following `/clear` chains when `session` came from a cleared transcript). None when unknown."""
    if not session:
        return None
    recs = ledger.records(key)

    def lookup(sid):
        found = None
        for r in recs:
            if r.get("session") == sid and "code_mode" in r:
                found = r["code_mode"] is True
            elif r.get("session") == sid and not r.get("update") and found is None:
                found = False
        return found

    found = lookup(session)
    if found is not None:
        return found
    for r in recs:
        root = r.get("session")
        if root and not r.get("update") and session in tasks.session_chain(root):
            return lookup(root)
    return None


def check_code_mode(key, session, term):
    """Read a Code Mode worker's start banner and record what it says. Returns "on", the banner line
    when it started without Code Mode, or "unconfirmed" when no banner line was seen."""
    b = hcio.code_mode_banner(term)
    if b == "on":
        return "on"
    if b is None:
        return "unconfirmed"
    ledger.update(key, session, code_mode=False, code_mode_off=b[1])
    return b[1]


def launch(path, tf, t, o, cfg, tier, effort, advisor, message, resume=None, code_mode=None):
    """Start a worker (fresh, or resuming a session at a new effort). A fresh start that does not take
    is retried once, then blocks. Returns ("ok", term, session, start, res, info) or ("event", dict);
    a resume that does not take returns ("no-start", res) for the caller to fall back.

    code_mode None: decided by code_mode_for (a resume passes the resumed session's own). info then
    carries "code_mode": on / the banner line it fell back with / unconfirmed, and "code_mode_why"."""
    key = run_key(tf)
    res = None
    why = None
    if code_mode is None:
        code_mode, why = code_mode_for(cfg, o, cfg.tier_model(tier))
    cwd = work_cwd(tf, o)
    for attempt in ((1,) if resume else (1, 2)):
        start, start_ts = stamp(), time.time()
        r = make_argv(cfg, "worker", key, message, model=cfg.tier_model(tier), effort=effort, task=t.id,
                      settings=worker_settings(advisor), resume=resume, code_mode=code_mode)
        s = hcio.start(r["argv"], agent_name("t%d" % t.n, tf), cwd, mode="hc", notify=False,
                       keep=True, outlive=True, label=run_label(tf))
        term = s["term"]
        if r["session"]:
            ledger.update(key, r["session"], term=term)
        res, info = hcio.confirm_start(term)
        if res == "dialog" and "trust" in (info.get("msg") or "").lower():
            hcio.end(term)
            if not resume and r["session"]:
                ledger.update(key, r["session"], failed=True)
            tset(path, t.id, status="blocked", owner="", term="", started="")
            ev = {"event": "trust", "folder": cwd,
                  "say": "Trust this folder once: cd %s && claude, accept the prompt, exit." % cwd}
            if not o.get("worktree"):
                ev.update(restore(path, t.id))
            return ("event", ev)
        if res in ("started", "dialog"):
            info = dict(info or {})
            if code_mode and res == "started":
                info["code_mode"] = check_code_mode(key, r["session"], term)
            elif why:
                info["code_mode"], info["code_mode_why"] = "off", why
            return ("ok", term, r["session"], start, start_ts, res, info)
        hcio.end(term)
        if resume:
            return ("no-start", res)
        if r["session"]:
            ledger.update(key, r["session"], failed=True)
    tset(path, t.id, term="", owner="")
    if o.get("pr") and o.get("worktree"):
        tset(path, t.id, status="blocked")
        return ("event", {"event": "blocked", "task": t.id, "why": "the agent did not start twice (%s)" % res,
                          "restored": None, "worktree": o["worktree"]})
    return ("event", blocked(path, t.id, "the agent did not start twice (%s)" % res, kept=False))


def started_event(term, token, branch, session, res, info, event_="started", **extra):
    ev = dict({"event": event_, "term": term, "attempt": token, "branch": branch, "session": session}, **extra)
    cm, why = (info or {}).get("code_mode"), (info or {}).get("code_mode_why")
    if cm and cm not in ("on", "off", "unconfirmed"):
        cm, why = "off", cm  # the banner line it started without Code Mode with
    if cm:
        ev["code_mode"] = cm
        if why:
            ev["code_mode_why"] = why
        if why == "not accepted":
            ev["say"] = CODE_MODE_SAY
    if res == "dialog":
        ev.update(event="dialog", kind=info.get("kind"), msg=info.get("msg"), screen=hcio.screen(term))
    return ev


CARRY_MAX_PCT = kitconfig.DEFAULTS["workers"]["carry_max_pct"]
HAIKU_CARRY_MAX_TOKENS = kitconfig.DEFAULTS["workers"]["carry_max_tokens"]


def latest_session_state(session):
    """The status-line record of the latest session in `session`'s `/clear` chain, or None."""
    if not session:
        return None
    latest = tasks.session_chain(session)[-1]
    state = os.path.dirname(tasks.ledger_path())
    return tasks.read_json(os.path.join(state, "sessions", latest + ".json"))


def last_request(session):
    """When the latest session in `session`'s `/clear` chain last sent a request, or None: no transcript,
    or no request in it. Subagent transcripts have caches of their own."""
    if not session:
        return None
    path = tasks.find_transcript(tasks.session_chain(session)[-1])
    if not path:
        return None
    return max((sent for _, _, _, sent in ledger.file_requests(path) if sent), default=None)


def cold_cache(last, cfg=None, now=None):
    """Why the worker's prompt cache is cold at `now`, `last` being its last request; None while it is
    warm, or when `last` is unknown."""
    if last is None:
        return None
    ttl = cfg.cache_ttl("worker") if cfg is not None else kitconfig.DEFAULTS["cache"]["worker"]
    limit = {"5m": 5, "1h": 60}[ttl]
    idle = ((now or datetime.datetime.now(datetime.timezone.utc)) - last).total_seconds()
    if idle <= limit * 60:
        return None
    return "cache cold: idle %dm > %dm" % (idle // 60, limit)


def should_carry(o, tier, session, cfg=None):
    """(carry, why_cleared) for the next task in a worker group. Context carries over by default while
    the worker's prompt cache is warm and below [workers] carry_max_pct (and carry_max_tokens on Haiku);
    `clear` forces a fresh context and `carry` forces carry-over."""
    max_pct, max_tokens = cfg.carry_limits() if cfg is not None else (CARRY_MAX_PCT, HAIKU_CARRY_MAX_TOKENS)
    if o.get("clear"):
        return False, "clear flag"
    if o.get("carry"):
        return True, None
    cold = cold_cache(last_request(session), cfg)
    if cold:
        return False, cold
    rec = latest_session_state(session)
    if not rec:
        return True, None
    is_haiku = tier == "haiku" or "haiku" in (rec.get("model") or "").lower()
    tok = rec.get("context_tokens")
    if is_haiku and isinstance(tok, (int, float)) and not isinstance(tok, bool) and tok >= max_tokens:
        if max_tokens >= 1000:
            return False, "context %dk >= %dk" % (round(tok / 1000), max_tokens // 1000)
        return False, "context %d >= %d" % (round(tok), max_tokens)
    pct = rec.get("context_pct")
    if isinstance(pct, (int, float)) and not isinstance(pct, bool) and pct >= max_pct:
        return False, "context %d%% >= %d%%" % (round(pct), max_pct)
    return True, None


def log_dispatching(tf, t, escalate):
    """Record the task's `needs` edges and whether each was met, before anything starts."""
    needs = [{"id": nid, "edge": kind, "met": nid in tf.by_id and tasks.edge_met(tf, nid, kind)}
             for nid, kind in t.needs()]
    record = {"event": "dispatching", "task": t.id, "by": "dispatch", "needs": needs}
    if escalate:
        record["escalate"] = True
    watch.log_event(run_key(tf), record)


def log_task(tf, event, tid, by, **fields):
    """One line for the control room's trail and ticker. It has no `step` key: that is the tick's record."""
    watch.log_event(run_key(tf), dict({"event": event, "task": tid, "by": by}, **fields))


def log_attempt(path, tid, token, event="dispatched", by="dispatch", **fields):
    """An attempt began: call after its token is on the task line, so `attempt` is its number."""
    tf, t = load(path, tid)
    tier, _, effort = token.partition(":")
    log_task(tf, event, tid, by, tier=tier, effort=effort or None, attempt=len(tokens(t)), **fields)


def dispatch(path, tid, cfg, escalate=False, context=None):
    """Start a task's attempt: a hand-over to the group's live agent (or a warm --resume when effort
    changes while carrying context), else a fresh agent. No /effort is ever sent: it saves the level as
    the person's default (V1, probe 1)."""
    cfg.carry_limits()
    tf, t = load(path, tid)
    ledger.record_run(tf)
    log_dispatching(tf, t, escalate)
    o = tf.obj(t)
    with open(o["brief"], encoding="utf-8") as f:
        base = brief_base(f.read())
    try:
        code, br = call_tasks(tasks.cmd_branch, tf, tid, "" if base in (None, "none") else base)
    except tasks.Refused as e:
        tset(path, tid, status="blocked")
        return {"event": "blocked", "task": tid, "why": "git refused the branch: %s" % e}
    branch = br.get("branch")
    o = tf.obj(t)
    ledger.open_window(run_key(tf))
    me = owner()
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
        prev = [x for x in tf.group(t) if x.index < t.index and x.get("term") == wt]
        prev_task = prev[-1] if prev else None
        prev_session = prev_task.get("session") if prev_task else None
        last = tokens(prev_task)[-1] if prev_task and tokens(prev_task) else ("", "", "")
        live_cm = session_code_mode(run_key(tf), prev_session) if prev_session else None
        same_cm = bool(live_cm) == code_mode_for(cfg, o, cfg.tier_model(last[0] or tier))[0]
        carry, clear_why = should_carry(o, last[0] or tier, prev_session, cfg)
        if o["worker_owner"] == me and same_cm:
            if (effort or "") == (last[2] or ""):
                ev = handover(path, tf, t, o, wt, effort, branch, prev_task, last, carry=carry,
                              clear_why=clear_why)
                if ev:
                    return ev
            elif carry and prev_session and tasks.find_transcript(prev_session):
                latest = tasks.session_chain(prev_session)[-1]
                hcio.end(wt)
                wt = None
                # The live agent's tier, which an escalation may have raised above the task's own.
                r = launch(path, tf, t, o, cfg, last[0] or tier, effort, advisor,
                           worker_message(tf, t, o, branch, handover=True, context=context),
                           resume=latest, code_mode=bool(live_cm))
                if r[0] == "event":
                    return r[1]
                if r[0] == "ok":
                    _, term, session, start, start_ts, res, info = r
                    token = (last[0] or tier) + (":" + effort if effort else "")
                    tset(path, tid, status="running", attempts="+" + token, owner=me, term=term, tab="",
                         started=start, session=session, triage="")
                    log_attempt(path, tid, token)
                    save_wait(tf, t, kind="report", turn=0, since_ts=start_ts)
                    return started_event(term, token, branch, session, res, info, handover=True,
                                         cleared=False, resumed=latest)
        # Another coordinator's agent, a different effort without carry (or without a transcript to
        # resume), a Code Mode change, or a hand-over that did not take: end it and start fresh.
        if wt:
            hcio.end(wt)
    r = launch(path, tf, t, o, cfg, tier, effort, advisor, worker_message(tf, t, o, branch, context=context))
    if r[0] == "event":
        return r[1]
    _, term, session, start, start_ts, res, info = r
    token = tier + (":" + effort if effort else "")
    tset(path, tid, status="running", attempts="+" + token, owner=me, term=term, tab="", started=start,
         session=session, triage="")
    log_attempt(path, tid, token)
    save_wait(tf, t, kind="report", turn=0, since_ts=start_ts)
    return started_event(term, token, branch, session, res, info)


def handover(path, tf, t, o, term, effort, branch, prev, last, carry=True, clear_why=None):
    """The next task of a group on its live agent, at the same effort: keeps warm context by default, or
    sends /clear when `carry` is False (explicit `clear` or context above threshold), then the Next task
    message. Returns None when the agent did not take it (the caller starts fresh)."""
    tier = last[0] or o["worker_tier"]
    start, start_ts = stamp(), time.time()
    if not carry:
        hcio.send(term, "/clear", raw=True)
        settle_slash(term)
    turn = hcio.send(term, worker_message(tf, t, o, branch, handover=True))
    res, info = hcio.confirm_start(term, since_turn=turn)
    if res not in ("started", "dialog"):
        return None
    token = tier + (":" + effort if effort else "")
    tset(path, t.id, status="running", attempts="+" + token, owner=owner(), term=term, tab="", started=start,
         session=(prev.get("session") if prev else "") or "", triage="")
    log_attempt(path, t.id, token, event="handover", by="dispatch", cleared=not carry)
    save_wait(tf, t, kind="report", turn=turn, since_ts=start_ts)
    extra = {"handover": True, "cleared": not carry}
    if not carry and clear_why:
        extra["clear_why"] = clear_why
    return started_event(term, token, branch, (prev.get("session") if prev else None), res, info, **extra)


def cmd_dispatch(a, cfg):
    out(dispatch(a.file, a.id, cfg))
    return 0


# ---------------------------------------------------------------- run: wait

def report_nudge(tasks_file, tid):
    return ("No report received. Write your handoff and run python3 \"$HSK\" finish %s %s --status done|blocked "
            "< <handoff file>, then end your turn." % (tasks_file, tid))


def cmd_wait(a, cfg):
    tf, t = load(a.file, a.id)
    o = tf.obj(t)
    term = o["term"]
    if not term:
        raise Fail("%s has no running agent (no term)" % a.id)
    w = read_wait(tf, t)
    started = tasks.parse_time(o["started"])
    since_ts = w.get("since_ts") or (started.timestamp() if started else None)
    if w.get("kind") == "gate":
        sent_ts = w.get("since_ts") or time.time()
        deadline = sent_ts + 60 * (cfg.get("gates", "pr", "timeout_minutes") or 120)
        gate_file = os.path.join(os.path.dirname(o["handoff"]), "%s-gate.md" % t.id)

        def report():
            if not marker_since(submit_marker(gate_file), sent_ts):
                return None
            text = read_text(gate_file).strip()
            ok = text.startswith("gate: pass")
            return {"event": "gate_pass" if ok else "gate_fail", "text": text}
        nudge = ("No gate report received. Run python3 \"$HSK\" finish %s %s --gate pass|fail with the reason on "
                 "stdin, then end your turn." % (o["tasks"], t.id))
    else:
        # From the attempt's start, or from the person's answer to a block (hsk answer).
        deadline = (since_ts or time.time()) + 60 * cfg.timeout_minutes()

        def report():
            m = marker_since(report_marker(tf, t), since_ts)
            if not m:
                return None
            if m.get("status") == "blocked":
                return {"event": "blocked", "why": read_text(o["handoff"]).strip()}
            return {"event": "done"}
        nudge = report_nudge(o["tasks"], t.id)
    r = hcio.wait_report(term, deadline, w.get("turn", 0), report, nudge,
                         busy_key=o.get("session"))
    ev = r["event"]
    if ev in ("exited", "silent", "timeout"):
        now = tasks.TasksFile(a.file)
        if now.obj(now.task(a.id))["term"] != term:
            # The person stopped or escalated the task meanwhile: this wait's agent is no longer its.
            out({"event": "stale", "task": a.id})
            return 0
    if ev == "blocked":
        r = blocked(a.file, a.id, r["why"])
    elif ev == "dialog" and r.get("kind") != "permission":
        tset(a.file, a.id, status="blocked")
        r.update(branch_note(tf, t))
    elif ev in ("exited", "silent", "timeout") and driver.fixing(tf, t):
        # A fix round on a pushed PR: never the pre-push ladder.
        r = driver.fix_failed(a.file, a.id, ev, {"exited": "exit", "silent": "fail", "timeout": "timeout"}[ev])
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
        res["ended"] = o["term"]
        if not o.get("pr") and (o.get("gate") or {}).get("kind") != "pr":
            code, rr = call_tasks(tasks.cmd_restore, tf, tid)
            res["restored"] = rr.get("restored")
        else:
            res["restored"] = None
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
        g = gate or {}
        msg = ("Follow %s/skills/build/SKILL.md. gate: fail. %s exited %s. Output: %s (full log: %s). %s Fix it on the "
               "same branch, update the handoff and the criteria results, then report again with python3 \"$HSK\" finish %s %s "
               "--status done --criteria <results file> < <handoff file>." % (
                   KIT, (o["gate"] or {}).get("cmd") or "The gate", g.get("exit", "?"), g.get("tail") or g.get("log"),
                   g.get("log"), DEBUG_PROTOCOL, o["tasks"], tid))
        session = t.get("session")
        if not session or not tasks.find_transcript(session):
            # Nothing to resume: same agent, same effort.
            start, start_ts = stamp(), time.time()
            turn = hcio.send(o["term"], msg)
            token = "%s:%s" % (tier, cur) if eff else tier
            tset(path, tid, attempts="+" + token, started=start, triage="")
            log_attempt(path, tid, token)
            save_wait(tf, t, kind="report", turn=turn, since_ts=start_ts)
            return {"event": "retry", "task": tid, "attempt": token, "note": "effort raise skipped (no session)"}
        # Step 2 keeps the context and raises effort: end the agent and resume its latest session (the
        # /clear chain's last) with --effort (probe 8). Never /effort: it rewrites settings.json.
        latest = tasks.session_chain(session)[-1]
        hcio.end(o["term"])
        advisor = o.get("attempt_advisor") or o["advisor"]
        # The resume runs with the start's Code Mode choice: resumed without it, a Code Mode session moves
        # to the ordinary tools for good (spike probe 6). Unknown to the ledger: decided afresh.
        cm = session_code_mode(run_key(tf), session)
        r = launch(path, tf, t, o, cfg, tier, nxt, advisor, msg, resume=latest, code_mode=cm)
        extra = {"resumed": latest}
        if r[0] == "no-start":
            # The resume did not take (say "no conversation found"): once, a fresh agent at the old
            # effort with the same message; its own failed starts then block.
            extra = {"note": "resume did not start (%s): a fresh agent at %s" % (r[1], cur)}
            nxt = cur
            r = launch(path, tf, t, o, cfg, tier, cur, advisor, msg)
        if r[0] == "event":
            return r[1]
        _, term, new_session, start, start_ts, res, info = r
        token = "%s:%s" % (tier, nxt)
        # The session the agent now runs (and keys its busy marker on).
        tset(path, tid, attempts="+" + token, term=term, owner=owner(), started=start, session=new_session,
             triage="")
        log_attempt(path, tid, token)
        # A new terminal: its turn count starts at 0, so 0 is the baseline.
        save_wait(tf, t, kind="report", turn=0, since_ts=start_ts)
        return started_event(term, token, o["branch"], new_session, res, info, event_="retry", **extra)
    return triage(path, tid, cfg, result, gate)


def triage(path, tid, cfg, result, gate=None):
    tf, t = load(path, tid)
    o = tf.obj(t)
    tk = tokens(t)
    kept = hcio.alive(o["term"])
    if len(tk) >= 3 or escalated(t):
        cost(path, tid, result)
        return blocked(path, tid, "failed again after %s; step 5 of the ladder" % ">".join("".join(x) for x in tk),
                       kept=kept)
    handoffs = os.path.dirname(o["handoff"])
    log = os.path.join(handoffs, "%s-gate.log" % tid)
    tail = os.path.join(handoffs, "%s-gate.tail.log" % tid)
    out_path = os.path.join(handoffs, "%s-triage.md" % tid)
    for f in (out_path, submit_marker(out_path)):
        if os.path.exists(f):
            os.unlink(f)
    cwd = work_cwd(tf, o)
    prompt = ("Follow %s/skills/run/triage.md. Task: %s. Brief: %s. Handoff: %s. Gate log tail: %s. Repo: %s.%s "
              "Write the result with python3 \"$HSK\" submit --out %s, then end your turn." % (
                  KIT, tid, o["brief"], o["handoff"] if o["handoff_exists"] else "none",
                  tail if os.path.exists(tail) else (log if os.path.exists(log) else "none"), cwd,
                  " Worker terminal: %s." % o["term"] if result in ("timeout", "exit") and o["term"] else "",
                  out_path))
    r = make_argv(cfg, "triage", run_key(tf), prompt, task=tid)
    started = hcio.start(r["argv"], agent_name("triage-%s" % tid, tf), cwd, notify=False, keep=True,
                         label=run_label(tf))
    term = started["term"]
    ledger.update(run_key(tf), r["session"], term=term)

    def report():
        if not os.path.exists(submit_marker(out_path)):
            return None
        first = read_text(out_path).strip().splitlines()[:1]
        m = re.match(r"^class:\s*(brief|environment|flaky|capability)\s*$", first[0]) if first else None
        return {"event": "triage", "class": m.group(1) if m else None}
    tr = hcio.wait_report(term, time.time() + 600, 0, report, None)
    hcio.end(term)
    cls = tr.get("class") if tr.get("event") == "triage" else None
    if not cls:
        cost(path, tid, result)
        return blocked(path, tid, "triage gave no valid class (%s)" % tr.get("event"), kept=kept)
    tset(path, tid, triage=cls)
    cost(path, tid, result)
    reason = "\n".join(read_text(out_path).strip().splitlines()[1:]).strip()
    if cls in ("brief", "environment"):
        return blocked(path, tid, reason, kept=kept, triage=out_path, **{"class": cls})
    if cls == "flaky":
        if (o["gate"] or {}).get("kind") != "cmd":
            return blocked(path, tid, "flaky on a non-cmd gate: " + reason, kept=kept, **{"class": cls})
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
        return blocked(path, tid, "capability, and opus is the top tier", kept=hcio.alive(o["term"]),
                       triage=triage_path, **{"class": cls})
    if o["term"]:
        hcio.end(o["term"])
    try:
        code, rs = call_tasks(tasks.cmd_reset, tasks.TasksFile(path), tid)
    except tasks.Refused as e:
        tset(path, tid, term="", owner="", started="")
        return blocked(path, tid, "tasks reset refused: %s" % e, kept=False,
                       next_tier=tasks.TIERS[tasks.TIERS.index(tier) + 1])
    handoffs = os.path.dirname(o["handoff"])
    tail = os.path.join(handoffs, "%s-gate.tail.log" % tid)
    ctx = ["Retry after triage (%s): %s." % (cls, triage_path) if triage_path
           else "Retry one tier up: the person asked for it."]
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
    if res.get("event") in ("started", "dialog"):  # the tier-up attempt began
        log_task(tf, "escalated", tid, "escalate", triage=cls,
                 **{"from": tier, "to": tasks.TIERS[tasks.TIERS.index(tier) + 1]})
    if res.get("event") == "started":
        res["event"] = "escalated"
        res["say"] = " ".join(["%s moved up from %s to %s (%s)." % (tid, tier, res["attempt"], cls)]
                              + ([res["say"]] if res.get("say") else []))
    return res


def cmd_escalate(a, cfg):
    """The person's own tier-up, without triage: end the agent, reset and dispatch one tier up."""
    tf, t = load(a.file, a.id)
    ledger.record_run(tf)
    tk = tokens(t)
    if os.path.exists(driver.pause_path(tf)):
        raise Fail("the run is paused: resume it first")
    if t.get("status") not in ("running", "blocked"):
        raise Fail("%s is %s; only a running or blocked task is escalated" % (a.id, t.get("status") or "pending"))
    if t.get("pr") or driver.fixing(tf, t):
        raise Fail("%s has a PR: it is never reset, so it is not escalated" % a.id)
    if not tk:
        raise Fail("%s never started; retry it instead" % a.id)
    if tk[-1][0] == "opus":
        raise Fail("%s is already on opus, the top tier" % a.id)
    term = t.get("term")
    # Before the agent ends, so that a wait on it sees it is no longer this task's.
    tset(a.file, a.id, status="blocked", term="", owner="", started="")
    if term:
        hcio.end(term)
    driver.inbox_clear(run_key(tf), a.id)
    out(escalate(a.file, a.id, cfg, "asked", None))
    return 0


def cmd_settle(a, cfg):
    ev = settle(a.file, a.id, cfg, a.gate_result, a.timeout)
    if a.gate_result:
        driver.inbox_clear(run_key(tasks.TasksFile(a.file)), a.id)
    out(ev)
    return 0


def settle(path, tid, cfg, gate_result=None, timeout=1800):
    """After a worker reported done: record the PR, run the gate, pass or step down the ladder. Returns the event."""
    tf, t = load(path, tid)
    o = tf.obj(t)
    if driver.fixing(tf, t):
        return driver.settle_fix(path, tid)
    if gate_result:
        log_task(tf, "gate", tid, "settle", result=gate_result)
        return pass_task(path, tid) if gate_result == "pass" else fail_task(path, tid, cfg, "fail")
    if not o["handoff_exists"]:
        raise Fail("no handoff at %s" % o["handoff"])
    text = read_text(o["handoff"])
    if handoff_status(text) != "done":
        raise Fail("the handoff does not say done")
    m = re.search(r"\*\*PR:\*\*\s*(https?://\S+)", text)
    if m:
        tset(path, tid, pr=m.group(1))
    kind = (o["gate"] or {}).get("kind")
    if kind == "cmd":
        code, g = call_tasks(tasks.cmd_gate, tf, tid, timeout)
        log_task(tf, "gate", tid, "settle", result="pass" if g.get("passed") else "fail")
        return pass_task(path, tid) if g.get("passed") else fail_task(path, tid, cfg, "fail", g)
    if kind == "pr":
        pr = m.group(1) if m else o["pr"]
        if not pr:
            tset(path, tid, status="waiting")
            return for_person(tf, t, "no_pr", "the handoff names no PR",
                              "%s's worker reported done, but its handoff names no PR. What should it do?" % tid)
        # The worker ends at the push: no LLM waits on CI. `hsk watch` follows the PR, and the cost
        # line is written when its checks settle, so first-try pass rates stay honest.
        # A linted `gate pr` task is the last of its group, so ending the terminal is safe.
        # Its Herdr worktree stays on disk (reused by `hsk pr-rule` and `hsk fix`) until `merged`.
        hcio.end(o["term"])
        rr = restore(path, tid) if not o.get("worktree") else {"restored": None}
        tset(path, tid, status="waiting")
        wpath = watch_file(tf, t)
        w = tasks.read_json(wpath) or {}
        w.update(stage="checks", head_seen_at=stamp())
        w.setdefault("fix_rounds", 0)
        w.setdefault("extra_fix_rounds", 0)
        write_text(wpath, json.dumps(w))
        res = {"event": "waiting", "task": tid, "pr": pr, "why": "PR pushed; hsk watch follows its checks",
               "ended": o["term"], "restored": rr.get("restored")}
        if o.get("worktree"):
            res["worktree"] = o["worktree"]
        return res
    tset(path, tid, status="waiting")
    return for_person(tf, t, "manual", "manual gate: the person confirms it passed",
                      "%s's worker reported done, and its gate is yours to check: did it pass?" % tid)


def for_person(tf, t, event, why, question):
    """A settled task that waits on the person, with where its branch is left."""
    note = branch_note(tf, t)
    note["say"] = " ".join(x for x in (question, note.get("say")) if x)
    return dict({"event": event, "task": t.id, "why": why}, **note)


def cmd_watch(a, cfg):
    return watch.Watch(a.file, cfg).run(once=a.once)


def cmd_on_ready(a, cfg):
    out(watch.Watch(a.file, cfg).on_demand_ready(a.id))
    return 0


def cmd_pr_rule(a, cfg):
    out(driver.pr_rule(a.file, a.id, cfg))
    return 0


def cmd_fix(a, cfg):
    ev = driver.fix(a.file, a.id, cfg, yes=a.yes, note=a.note, request=a.request)
    if a.yes or a.request:
        driver.inbox_clear(run_key(tasks.TasksFile(a.file)), a.id)
    out(ev)
    return 0


def cmd_merge(a, cfg):
    ev = driver.merge(a.file, a.id, yes=a.yes)
    if a.yes:
        driver.inbox_clear(run_key(tasks.TasksFile(a.file)), a.id)
    out(ev)
    return 0


def cmd_report(a, cfg):
    tf = tasks.TasksFile(a.file)
    if tf.errors:
        raise Fail("%s has grammar errors; run tasks.py lint" % a.file)
    out(report.build(tf, cfg))
    return 0


def cmd_diff(a, cfg):
    ends = (a.base, a.head)
    if a.files and (a.path, a.base, a.head) != (None, None, None):
        raise Fail("--files takes no --path, --base or --head")
    if a.path is None and ends != (None, None):
        raise Fail("--base and --head go with --path")
    if a.path is not None and None in ends:
        raise Fail("--path needs --base and --head")
    tf, _ = load(a.file, a.id)
    if a.files:
        out(report.diff_files(tf, a.id))
    elif a.path is not None:
        out(report.diff_path(tf, a.id, a.path, a.base, a.head))
    else:
        out(report.diff(tf, a.id))
    return 0


def cmd_runs(a, cfg):
    out(report.runs(cfg))
    return 0


def cmd_tick(a, cfg):
    out(driver.tick(a.file, cfg))
    return 0


def cmd_drive(a, cfg):
    out(driver.drive(a.file, cfg, a.interval))
    return 0


def cmd_pause(a, cfg):
    out(driver.pause(a.file))
    return 0


def cmd_stop(a, cfg):
    out(driver.stop_task(a.file, a.id) if a.id else driver.stop(a.file))
    return 0


def cmd_resume(a, cfg):
    out(driver.resume(a.file, a.id))
    return 0


def cmd_triage(a, cfg):
    tf, t = load(a.file, a.id)
    if driver.fixing(tf, t):
        out(driver.fix_failed(a.file, a.id, a.result, a.result))
        return 0
    out(triage(a.file, a.id, cfg, a.result))
    return 0


def cmd_answer(a, cfg):
    """The person's answer to a worker, word for word; the task runs again. With no live agent, the
    task's saved session is resumed with the words as its next message."""
    tf, t = load(a.file, a.id)
    ledger.record_run(tf)
    o = tf.obj(t)
    words = sys.stdin.read()
    if words.endswith("\n"):
        words = words[:-1]
    if not words.strip():
        raise Fail("no words on stdin")
    if not o["term"] or not hcio.alive(o["term"]):
        out(answer_resume(a.file, tf, t, o, cfg, words))
        return 0
    since_ts = time.time()
    turn = hcio.send(o["term"], words)
    tset(a.file, a.id, status="running")
    driver.inbox_clear(run_key(tf), a.id)
    log_task(tf, "answered", a.id, "answer")
    # The wait window and its cap run from the answer, not from the attempt's start.
    save_wait(tf, t, kind="report", turn=turn, since_ts=since_ts)
    out({"ok": True, "task": a.id, "sent": len(words), "next": "python3 %s wait %s %s" % (HSK, o["tasks"], a.id)})
    return 0


def answer_resume(path, tf, t, o, cfg, words):
    """Resume the task's saved session (the last of its /clear chain) with the person's words. Never sets
    the task pending. On a task with a PR the turn runs as an answer round: settle hands the PR back to
    hsk watch (a push is followed like a fix push; a reply alone puts the PR back where it was)."""
    session = t.get("session")
    latest = tasks.session_chain(session)[-1] if session else None
    if not latest or not tasks.find_transcript(latest):
        raise Fail("%s has no live agent and no saved session to resume" % t.id)
    if t.get("merged"):
        raise Fail("%s is merged; there is no worker to answer" % t.id)
    pr = t.get("pr")
    repo = tf.repo_abs(t.get("repo"))
    if any(x.id != t.id and x.get("status") == "running" and tf.repo_abs(x.get("repo")) == repo for x in tf.tasks()):
        raise Fail("another task runs in %s's repo; answer once it settles" % t.id)
    try:
        call_tasks(tasks.cmd_branch, tf, t.id, "")
    except tasks.Refused as e:
        raise Fail("git refused the branch: %s" % e)
    key = run_key(tf)
    w = None
    if pr:
        w = watch.read_sidecar(tf, t)
        # The head when the answer went in: settle tells a push from a reply against it.
        w["answer_round"] = {"stage": w.get("stage"), "status": t.get("status"),
                             "head": driver.snapshot(pr).get("head_sha")}
        w["stage"] = "fixing"
        watch.write_sidecar(tf, t, w)
    tf, t = load(path, t.id)
    o = tf.obj(t)
    tk = tokens(t)
    tier, _, effort = tk[-1] if tk else (o["worker_tier"], "", o["effort"] or "")
    advisor = o.get("attempt_advisor") or o["advisor"]
    r = launch(path, tf, t, o, cfg, tier, effort or None, advisor, words, resume=latest,
               code_mode=session_code_mode(key, session))

    def undo():
        if w is not None:
            now = watch.read_sidecar(tf, t)
            back = now.pop("answer_round", None) or {}
            if back.get("stage"):
                now["stage"] = back["stage"]
            else:
                now.pop("stage", None)
            watch.write_sidecar(tf, t, now)
    if r[0] == "event":
        undo()
        return r[1]
    if r[0] == "no-start":
        undo()
        raise Fail("%s's saved session %s did not resume (%s)" % (t.id, latest, r[1]))
    _, term, new_session, start, start_ts, res, info = r
    tset(path, t.id, status="running", owner=owner(), term=term, tab="", session=new_session or session)
    driver.inbox_clear(key, t.id)
    log_task(tf, "answered", t.id, "answer", resumed=latest)
    save_wait(tf, t, kind="report", turn=0, since_ts=start_ts)
    return {"ok": True, "task": t.id, "sent": len(words), "resumed": latest, "term": term,
            "next": "python3 %s wait %s %s" % (HSK, o["tasks"], t.id)}


def cmd_end(a, cfg):
    hcio.end(a.term, tab=a.tab, pane=a.pane)
    out({"ok": True, "ended": a.term})
    return 0


# ---------------------------------------------------------------- inside a worker or reviewer

def tree_dirty(tf, t):
    repo = tasks.work_git_repo(tf, t)
    if repo is None:
        return []
    r = subprocess.run(["git", "-C", repo, "status", "--porcelain"] + tasks.own_files_excluded(tf, repo),
                       capture_output=True, text=True)
    return [l[3:] for l in r.stdout.splitlines() if l.strip()]


def cmd_finish(a, cfg):
    tf, t = load(a.file, a.id)
    text = stdin_text()
    handoffs = os.path.dirname(tf.handoff_path(t))
    if a.criteria and not a.status:
        raise Fail("--criteria goes with --status")
    if a.gate:
        path = os.path.join(handoffs, "%s-gate.md" % t.id)
        write_text(path, ("gate: %s %s" % (a.gate, text.strip())).strip() + "\n")
        write_marker(submit_marker(path), gate=a.gate)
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
        with long_lock():
            busy = [job["line"] for folder, job in long_jobs() if running(folder, job)]
        if busy:
            raise Fail("a command is still running: %s. Call hsk long again for its result, or run hsk long --stop."
                       % "; ".join(" ".join(c.split())[:200] for c in busy))
        dirty = tree_dirty(tf, t)
        if dirty:
            # Live run, 0.17.0: a worker that did not make these files had no way on, and ended its turn
            # with no report. Name the way out: blocked, which the coordinator relays to the person.
            raise Fail("the tree is not clean; commit or remove: %s. If you did not make them, leave them: write why "
                       "in the handoff and run finish again with --status blocked, so the person decides."
                       % ", ".join(dirty[:10]))
    if a.criteria:
        brief = report.read_text(tf.brief_path(t))
        results = criteria.load(a.criteria, criteria.parse(brief) if brief is not None else None)
        write_text(criteria.path(tf, t), criteria.record(t, results, stamp()))
    # A blocked report ends the job; either way the next task must not be handed an old result.
    long_stop()
    write_text(tf.handoff_path(t), "\n".join(lines) + "\n")
    # The report: written only after every check passed, so the coordinator never settles on a
    # handoff that finish would refuse.
    write_marker(report_marker(tf, t), status=a.status)
    log_task(tf, "reported", t.id, "finish", status=a.status)
    out({"ok": True, "path": tf.handoff_path(t), "next": NO_TIMERS})
    return 0


def write_marker(path, **fields):
    write_text(path, json.dumps(dict(fields, ts=time.time(), time=stamp())))


def finding_fault(f):
    """What is wrong with one finding of a review, or None."""
    if not isinstance(f, dict):
        return "must be an object"
    missing = [k for k in ("severity", "path", "line", "side", "text") if k not in f]
    if missing:
        return "has no %s" % missing[0]
    if f["severity"] not in ("blocker", "suggestion"):
        return "severity must be \"blocker\" or \"suggestion\""
    if f["path"] is not None and not (isinstance(f["path"], str) and f["path"]):
        return "path must be null or a non-empty string"
    if f["line"] is not None and not (type(f["line"]) is int and f["line"] > 0):  # not a bool
        return "line must be null or a positive whole number"
    if f["side"] not in ("new", "old"):
        return "side must be \"new\" or \"old\""
    if not (isinstance(f["text"], str) and f["text"].strip()):
        return "text must be a non-empty string"
    return None


def findings_json(text):
    """The review on stdin as normalized JSON; Fail with what to fix."""
    try:
        data = json.loads(text)
    except ValueError as e:
        raise Fail("not JSON: %s" % e)
    if not isinstance(data, dict):
        raise Fail("the review must be a JSON object")
    if data.get("verdict") not in ("approve", "fix"):
        raise Fail("verdict must be \"approve\" or \"fix\"")
    if not isinstance(data.get("summary"), str):
        raise Fail("summary must be a string")
    if not isinstance(data.get("findings"), list):
        raise Fail("findings must be a list")
    for i, f in enumerate(data["findings"]):
        why = finding_fault(f)
        if why:
            raise Fail("findings[%d] %s" % (i, why))
    out_text = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    try:
        out_text.encode("utf-8")
    except UnicodeEncodeError:
        raise Fail("the review holds a string that is not valid Unicode")
    return out_text


def cmd_submit(a, cfg):
    text = stdin_text()
    write_text(a.out, findings_json(text) if a.findings else text.rstrip() + "\n")
    write_marker(submit_marker(a.out))
    out({"ok": True, "path": os.path.abspath(a.out), "next": NO_TIMERS})
    return 0


def agent_pid():
    """The Claude process this command runs under (an ancestor named claude), or None: a busy marker
    with its pid is ignored once the agent is gone."""
    pid = os.getppid()
    for _ in range(12):
        if pid <= 1:
            return None
        try:
            p = subprocess.run(["ps", "-o", "ppid=", "-o", "comm=", "-p", str(pid)], capture_output=True,
                               text=True, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return None
        parts = p.stdout.split(None, 1)
        if len(parts) < 2:
            return None
        if os.path.basename(parts[1].strip()).startswith("claude"):
            return pid
        pid = int(parts[0])
    return None


def cmd_busy(a, cfg):
    """Inside an agent: mark it busy while it waits on a background command of its own (a code
    review), so the coordinator's wait does not nudge it or call its turn end silent."""
    key = os.environ.get("HSK_BUSY")
    if not key:
        raise Fail("HSK_BUSY is not set: run this inside an agent the kit started")
    hcio.set_busy(key, a.state == "on", pid=agent_pid() if a.state == "on" else None)
    out({"ok": True, "busy": a.state == "on"})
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


def role_override(path, text, role):
    """(model, effort) the override string read from path sets for role."""
    try:
        return kitconfig.parse_overrides(text)[role]
    except kitconfig.ConfigError as e:
        raise Fail("%s: %s" % (path, e))


def brief_override(brief, role):
    """What the brief's last `Overrides:` line sets for role; (None, None) without one."""
    lines = [x for x in read_text(brief).splitlines() if x.startswith("Overrides:")]
    return role_override(brief, lines[-1][len("Overrides:"):] if lines else "", role)


def spec_override(spec, role):
    """What the `overrides:` frontmatter key of the spec document sets; (None, None) without either."""
    text = read_text(spec) if os.path.exists(spec) else ""
    return role_override(spec, tasks.frontmatter(text.split("\n"), "overrides") or "", role)


def cmd_agent_start(a, cfg):
    brief = os.path.abspath(a.brief)
    drafts = drafts_of(brief)
    folder = os.path.dirname(os.path.dirname(drafts))
    key = a.run
    me = hcio.me()
    if a.role == "idea":
        # The absolute path, not the skill's name: the capped skills list may not show it.
        prompt = ("Read %s/skills/idea-refine/SKILL.md and follow it on the idea in %s. Coordinator: %s. You never "
                  "talk to the person directly. Skip examples.md. For each question, run python3 \"$HSK\" ask with "
                  "the question in a quoted heredoc (<<'HSK_END', so $ and backticks stay as written) and end your "
                  "turn: the reply comes back as the coordinator's next message. After the skill's last step, run "
                  "python3 \"$HSK\" done with the one-pager in a quoted heredoc and stop. %s"
                  % (KIT, brief, me, NO_TIMERS))
    else:
        prompt = "Read %s/%s and follow it. Brief: %s. Coordinator: %s." % (KIT, ROLE_FILES[a.role], brief, me)
    # Read before make_argv, which registers a session: a bad line must leave nothing behind.
    model, effort = brief_override(brief, a.role)
    if a.role == "planner":
        # An override given at spec time: the approved spec keeps it for the plan phase.
        spec_model, spec_effort = spec_override(os.path.join(folder, "specs", "%s-spec.md" % key), a.role)
        model, effort = model or spec_model, effort or spec_effort
    if a.role == "spec":
        # The interview's first question recommends this depth (agent.md, Depth).
        prompt += " Interview depth: %s." % cfg.spec_depth(a.effort or effort)
    r = make_argv(cfg, a.role, key, prompt, model=a.model or model, effort=a.effort or effort, drafts=drafts,
                  register=not a.dry_run, dry_run=a.dry_run)
    if a.dry_run:
        out({"event": "dry_run", "role": a.role, "program": r["program"], "model": r["model"], "effort": r["effort"]})
        return 0
    mode = "tab" if cfg.agent_tabs() else "hc"
    # No exit notes: hsk waits on it and ends it itself (probe 2).
    s = hcio.start(r["argv"], "%s-%s" % (ROLE_NAMES[a.role], key), folder, mode=mode, notify=False, keep=True,
                   outlive=True)
    ledger.update(key, r["session"], term=s["term"])
    res, info = hcio.confirm_start(s["term"])
    if res not in ("started", "dialog"):
        hcio.end(s["term"], tab=s.get("tab"))
        ledger.update(key, r["session"], failed=True)
        out({"event": res, "term": s["term"], "why": "the agent did not start"})
        return 0
    d = {"term": s["term"], "tab": s.get("tab") or "none", "started": stamp(), "session": r["session"],
         "role": a.role, "run": key, "turn": 0}
    dpath = os.path.join(drafts, "%s-dispatch.md" % key)
    write_dispatch(dpath, d)
    ev = {"event": "started", "dispatch": dpath, "term": s["term"], "tab": d["tab"], "model": r["model"],
          "effort": r["effort"]}
    if res == "dialog":
        ev.update(event="dialog", kind=info.get("kind"), msg=info.get("msg"), screen=hcio.screen(s["term"]))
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
    nudge = ("No report received. Run python3 \"$HSK\" ask, done or done --blocked with your text in a quoted "
             "heredoc (<<'HSK_END'), then end your turn.")
    return hcio.wait_report(d["term"], time.time() + timeout, int(d.get("turn") or 0), report, nudge,
                            busy_key=d.get("session"))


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


DRAFT_SUFFIX = (r"(brief|dispatch|event|ask|result|blocked|reply|prompt)\.(md|json)"
                r"|(plan-)?(review|triage)-(\d+|check)\.md|round-(spec|plan)-(\d+|check)\.json")


def own_draft(name, key, reviews_only=False):
    """Whether a file in .drafts/ is one of this key's own: `auth` must not catch `auth-tokens-brief.md`.
    A hidden `.<name>.ok` submit marker counts with its file."""
    m = re.match(r"^\.(.+)\.ok$", name)
    if m:
        name = m.group(1)
    if not name.startswith(key + "-"):
        return False
    rest = name[len(key) + 1:]
    if reviews_only:
        return re.match(r"^(plan-)?(review|triage)-(\d+|check)\.md$", rest) is not None
    return re.match(r"^(%s)$" % DRAFT_SUFFIX, rest) is not None


def remove_key_files(drafts, key):
    for p in os.listdir(drafts) if os.path.isdir(drafts) else []:
        if own_draft(p, key):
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


def check_cards(tasks_file):
    """Fail, listing each one, when a `verify check:` task names a card that is not approved: such a task
    could never verify."""
    tf = tasks.TasksFile(tasks_file)
    bad = []
    for t in tf.lines:
        verify = t.get("verify") or ""
        if t.id is None or not verify.startswith("check:"):
            continue
        try:
            name = shlex.split(verify[6:])[0]
        except (ValueError, IndexError):
            bad.append("%s: bad verify check %r" % (t.id, verify[6:]))
            continue
        if "/" in name or ".." in name:
            bad.append("%s: bad card name %r" % (t.id, name))
            continue
        try:
            card = tasks.profiles.read_card(tasks.kb_config()[1], name)
        except tasks.profiles.Error as e:
            raise Fail(str(e))
        if card is None:
            bad.append("%s: card %s is missing" % (t.id, name))
        elif card["status"] != "approved":
            bad.append("%s: card %s is %s" % (t.id, name, card["status"] or "without a status"))
    if bad:
        raise Fail("nothing approved; %s" % "; ".join(bad))


def not_small(spec, tasks_file=None):
    """Why the spec needs an approval of its own, or None when one yes may cover it and its plan: the planner's
    small-spec rule (planner.md step 3), three or fewer acceptance criteria and one task in one repo."""
    m = re.search(r"^## Acceptance criteria\s*$(.*?)(?=^## |\Z)", read_text(spec), re.M | re.S)
    n = len(re.findall(r"^\s*[-*] \[[ xX]\] ", m.group(1), re.M)) if m else 0
    if not 1 <= n <= 3:
        return "it has %d acceptance criteria (a small spec has 1 to 3)" % n
    if tasks_file:
        if not os.path.isfile(tasks_file):
            return "there is no tasks file"
        count = len(tasks.TasksFile(tasks_file).tasks())
        if count != 1:
            return "its plan has %d tasks (a small spec has 1)" % count
    return None


def cmd_approve(a, cfg):
    path = os.path.abspath(a.path)
    name = os.path.basename(path)
    if a.what == "spec":
        if not name.endswith("-spec.md"):
            raise Fail("%s is not specs/<name>-spec.md" % path)
        prefix = name[:-len("-spec.md")]
        files = [path]
        if a.tasks or a.with_spec:
            raise Fail("--tasks and --with-spec go with approve plan")
        if a.with_plan:
            why = not_small(path)
            if why:
                raise Fail("the spec needs its own approval: %s" % why)
            files = []  # stays a draft: `approve plan --with-spec` sets it
    else:
        if a.with_plan:
            raise Fail("--with-plan goes with approve spec")
        if not name.endswith("-plan.md"):
            raise Fail("%s is not plans/<prefix>-plan.md" % path)
        prefix = name[:-len("-plan.md")]
        files = [path] + ([os.path.join(os.path.dirname(path), prefix + "-tasks.md")] if a.tasks else [])
        if a.tasks:
            check_cards(files[1])
        if a.with_spec:
            folder = os.path.dirname(path)
            spec = os.path.join(os.path.dirname(folder), "specs", prefix + "-spec.md")
            if not os.path.isfile(spec):
                raise Fail("there is no %s" % spec)
            why = not_small(spec, os.path.join(folder, prefix + "-tasks.md"))
            if why:
                raise Fail("the spec needs its own approval: %s" % why)
            files.insert(0, spec)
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
    if a.what == "plan":
        tasks_file = os.path.join(os.path.dirname(path), prefix + "-tasks.md")
        if os.path.isfile(tasks_file):
            tf = tasks.TasksFile(tasks_file)
            if not tf.errors:
                ledger.record_run(tf)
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
    text = stdin_text()
    if os.environ.get("HSK_ROLE") == "planner" and not a.blocked:
        # On the approval screen with no step for the planner or the coordinator to forget.
        tasks_file = os.path.join(os.path.dirname(os.path.abspath(drafts)), "%s-tasks.md" % key)
        tf = tasks.TasksFile(tasks_file) if os.path.isfile(tasks_file) else None
        if tf and not tf.errors:
            text = "%s\n\n%s\n" % (text.rstrip("\n"), tasks.approval_text(tf))
    write_text(path, text)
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
    if a.target == "plan" and n == 1 and not a.check and not getattr(a, "force", False) and target.endswith("-plan.md"):
        tasks_file = os.path.join(os.path.dirname(target), os.path.basename(target)[:-len("-plan.md")] + "-tasks.md")
        if os.path.isfile(tasks_file):
            _, lint = call_tasks(tasks.lint, tasks.TasksFile(tasks_file), True)
            if lint.get("review_required") is False:
                out({"event": "skipped", "round": 1, "why": lint.get("review_reason")})
                return 0
    review, triage_file, state = review_paths(drafts, key, a.target, n, a.check)
    os.makedirs(drafts, exist_ok=True)
    left = [p for p in os.listdir(drafts) if not p.startswith(".") and own_draft(p, key, reviews_only=True)]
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

    def report():
        return {"event": "review"} if os.path.exists(submit_marker(review)) and os.path.exists(review) else None
    # This agent ends its turn while the round runs in the background: mark it busy from the start,
    # so the coordinator's wait neither nudges it nor calls the turn end silent. This process lives
    # for the whole round, so its pid tells a stale marker.
    me = os.environ.get("HSK_BUSY")
    s = {}
    try:
        if me:
            hcio.set_busy(me, True, pid=os.getpid())
        r = make_argv(cfg, role, key, " ".join(words), round_=n if role == "spec-review" else None)
        mode_ = "pane" if cfg.agent_tabs() else "hc"
        s = hcio.start(r["argv"], "review-%d-%s" % (n, key), os.path.dirname(os.path.dirname(drafts)),
                       mode=mode_, notify=False, keep=True)
        if r["session"]:
            ledger.update(key, r["session"], term=s["term"])
        w = hcio.wait_report(s["term"], time.time() + a.timeout, 0, report, None)
    finally:
        if s.get("term"):
            hcio.end(s["term"], pane=s.get("pane"))
        if me:
            hcio.set_busy(me, False)
    for f in (submit_marker(review),):
        if os.path.exists(f):
            os.unlink(f)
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


# ---------------------------------------------------------------- a review of one task, asked for by the person

def reviews_dir(key):
    return os.path.join(ledger.run_dir(key), "reviews")


def review_record(folder, tid, k):
    return os.path.join(folder, "%s-%d.json" % (tid, k))


def task_reviews(folder, tid):
    """{k: record} of the task's reviews; {} for one that cannot be read."""
    try:
        names = os.listdir(folder)
    except FileNotFoundError:
        return {}
    out = {}
    for name in names:
        m = re.match(r"^%s-(\d+)\.json$" % re.escape(tid), name)
        if m:
            r = tasks.read_json(os.path.join(folder, name))
            out[int(m.group(1))] = r if isinstance(r, dict) else {}
    return out


def review_pid_alive(pid):
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except PermissionError:
        return True
    except (OSError, OverflowError):
        return False
    return True


def review_running(r):
    return r.get("state") == "running" and review_pid_alive(r.get("pid"))


def reviewer_choice(cfg, with_id):
    """(argv, effort, label) of the listed model `with_id`, else of [review] argv as written."""
    if with_id is not None:
        if with_id not in [m["id"] for m in cfg.review_models()]:
            raise Fail("%s is not in [review.models]" % with_id)
        r = cfg.resolve_review_model(with_id)
        return r["argv"], r["effort"], r["label"]
    argv = cfg.get("review", "argv")
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
        raise kitconfig.ConfigError("[review] argv must be a non-empty list of strings")
    if any("{prompt}" in a for a in argv):
        raise kitconfig.ConfigError("[review] argv cannot hold {prompt}")
    return list(argv), None, cfg.default_review_label()


def review_prompt(tasks_file, tid, base, head, findings):
    hsk = 'python3 "$HSK"'
    diff = "%s diff %s %s" % (hsk, shlex.quote(tasks_file), tid)
    return " ".join([
        "Follow %s/skills/review/code.md, its section for a review requested by the person, on task %s."
        % (KIT, tid),
        "base: %s. head: %s." % (base, head),
        "Read the change with `%s --files` and, for one file, `%s --path <path> --base %s --head %s`."
        % (diff, diff, base, head),
        "Read-only: never edit, push or post anything.",
        "Hand in with `%s submit --findings --out %s` (the JSON on stdin), then end your turn. Message nobody."
        % (hsk, shlex.quote(findings))])


def quote_findings(data, repo, base, head, files):
    """Give each finding the line it points at, from the commit its side names, or None."""
    old_paths = {f["path"]: f["old_path"] for f in files if f["old_path"]}
    for f in data["findings"]:
        f["quote"] = None
        if f["path"] is None or f["line"] is None:
            continue
        old = f["side"] == "old"
        path = old_paths.get(f["path"], f["path"]) if old else f["path"]
        try:
            text = report.run_git(repo, "cat-file", "blob", "%s:%s" % (base if old else head, path))
        except ValueError:  # a NUL in the path
            continue
        if text:
            lines = (text[:-1] if text.endswith("\n") else text).split("\n")
            if f["line"] <= len(lines):
                f["quote"] = lines[f["line"] - 1].rstrip("\r")


class Stopped(BaseException):
    """The command was told to stop: not an Exception, so nothing on the way swallows it."""


@contextlib.contextmanager
def stop_signals():
    """While inside, the first SIGTERM, SIGHUP or SIGINT raises Stopped, so that `finally` runs. Set
    "hold" where that must not cut a step short; "stopped" then says whether one came."""
    state = {"hold": False, "stopped": False}

    def stop(signum, frame):
        state["stopped"] = True
        if not state["hold"]:
            state["hold"] = True  # one is enough: the cleanup must not be cut short
            raise Stopped()

    before = {s: signal.signal(s, stop) for s in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT)}
    try:
        yield state
    finally:
        for s, handler in before.items():
            signal.signal(s, handler)


def counted(n, word):
    return "%d %s%s" % (n, word, "" if n == 1 else "s")


def span(seconds):
    """A timeout in words: whole minutes, else seconds."""
    if seconds >= 60 and seconds % 60 == 0:
        return counted(seconds // 60, "minute")
    return counted(seconds, "second")


def cmd_review_task(a, cfg):
    tf, t = load(a.file, a.id)
    if t.get("status") not in ("done", "accepted") and not t.get("pr"):
        raise Fail("%s has nothing to review: it is not done and has no PR" % a.id)
    key = run_key(tf)
    folder = reviews_dir(key)
    os.makedirs(folder, exist_ok=True)
    argv, effort, label = reviewer_choice(cfg, a.with_id)
    program = adapters.program_of(argv)
    ad = adapters.adapter(program)
    diff = report.diff_files(tf, a.id)
    if not diff["files"]:
        raise Fail(diff["why"] or "no code changes to review")
    base, head = diff["base"], diff["head"]

    # One at a time from the check to the record, so two starts cannot take the same number.
    with open(os.path.join(folder, ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        earlier = task_reviews(folder, a.id)
        for k, r in sorted(earlier.items()):
            if review_running(r):
                raise Fail("review %d of %s is still running" % (k, a.id))
            if r.get("state") == "done" and not r.get("closed"):
                raise Fail("review %d of %s is not closed: hsk review close %s %s %d" % (k, a.id, a.file, a.id, k))
        n = max(earlier, default=0) + 1
        record_path = review_record(folder, a.id, n)
        findings = os.path.join(folder, "%s-%d.findings.json" % (a.id, n))
        marker = submit_marker(findings)
        for path in (findings, marker):  # a leftover would read as this reviewer's result
            if os.path.exists(path):
                os.unlink(path)
        session = str(uuid.uuid4()) if ad["session_id"] else None
        try:
            command, info = adapters.build(
                argv, "code-review", review_prompt(os.path.abspath(a.file), a.id, base, head, findings),
                session=session, effort=effort if program == "claude" else None,
                lean=cfg.lean("code-review") if ad["lean"] else None,
                env=kit_env("code-review", key, cfg=cfg, program=program))
        except adapters.AdapterError as e:
            raise kitconfig.ConfigError(str(e))
        record = {"task": a.id, "n": n, "id": a.with_id, "label": label, "program": program, "base": base,
                  "head": head, "state": "running", "pid": os.getpid(), "term": None, "started": stamp(),
                  "ended": None, "why": None, "closed": False}
        write_text(record_path, json.dumps(record))

    def submitted():
        return {"event": "review"} if os.path.exists(marker) and os.path.exists(findings) else None
    term, why, data = None, None, None
    with stop_signals() as signals:
        try:
            try:
                ledger.open_window(key)
                ledger.register(key, "code-review", session, program=program, model=info.get("model"),
                                effort=effort, task=a.id, label=label)
                worktree = tasks.task_worktree(tf, t)
                cwd = worktree if worktree and os.path.isdir(worktree) else tf.repo_abs(t.get("repo")) or tf.dir
                signals["hold"] = True  # or an agent could start with no address to end it by
                term = hcio.start(command, agent_name("rv-%s" % a.id.lower(), tf), cwd, mode="hc", notify=False,
                                  keep=True, label=run_label(tf))["term"]
                signals["hold"] = False
                if signals["stopped"]:
                    raise Stopped()
                record["term"] = term
                write_text(record_path, json.dumps(record))
                if session:
                    ledger.update(key, session, term=term)
                event = hcio.wait_report(term, time.time() + a.timeout, 0, submitted, None,
                                         allow_dialog=True)["event"]
                if event != "review" and not submitted():  # it may have landed just before an exit
                    why = {"timeout": "timed out after %s" % span(a.timeout),
                           "exited": "the reviewer exited without a result",
                           "silent": "the reviewer stopped without a result"}.get(event, event)
            finally:
                # Before the findings are read, so a late resubmit cannot replace the quoted file.
                signals["hold"] = True
                if term:
                    hcio.end(term)
            if why is None:
                data = json.loads(findings_json(read_text(findings)))
                quote_findings(data, tasks.work_git_repo(tf, t), base, head, diff["files"])
                write_text(findings, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        except Stopped:
            why = "the review was stopped"
        except Exception as e:  # whatever it is, the record must not stay running
            why = " ".join(str(e).split()) or type(e).__name__
        finally:
            if os.path.exists(marker):
                os.unlink(marker)
        record.update(state="failed" if why else "done", ended=stamp(), why=why)
        write_text(record_path, json.dumps(record))
    if why:
        say = "%s · review by %s failed: %s" % (a.id, label, why)
    else:
        found = [f["severity"] for f in data["findings"]]
        say = "%s · review by %s: %s, %s" % (a.id, label, counted(found.count("blocker"), "blocker"),
                                             counted(found.count("suggestion"), "suggestion"))
    out({"event": "failed" if why else "review", "task": a.id, "kind": "notice", "say": say})
    return 0


def cmd_review_close(a, cfg):
    tf, _ = load(a.file, a.id)
    path = review_record(reviews_dir(run_key(tf)), a.id, a.k)
    record = tasks.read_json(path)
    if not isinstance(record, dict):
        raise Fail("%s has no review %d" % (a.id, a.k))
    if review_running(record):
        raise Fail("review %d of %s is still running" % (a.k, a.id))
    write_text(path, json.dumps(dict(record, closed=True)))
    out({"ok": True, "task": a.id, "n": a.k, "closed": True})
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
    # Under plans/, not the spec folder's root: when the spec folder is the repo itself, plans/ is one of
    # the kit's own folders that the clean-tree checks skip, and a logs/ folder would block hsk finish.
    logs = os.path.abspath(os.path.join("plans", "logs"))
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


# ---------------------------------------------------------------- long commands (inside a worker)
#
# A worker's prompt cache lives 5 minutes, so one blocking call must not outlast it. `hsk long` runs
# the command under a detached supervisor and returns within one slice; the worker calls again.
# <state>/herdr-spec-kit/long/<agent>/<hash of folder and command>/ holds job.json (the latest run),
# and per run <run>.log and <run>.result. Only the supervisor writes a result; job.json is the
# supervisor's while the starting call waits for it, and a lock holder's afterwards.

LONG_SLICE = 235    # seconds one call may poll, counted from its start
LONG_MARGIN = 5     # kept back for start-up and the last look: LONG_SLICE + LONG_MARGIN <= 240
LONG_TAIL = 40
LONG_START = 10     # seconds a new supervisor has to say the command runs
LONG_POLL = 0.2
LONG_DRAIN = 1      # seconds what the command left running may take to finish writing
LONG_CHECK = 2      # seconds between the supervisor's looks at its agent
LONG_MISSES = 3     # failed `hc get` in a row before a terminal counts as gone: one may be a hiccup


def long_slice():
    return float(os.environ.get("HSK_LONG_SLICE", LONG_SLICE))


def long_dir():
    """This agent's jobs. $HSK_BUSY is its session id, stable across /clear and --resume."""
    agent = os.environ.get("HSK_BUSY") or os.environ.get("CLAUDE_CODE_SESSION_ID") or "shell"
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "herdr-spec-kit", "long", re.sub(r"[^A-Za-z0-9_.-]", "-", agent))


@contextlib.contextmanager
def long_lock():
    """Held to start, attach, hand over and stop; never while polling."""
    os.makedirs(long_dir(), exist_ok=True)
    with open(os.path.join(long_dir(), ".lock"), "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        yield


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save_job(folder, job):
    write_text(os.path.join(folder, "job.json"), json.dumps(job))


def result_path(folder, job):
    return os.path.join(folder, job["run"] + ".result")


def group_alive(pgid):
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return True
    return True


def end_group(pgid, reap=lambda: None, grace=5):
    """SIGTERM the whole group, then SIGKILL what is left after the grace. reap: collects the leader
    when it is our own child, as a zombie keeps its group alive."""
    for sig in (signal.SIGTERM, signal.SIGKILL):
        reap()
        if not group_alive(pgid):
            return
        with contextlib.suppress(OSError):
            os.killpg(pgid, sig)
        end = time.time() + grace
        while time.time() < end:
            reap()
            if not group_alive(pgid):
                return
            time.sleep(0.05)


def long_owner():
    """What the supervisor watches, found here: the supervisor has other ancestors."""
    pid = agent_pid()
    if pid:
        return {"pid": pid}
    term = os.environ.get("HC_TERMINAL_ID")
    return {"term": term} if term else {}


def owner_there(watched):
    if "pid" in watched:
        return hcio.pid_alive(watched["pid"])
    if "term" in watched:
        try:
            return hcio.alive(watched["term"])
        except Exception:  # hc cannot be asked at all: that says nothing about the agent
            return True
    return True


def supervisor_dead(job):
    if job.get("sup"):
        return not hcio.pid_alive(job["sup"])
    return time.time() - job["ts"] > LONG_START  # it never got as far as saying who it is


def long_result(folder, job):
    """The run's result, or None while it runs. A supervisor that died leaves no result: the run has
    failed, and what is left of its command is ended."""
    result = read_json(result_path(folder, job))
    if result is not None:
        return result
    latest = read_json(os.path.join(folder, "job.json"))
    if latest and latest["run"] == job["run"]:
        job = latest
    if not supervisor_dead(job):
        return None
    with long_lock():
        result = read_json(result_path(folder, job))  # it may have written one and left just now
        if result is not None:
            return result
        if job.get("pgid"):
            end_group(job["pgid"])
        write_result(folder, job, exit=1, error="the supervisor died, so the exit code is lost")
        return read_json(result_path(folder, job))


def start_job(folder, line, again):
    """Under the lock: a new run, returned once its command is running."""
    os.makedirs(folder, exist_ok=True)
    run = uuid.uuid4().hex[:8]
    job = {"run": run, "line": line, "again": again, "cwd": os.getcwd(), "started": stamp(), "ts": time.time(),
           "log": os.path.join(folder, run + ".log"), "watch": long_owner(), "handed": False}
    save_job(folder, job)
    # The first process forks and exits, so the supervisor is nobody's child here: a cut-short
    # Bash call that kills its descendants does not reach it.
    subprocess.run([sys.executable, HSK, "long", "--supervise", folder], stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    end = time.time() + LONG_START
    while time.time() < end:
        job = read_json(os.path.join(folder, "job.json"))
        if job.get("pgid") or os.path.exists(result_path(folder, job)):
            return job
        time.sleep(0.02)
    raise Fail("the command did not start; see %s" % folder)


def long_jobs():
    """Under the lock: (folder, job) of each of this agent's runs not handed over yet."""
    for name in sorted(os.listdir(long_dir()) if os.path.isdir(long_dir()) else []):
        folder = os.path.join(long_dir(), name)
        job = read_json(os.path.join(folder, "job.json"))
        if job and not job["handed"]:
            yield folder, job


def running(folder, job):
    return not os.path.exists(result_path(folder, job)) and not supervisor_dead(job)


def stop_job(folder, job):
    """Under the lock: returns once the run's command and supervisor are gone."""
    sup = job.get("sup")
    if sup and hcio.pid_alive(sup) and not os.path.exists(result_path(folder, job)):
        with contextlib.suppress(OSError):
            os.kill(sup, signal.SIGTERM)
    end = time.time() + 15
    while sup and hcio.pid_alive(sup) and time.time() < end:
        time.sleep(0.05)
    if not os.path.exists(result_path(folder, job)):  # the supervisor was dead, or stuck
        if sup and hcio.pid_alive(sup):
            with contextlib.suppress(OSError):
                os.kill(sup, signal.SIGKILL)
        if job.get("pgid"):
            end_group(job["pgid"])
        write_result(folder, job, dropped=True)


def long_stop():
    """End this agent's running jobs and drop its results never handed over: (stopped, dropped)."""
    stopped = dropped = 0
    with long_lock():
        for folder, job in list(long_jobs()):
            if running(folder, job):
                stop_job(folder, job)
                stopped += 1
            elif not (read_json(result_path(folder, job)) or {}).get("dropped"):
                if not os.path.exists(result_path(folder, job)):
                    stop_job(folder, job)  # its supervisor died: the command may run on
                dropped += 1
            save_job(folder, dict(job, handed=True))
    return stopped, dropped


def supervise(folder):
    """The detached parent of one run: start the command in a group of its own, wait, record its exit."""
    if os.fork():
        os._exit(0)
    stop = []
    signal.signal(signal.SIGTERM, lambda *_: stop.append(True))
    job = read_json(os.path.join(folder, "job.json"))
    job["sup"] = os.getpid()
    with open(job["log"], "wb") as log:
        try:
            p = subprocess.Popen(["bash", "-c", job["line"]], cwd=job["cwd"], stdin=subprocess.DEVNULL, stdout=log,
                                 stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            log.write(("hsk: cannot run the command: %s\n" % e).encode())
            write_result(folder, job, exit=127)
            return
    job["pgid"] = p.pid
    save_job(folder, job)
    look, misses = time.time() + LONG_CHECK, 0
    most = LONG_MISSES if "term" in job["watch"] else 1
    while p.poll() is None:
        if time.time() >= look:
            misses = 0 if owner_there(job["watch"]) else misses + 1
            look = time.time() + LONG_CHECK
        if stop or misses >= most:
            end_group(p.pid, p.poll)
            # Not a result to hand over: a resumed agent has the same id and would get it.
            write_result(folder, job, dropped=True)
            return
        time.sleep(LONG_POLL)
    # What the command left behind (a `> >(tee …)`) may still be writing. Then it is ended: it would
    # go on writing to the log, with nobody watching it.
    end = time.time() + LONG_DRAIN
    while group_alive(p.pid) and time.time() < end:
        time.sleep(0.05)
    end_group(p.pid, p.poll)
    code = p.returncode
    write_result(folder, job, exit=code if code >= 0 else 128 - code)


def write_result(folder, job, **fields):
    write_text(result_path(folder, job), json.dumps(dict(fields, seconds=int(time.time() - job["ts"]))))


def tail_lines(path):
    with open(path, "rb") as f:
        f.seek(max(0, os.path.getsize(path) - 100000))
        text = f.read().decode("utf-8", errors="replace")
    return [l[:1000] for l in text.splitlines()[-LONG_TAIL:]]


def cmd_long(a, cfg):
    begun = time.time()
    if a.supervise:
        supervise(a.supervise)
        return 0
    cmd = a.cmd[1:] if a.cmd[:1] == ["--"] else a.cmd
    if a.stop:
        if cmd:
            raise Fail("--stop takes no command: it ends all of this agent's jobs")
        stopped, dropped = long_stop()
        out({"ok": True, "stopped": stopped, "dropped": dropped})
        return 0
    if not cmd:
        raise Fail("give the command after --")
    line = shlex.join(cmd) if len(cmd) > 1 else cmd[0]
    again = shlex.join(["python3", HSK, "long", "--"] + cmd)
    folder = os.path.join(long_dir(), hashlib.sha1(("%s\0%s" % (os.getcwd(), line)).encode()).hexdigest()[:16])
    with long_lock():
        job = read_json(os.path.join(folder, "job.json"))
        if job is None or job["handed"] or (read_json(result_path(folder, job)) or {}).get("dropped"):
            job = start_job(folder, line, again)
    end = begun + long_slice()
    while True:
        result = long_result(folder, job)
        if result is not None or time.time() >= end:
            break
        time.sleep(max(0, min(LONG_POLL, end - time.time())))
    if result is None:
        out({"event": "running", "seconds": int(time.time() - job["ts"]), "started": job["started"],
             "log": job["log"], "next": "still running; call again: " + again})
        return 0
    if result.get("dropped"):
        raise Fail("the job was ended before it finished; call again to start a new run")
    with long_lock():
        latest = read_json(os.path.join(folder, "job.json"))
        if latest["run"] == job["run"]:
            save_job(folder, dict(latest, handed=True))
    event = {"event": "finished", "exit": result["exit"], "seconds": result["seconds"], "started": job["started"],
             "log": job["log"], "tail": tail_lines(job["log"])}
    if "error" in result:
        event["error"] = result["error"]
    out(event)
    return 0 if result["exit"] == 0 else 3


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
    s.add_argument("--code-mode", action="store_true",
                   help="a worker in Claude Code's Code Mode (REPL in --tools, the env variable, the full model ID)")
    s.add_argument("--session", help="use this session id instead of a new one")
    s.add_argument("--prompt")
    s.add_argument("--prompt-file")
    s.add_argument("--print", choices=("json", "argv", "sh"), default="json")
    s.set_defaults(fn=cmd_argv)

    s = sub.add_parser("coordinator", help="print the shell line that starts your lean coordinator session")
    s.add_argument("--effort", choices=kitconfig.EFFORTS, default=None,
                   help="default [coordinator] effort, else low; use medium if it starts misrouting")
    s.add_argument("--prompt", help="its first message: prints {\"argv\": [...]} to run, instead of the shell line")
    s.set_defaults(fn=cmd_coordinator)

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

    md = sub.add_parser("mod", help="the control room, a Herdr app mod shipped with the kit")
    msub = md.add_subparsers(dest="mod_cmd")
    s = msub.add_parser("install", help="link it into ~/.config/herdr-app/mods and record where hsk is")
    s.set_defaults(fn=cmd_mod_install)
    s = msub.add_parser("sync", help="install or update it, silently, only where the Herdr app is (the hook)")
    s.set_defaults(fn=cmd_mod_sync)

    # Phase agents, coordinator side.
    ag = sub.add_parser("agent", help="start, wait on, reply to and end the spec agent, planner or idea agent")
    asub = ag.add_subparsers(dest="agent_cmd")
    s = asub.add_parser("start", help="start it with its brief; writes the dispatch file")
    s.add_argument("--role", required=True, choices=("spec", "planner", "idea"))
    s.add_argument("--run", required=True, help="the short name (spec, idea) or the spec prefix (planner)")
    s.add_argument("--brief", required=True)
    s.add_argument("--model")
    s.add_argument("--effort", choices=kitconfig.EFFORTS)
    s.add_argument("--dry-run", action="store_true",
                   help="print the program, model and effort a start would use; start and write nothing")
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
    s.add_argument("--with-plan", action="store_true",
                   help="spec: a small one, to be approved with its plan; it stays a draft until then")
    s.add_argument("--with-spec", action="store_true", help="plan: the yes covers the small draft spec too")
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
    rv = sub.add_parser("review", help="a review round of the spec or plan and its triage, or of one task")
    rsub = rv.add_subparsers(dest="review_cmd")
    s = rsub.add_parser("round", help="start a fresh reviewer, wait, close it; prints the review")
    s.add_argument("round", type=int)
    s.add_argument("--target", required=True, choices=("spec", "plan"))
    s.add_argument("path")
    s.add_argument("--changed", help="round two: the headings changed since round one")
    s.add_argument("--check", metavar="HEADINGS", help="the targeted check of these sections only")
    s.add_argument("--force", action="store_true",
                   help="run plan round 1 even when lint says review_required is false")
    s.add_argument("--timeout", type=int, default=1200)
    s.add_argument("--drafts")
    s.set_defaults(fn=cmd_review_round)
    s = rsub.add_parser("finish", help="triage lines on stdin (B1 accept: why); records the round, moves its files")
    s.add_argument("round", type=int)
    s.add_argument("--check", action="store_true")
    s.add_argument("--drafts")
    s.set_defaults(fn=cmd_review_finish)
    s = rsub.add_parser("task", help="a fresh read-only code review of one task, on the person's word")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--with", dest="with_id", help="an ID of [review.models]; else [review] argv")
    s.add_argument("--timeout", type=int, default=1200)
    s.set_defaults(fn=cmd_review_task)
    s = rsub.add_parser("close", help="mark a task's review as read, so a new one may start")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("k", type=int)
    s.set_defaults(fn=cmd_review_close)
    s = sub.add_parser("bundle", help="every input of a spec or plan review in one read (text)")
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--spec")
    g.add_argument("--plan")
    s.set_defaults(fn=cmd_bundle)
    s = sub.add_parser("busy", help="inside an agent: on while it waits on its own background command, then off")
    s.add_argument("state", choices=("on", "off"))
    s.set_defaults(fn=cmd_busy)
    s = sub.add_parser("submit", help="write a review or triage result (stdin) to --out")
    s.add_argument("--out", required=True)
    s.add_argument("--findings", action="store_true", help="refuse anything but a review as JSON (review/code.md)")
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
    s = sub.add_parser("long", help="run a slow build or test command detached; each call returns within 240 s")
    s.add_argument("--stop", action="store_true",
                   help="end this agent's running jobs and drop its results never handed over")
    s.add_argument("--supervise", help=argparse.SUPPRESS)
    s.add_argument("cmd", nargs=argparse.REMAINDER)
    s.set_defaults(fn=cmd_long)

    # Run.
    for name, fn, h in (("dispatch", cmd_dispatch, "start the task's attempt: fresh agent or hand-over"),
                        ("wait", cmd_wait, "wait for the task's report: done, blocked, dialog, failed"),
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
    s.add_argument("--criteria", metavar="JSON_FILE",
                   help='with --status: the worker\'s own result per acceptance criterion of its brief, '
                        '[{"n": 1, "result": "pass|fail|not_checked", "evidence": "..."}]')
    s.set_defaults(fn=cmd_finish)
    s = sub.add_parser("watch", help="poll waiting PRs without tokens; print the first event that needs you")
    s.add_argument("file")
    s.add_argument("--once", action="store_true", help="poll each PR once, then print an event or pending")
    s.set_defaults(fn=cmd_watch)
    s = sub.add_parser("on-ready", help="run [hooks] on_ready now on a task's PR, even if it already ran")
    s.add_argument("file")
    s.add_argument("id")
    s.set_defaults(fn=cmd_on_ready)
    s = sub.add_parser("report", help="the whole run as one JSON line: groups, tasks, costs and events; read-only")
    s.add_argument("file")
    s.set_defaults(fn=cmd_report)
    s = sub.add_parser("runs", help="every known run as one JSON line, the latest changed first; read-only")
    s.set_defaults(fn=cmd_runs)
    s = sub.add_parser("tick", help="look at the run once, take one step (settle, PR event, dispatch, verify), "
                                    "record it and exit; works outside Herdr (cron, a timer)")
    s.add_argument("file")
    s.set_defaults(fn=cmd_tick)
    s = sub.add_parser("drive", help="repeat the tick step until an event needs the person, the run is finished or "
                                     "it is paused; prints one line; needs no model, so run it in the background")
    s.add_argument("file")
    s.add_argument("--interval", type=float, default=driver.DRIVE_INTERVAL, metavar="SECONDS",
                   help="seconds between steps (default 60)")
    s.set_defaults(fn=cmd_drive)
    for name, fn, h in (("pause", cmd_pause, "pause the run: tick and drive do nothing until resume"),
                        ("stop", cmd_stop, "pause, end the run's live agents, block running tasks, restore "
                                           "branches; with a task ID, end only that task's agent and block it")):
        s = sub.add_parser(name, help=h)
        s.add_argument("file")
        if name == "stop":
            s.add_argument("id", nargs="?")
        s.set_defaults(fn=fn)
    s = sub.add_parser("escalate", help="on the person's word: end a task's agent, reset and dispatch a tier up")
    s.add_argument("file")
    s.add_argument("id")
    s.set_defaults(fn=cmd_escalate)
    s = sub.add_parser("diff", help="what one task changed, as one JSON line; read-only (report.py)")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--files", action="store_true", help="list every changed file, committed work only")
    s.add_argument("--path", help="the patch of one of those files; needs --base and --head")
    s.add_argument("--base", help="the base commit --files gave")
    s.add_argument("--head", help="the head commit --files gave")
    s.set_defaults(fn=cmd_diff)
    s = sub.add_parser("resume", help="lift the pause; with a task ID, unblock it: done after a merge, waiting on "
                                      "an open PR, pending only with no PR")
    s.add_argument("file")
    s.add_argument("id", nargs="?")
    s.set_defaults(fn=cmd_resume)
    s = sub.add_parser("pr-rule", help="run the pr.md rule once in a fresh agent, on a PR whose checks are green")
    s.add_argument("file")
    s.add_argument("id")
    s.set_defaults(fn=cmd_pr_rule)
    s = sub.add_parser("fix", help="one fix round on a PR whose checks or pr.md turn failed, or a person-requested change (--request)")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--yes", action="store_true",
                   help="the person said yes: push to an approved PR, or grant one round past the cap")
    s.add_argument("--note", help="the person's words for the round, passed into its prompt unedited")
    s.add_argument("--request", help="the person's words requesting a change to an open PR, passed into the round's prompt unedited")
    s.set_defaults(fn=cmd_fix)
    s = sub.add_parser("merge", help="merge a ready PR (or enqueue it) after re-checking it on the forge")
    s.add_argument("file")
    s.add_argument("id")
    s.add_argument("--yes", action="store_true", help="the person said yes to merging a PR whose policy is ask")
    s.set_defaults(fn=cmd_merge)
    s = sub.add_parser("answer", help="send the person's answer (stdin) to a task's agent, or resume its saved session; it runs again")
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
        name = os.path.basename(getattr(a, "file", None) or "")
        if name.endswith("-tasks.md"):
            ledger.restore_env(name[:-len("-tasks.md")])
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
