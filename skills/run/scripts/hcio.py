"""Starting, waiting on and ending agents with hc (and herdr-app for tabs and panes).

One wake per event: the wait loops here on every non-final return (working, startup idle, an early
return on a message, check-ins) and comes back only on a report file, a dialog, an exit, a silent
turn end after the one nudge, or the cap. Facts from docs/spike-results.md: `hc wait` returns at a
Claude child's turn end with its file written (probe 3), returns at once at startup idle (probe 3),
and `/clear` or `/effort` must be sent without HC_TERMINAL_ID (V1). Standard library only.
"""

import json
import os
import re
import shutil
import subprocess
import time


class HcError(Exception):
    pass


def poll():
    return float(os.environ.get("HSK_POLL", "2"))


def norm_name(name):
    """A name hc 0.1.18 accepts: 1 to 32 of a-z 0-9 - _ . (it refused "Spec-ABC-123-x" live)."""
    n = re.sub(r"[^a-z0-9_.-]+", "-", (name or "").lower()).strip("-.")[:32].rstrip("-.")
    return n or "agent"


def busy_path(key):
    """The busy marker of an agent: while it exists the agent has ended its turn on purpose, to let a
    background command of its own run (a review round), so a turn end is not a silent end.
    key: the session id the agent was started with. Both sides know it (the agent as $HSK_BUSY, the
    coordinator from the tasks or dispatch file), in hc and tab mode alike."""
    base = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(base, "herdr-spec-kit", "busy", re.sub(r"[^A-Za-z0-9_.-]", "-", key))


def set_busy(key, on, pid=None):
    """pid: a process that lives while the agent is busy; once it is gone the marker is stale."""
    path = busy_path(key)
    if on:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump({"pid": pid, "ts": time.time()}, f)
    else:
        try:
            os.unlink(path)
        except OSError:
            pass


def pid_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True
    return True


def busy(key):
    """Whether the marker is there and its process (if it named one) still runs. The caller's
    timeout stays the backstop for a marker that is never cleared."""
    if not key:
        return False
    path = busy_path(key)
    try:
        with open(path, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        return os.path.exists(path)
    pid = m.get("pid") if isinstance(m, dict) else None
    if isinstance(pid, int) and not pid_alive(pid):
        set_busy(key, False)
        return False
    return True


def call(args, unset_id=False, timeout=None):
    """(exit code, parsed JSON or {"text": ...}, stderr)."""
    env = dict(os.environ)
    if unset_id:
        env.pop("HC_TERMINAL_ID", None)
    try:
        p = subprocess.run(args, capture_output=True, text=True, env=env, timeout=timeout,
                           stdin=subprocess.DEVNULL)
    except FileNotFoundError:
        raise HcError("%s is not on PATH" % args[0])
    except subprocess.TimeoutExpired:
        return 124, {}, "timed out"
    data = {}
    if p.stdout.strip():
        try:
            data = json.loads(p.stdout)
        except ValueError:
            data = {"text": p.stdout}
    if not isinstance(data, dict):
        data = {"value": data}
    return p.returncode, data, p.stderr.strip()


def hc(*args, unset_id=False, check=True, timeout=None):
    code, data, err = call(["hc"] + list(args), unset_id=unset_id, timeout=timeout)
    if check and code != 0:
        raise HcError("hc %s: %s" % (args[0], err or data.get("error") or "exit %d" % code))
    return data


def me(optional=False):
    """This terminal's address. optional: None outside Herdr (a cron job or timer running hsk tick)."""
    t = os.environ.get("HC_TERMINAL_ID")
    if not t:
        if optional:
            return None
        raise HcError("not in Herdr: HC_TERMINAL_ID is not set")
    return t


def herdr_app(*args):
    if not shutil.which("herdr-app"):
        raise HcError("herdr-app is not on PATH: set [layout] agent_tabs = false, or install it")
    code, data, err = call(["herdr-app", "do"] + list(args))
    if code != 0:
        raise HcError("herdr-app %s: %s" % (args[0], err or "exit %d" % code))
    return data


def state(term):
    """(live, status state, status kind, status msg, turn) from `hc get`."""
    code, g, _ = call(["hc", "get", term, "--json"])
    if code != 0 or not g:
        return False, None, None, None, 0
    st = g.get("status")
    if isinstance(st, dict):
        s, kind, msg = st.get("state"), st.get("kind"), st.get("msg")
    else:
        s, kind, msg = st, None, None
    return g.get("state") == "live", s, kind, msg, g.get("turn") or 0


def alive(term):
    return bool(term) and state(term)[0]


def labelled(label):
    """The addresses of live terminals carrying label k=v (`hc ls --label`)."""
    code, data, err = call(["hc", "ls", "--json", "--label", label])
    if code != 0:
        raise HcError("hc ls: %s" % (err or "exit %d" % code))
    return [t["address"] for t in data.get("terminals") or [] if t.get("address")]


def screen(term, lines=30):
    code, data, _ = call(["hc", "read", term, "--lines", str(lines)])
    text = data.get("text") if isinstance(data, dict) else None
    return "\n".join((text or "").rstrip().splitlines()[-lines:])


CODE_MODE_ON = "Code Mode (experimental) is on"
CODE_MODE_OFF = ("Code Mode (experimental) isn't available", "Code Mode (experimental) will be on after",
                 "Code Mode is on, but this session isn't using it", "which is off here")


def code_mode_banner(term, lines=200):
    """What Claude Code's start banner says about Code Mode: "on", ("off", line) or None (not seen)."""
    text = screen(term, lines)
    for line in text.splitlines():
        line = line.strip(" ⚠∷\t")
        if line.startswith(CODE_MODE_ON):
            return "on"
        if any(m in line for m in CODE_MODE_OFF):
            return ("off", line)
    return None


def space_id():
    g = hc("get", me(), "--json")
    labels = g.get("labels") or {}
    space = labels.get("herdr.space")
    if not space:
        raise HcError("no herdr.space label on %s: not in a Herdr space" % me())
    return space


def own_pane():
    """This terminal's pane id. [verify] the shape of `herdr-app ls --json` (not installed where this
    was written): a "panes" list whose items name their "terminal" and "id"."""
    if not shutil.which("herdr-app"):
        raise HcError("herdr-app is not on PATH: set [layout] agent_tabs = false, or install it")
    code, data, err = call(["herdr-app", "ls", "--json"])
    if code != 0:
        raise HcError("herdr-app ls: %s" % err)
    t = me()
    for pane in data.get("panes") or []:
        if pane.get("terminal") == t:
            return pane.get("id") or pane.get("pane")
    raise HcError("no pane of %s in herdr-app ls" % t)


def start(argv, name, cwd, mode="hc", notify=True, keep=True, outlive=False, label=None):
    """Start an agent: mode "hc" (a child of this terminal), "tab" (a tab in this space) or "pane"
    (beside this terminal's pane). Returns {"term", "tab"?, "pane"?}.

    Outside Herdr (no HC_TERMINAL_ID) it is always an `hc run` with --no-parent, tagged with `label`
    (k=v, say hsk.run=<prefix>) in place of a parent, so nothing raises for the missing ID."""
    name = norm_name(name)
    parent = me(optional=True)
    if parent is None:
        mode = "hc"
    if mode == "tab":
        r = herdr_app("tab.new", "--space", space_id(), "--name", name, "--folder", cwd, "--focus", "false",
                      "--argv", json.dumps(argv))
        return {"term": r.get("terminal"), "tab": r.get("tab")}
    if mode == "pane":
        r = herdr_app("pane.split", "--direction", "right", "--pane", own_pane(), "--argv", json.dumps(argv))
        return {"term": r.get("terminal"), "pane": r.get("pane")}
    args = ["run", "--bg", "--json", "--cwd", cwd, "--name", name]
    if parent is None:
        args.append("--no-parent")
        if label:
            args += ["--label", label]
    else:
        args += ["--parent", parent]
    if keep:
        args.append("--keep")
    if outlive and parent is not None:
        args.append("--outlive-parent")
    if not notify:
        args.append("--no-notify")
    r = hc(*(args + ["--"] + list(argv)))
    if not r.get("address"):
        raise HcError("hc run gave no address")
    return {"term": r["address"]}


def confirm_start(term, since_turn=0, seconds=None):
    """Whether the agent took its first message: "started", "dialog", "exited" or "no-start"."""
    seconds = float(os.environ.get("HSK_START_SECONDS", "60")) if seconds is None else seconds
    end = time.time() + seconds
    while True:
        live, s, kind, msg, turn = state(term)
        if not live:
            return "exited", None
        if s == "blocked":
            return "dialog", {"kind": kind, "msg": msg}
        if s == "working" or turn > since_turn:
            return "started", None
        if time.time() >= end:
            return "no-start", None
        time.sleep(poll())


def end(term, tab=None, pane=None):
    """Close the tab or pane first (if any), then kill, wait 10 and remove the terminal."""
    if tab and shutil.which("herdr-app"):
        call(["herdr-app", "do", "tab.close", "--id", tab, "--confirmed", "true"])
    if pane and shutil.which("herdr-app"):
        call(["herdr-app", "do", "pane.close", "--pane", pane])
    if not term:
        return
    call(["hc", "kill", term])
    call(["hc", "wait", term, "--timeout", "10"])
    code, data, err = call(["hc", "rm", term])
    if code != 0 and "still running" in (err + json.dumps(data)):
        time.sleep(min(5, poll() * 2.5))
        call(["hc", "rm", term])


def send(term, text, raw=False):
    """Type text into a terminal. raw: without the <hc from> wrapper, so a slash command runs (V1).
    Returns the turn read just before sending: the message's turn ends when the count passes it."""
    before = state(term)[4]
    hc("send", term, "--json", "--", text, unset_id=raw)
    return before


def wait_report(term, deadline, since_turn, report, nudge=None, check=None, busy_key=None, allow_dialog=False):
    """Wait until report() gives a result, or an event that needs the caller.

    report(): None, or the report (a dict) once its file is in place.
    nudge: text sent once on a silent turn end; a second silent end is a failure.
    check(): None, or an event dict raised while waiting (the live budget check).
    busy_key: the agent's busy marker key (its start session id), or None.
    allow_dialog: wait through a permission dialog for the person to answer it, up to the deadline.
    Returns a dict with "event": the report's, or dialog, exited, silent, timeout."""
    nudged = False
    seen_file_at = None
    while True:
        r = report()
        live, s, kind, msg, turn = state(term)
        if r is None and live and busy(busy_key):
            # The agent ended its turn to wait on its own background command: not silent. A turn end
            # counts again only after the marker is gone and a new turn has ended.
            since_turn = max(since_turn, turn)
            if s == "blocked" and not allow_dialog:
                return {"event": "dialog", "kind": kind, "msg": msg, "screen": screen(term)}
            if time.time() >= deadline:
                return {"event": "timeout"}
            time.sleep(min(poll(), max(0.0, deadline - time.time())))
            continue
        if r is not None and (s != "working" or not live):
            return r
        if r is not None and s == "working":
            # A file is there but the turn goes on: a CLI whose status may not reach hc. Accept it
            # once it has stayed for a few polls.
            seen_file_at = seen_file_at or time.time()
            if time.time() - seen_file_at > poll() * 3:
                return r
        if not live:
            return {"event": "exited"}
        if s == "blocked" and not allow_dialog:
            return {"event": "dialog", "kind": kind, "msg": msg, "screen": screen(term)}
        if s in ("done", "idle") and turn > since_turn and r is None:
            # The report may have landed between report() and state(): look once more.
            r = report()
            if r is not None:
                return r
            if busy(busy_key):
                continue
            if nudge and not nudged:
                since_turn = send(term, nudge)
                nudged = True
                if confirm_start(term, since_turn)[0] == "no-start":
                    return {"event": "silent", "turn": turn}
                continue
            return {"event": "silent", "turn": turn}
        if check:
            ev = check()
            if ev:
                return ev
        left = deadline - time.time()
        if left <= 0:
            return {"event": "timeout"}
        if s in ("idle", "done", "blocked") or s is None:  # blocked: only with allow_dialog
            # Startup idle returns at once (probe 3), as does a finished turn not yet advanced.
            time.sleep(min(poll(), left))
            continue
        call(["hc", "wait", term, "--json", "--timeout", str(int(max(1, min(left, 300))))])
