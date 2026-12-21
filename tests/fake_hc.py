#!/usr/bin/env python3
"""A fake `hc` and `herdr-app` for the hsk tests. State and rules live in $FAKE_HC_STATE (JSON).

Terminals: {address: {name, argv, cwd, parent, notify, state, status, kind, msg, turn, labels}}.
`run` takes --no-parent (parent None) and repeated --label k=v (recorded in labels).
Rules: [{"on": "run"|"send", "name": regex, "match": regex on the sent text, "once": bool,
         "status": ..., "turn_add": n, "state": ..., "kind": ..., "msg": ..., "write": [[path, text]],
         "screen": what `read` prints,
         "delay": seconds, "then": [rule effects...]}]
A rule's effects apply at once; with "delay", they apply that many seconds later (checked on every
call), and "then" lists further effects, each with its own delay from the one before.
Names are checked as hc 0.1.18 does: 1 to 32 of a-z 0-9 - _ .
Each call is logged in "log" as {"argv": [...], "unset_id": bool, "busy": [busy markers present]}.
"""

import fcntl
import json
import os
import re
import sys
import time

PATH = os.environ["FAKE_HC_STATE"]


def load():
    with open(PATH) as f:
        return json.load(f)


def save(s):
    tmp = PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, PATH)


NAME = re.compile(r"^[a-z0-9_.-]{1,32}$")


def effect(s, t, e):
    term = s["terminals"].get(t)
    if term is None:
        return
    for path, body in e.get("write", []):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if isinstance(body, dict):
            # An hsk marker: JSON with the time it was written.
            body = json.dumps(dict(body, ts=time.time()))
        with open(path, "w") as f:
            f.write(body)
    for k in ("status", "state", "kind", "msg", "screen"):
        if k in e:
            term[k] = e[k]
    term["turn"] += e.get("turn_add", 0)


def schedule(s, t, e, now):
    steps = [e] + list(e.get("then", []))
    due = now
    for step in steps:
        due += step.get("delay", 0)
        if due <= now:
            effect(s, t, step)
        else:
            s.setdefault("pending", []).append({"term": t, "due": due, "effect": step})


def run_pending(s):
    now = time.time()
    left = []
    for p in sorted(s.get("pending", []), key=lambda p: p["due"]):
        if p["due"] <= now:
            effect(s, p["term"], p["effect"])
        else:
            left.append(p)
    s["pending"] = left


def apply(s, t, on, text=""):
    term = s["terminals"][t]
    for rule in s.get("rules", []):
        if rule.get("on") != on or rule.get("used"):
            continue
        if rule.get("name") and not re.search(rule["name"], term["name"]):
            continue
        if rule.get("match") and not re.search(rule["match"], text):
            continue
        schedule(s, t, rule, time.time())
        if rule.get("once"):
            rule["used"] = True
        return


def new_term(s, name, argv, cwd, parent, notify, labels=None):
    s["n"] = s.get("n", 0) + 1
    t = "f%d" % s["n"]
    s["terminals"][t] = {"name": name, "argv": argv, "cwd": cwd, "parent": parent, "notify": notify,
                         "state": "live", "status": "idle", "kind": None, "msg": None, "turn": 0,
                         "labels": labels or {}}
    apply(s, t, "run", " ".join(argv))  # "match" on a run rule: the argv
    return t


def find(s, ref):
    if ref in s["terminals"]:
        return ref
    for t, v in s["terminals"].items():
        if v["name"] == ref:
            return t
    return None


def main():
    # One call at a time: an unlocked load and save could undo a concurrent call (a removed terminal comes back).
    lock = open(PATH + ".lock", "w")
    fcntl.flock(lock, fcntl.LOCK_EX)  # released when the process exits
    s = load()
    prog = os.path.basename(sys.argv[0])
    args = sys.argv[1:]
    bdir = os.path.join(os.environ.get("XDG_STATE_HOME", ""), "herdr-spec-kit", "busy")
    s.setdefault("log", []).append({"prog": prog, "argv": args, "unset_id": "HC_TERMINAL_ID" not in os.environ,
                                    "busy": sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []})
    s.setdefault("terminals", {})
    run_pending(s)
    me = os.environ.get("HC_TERMINAL_ID")
    out, code = {}, 0
    if prog == "herdr-app":
        if args[:1] == ["ls"]:
            out = {"panes": [{"id": "p0", "terminal": s.get("me", "t0")}]}
        elif args[:2] in (["do", "tab.new"], ["do", "pane.split"]):
            opts = dict(zip(args[2::2], args[3::2]))
            t = new_term(s, opts.get("--name", "pane"), json.loads(opts["--argv"]), opts.get("--folder"), None, True)
            out = {"terminal": t, "tab": "tb-" + t} if args[1] == "tab.new" else {"terminal": t, "pane": "p-" + t}
        else:
            out = {"ok": True}
        save(s)
        print(json.dumps(out))
        return 0
    cmd, rest = args[0], args[1:]
    if cmd == "ls":
        want = dict(rest[i + 1].partition("=")[::2] for i, o in enumerate(rest) if o == "--label")
        out = {"terminals": [{"address": t, "name": v["name"], "state": v["state"]}
                             for t, v in s["terminals"].items() if v["state"] == "live"
                             and all((v.get("labels") or {}).get(k) == x for k, x in want.items())]}
    elif cmd == "run":
        i = rest.index("--")
        opts, argv = rest[:i], rest[i + 1:]
        name = opts[opts.index("--name") + 1] if "--name" in opts else "x"
        if not NAME.match(name):
            save(s)
            print('bad name "%s": use 1-32 of a-z 0-9 - _ .' % name, file=sys.stderr)
            return 1
        cwd = opts[opts.index("--cwd") + 1] if "--cwd" in opts else None
        parent = opts[opts.index("--parent") + 1] if "--parent" in opts else me
        if "--no-parent" in opts:
            parent = None
        labels = dict(opts[i + 1].partition("=")[::2] for i, o in enumerate(opts) if o == "--label")
        t = new_term(s, name, argv, cwd, parent, "--no-notify" not in opts, labels)
        out = {"address": t, "name": name, "state": "live", "turn": 0}
    elif cmd == "get":
        ref = rest[0]
        if ref == me:
            out = {"state": "live", "labels": {"herdr.space": "s1"}, "turn": 0, "status": {"state": "working"}}
        else:
            t = find(s, ref)
            if t is None:
                print("no terminal %s" % ref, file=sys.stderr)
                code = 1
            else:
                v = s["terminals"][t]
                st = {"state": v["status"]}
                if v.get("kind"):
                    st.update(kind=v["kind"], msg=v.get("msg"))
                out = {"address": t, "state": v["state"], "status": st, "turn": v["turn"], "labels": {}}
    elif cmd == "wait":
        t = find(s, rest[0])
        if t is None:
            code = 1
        else:
            v = s["terminals"][t]
            out = {"reason": "exited" if v["state"] != "live" else "status", "status": v["status"], "turn": v["turn"]}
    elif cmd == "send":
        words = [a for a in rest if a not in ("--json", "--")]
        t = find(s, words[0])
        text = words[1] if len(words) > 1 else ""
        if t is None:
            code = 1
        else:
            v = s["terminals"][t]
            before = v["turn"]
            s.setdefault("sent", []).append({"term": t, "text": text, "raw": "HC_TERMINAL_ID" not in os.environ})
            apply(s, t, "send", text)
            out = {"started": True, "status": v["status"], "turn": before}
    elif cmd == "kill":
        t = find(s, rest[0])
        if t:
            s["terminals"][t]["state"] = "finished"
        out = {"reason": "killed"}
    elif cmd == "rm":
        t = find(s, rest[0])
        if t:
            s.setdefault("removed", []).append(t)
            del s["terminals"][t]
        out = {"removed": t}
    elif cmd == "read":
        save(s)
        t = find(s, rest[0])
        screen = s["terminals"][t].get("screen") if t else None
        print(screen or "screen of %s\nlast line" % rest[0])
        return 0
    save(s)
    if out:
        print(json.dumps(out))
    return code


if __name__ == "__main__":
    sys.exit(main())
