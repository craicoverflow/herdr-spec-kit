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
import json
import os
import shlex
import sys
import uuid

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(1, os.path.join(HERE, "..", "..", "review", "scripts"))

import adapters  # noqa: E402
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


if __name__ == "__main__":
    sys.exit(main())
