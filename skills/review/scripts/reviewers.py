#!/usr/bin/env python3
"""Picks the reviewer command for a review round, and records what each round did.

  reviewers.py info --round N                    which reviewer runs round N
  reviewers.py argv --round N --prompt-file F    its argv, with the prompt in place, as JSON
  reviewers.py record ...                        log a finished round and archive its files

Exit codes: 0 ok, 2 bad config or arguments, 3 no TOML parser (Python 3.11+ or tomli).
"""

import argparse
import datetime
import json
import os
import re
import shutil
import sys

PLACEHOLDER = "{prompt}"
DEFAULT_ARGV = ["claude", "--model", "sonnet", "--effort", "medium"]
# The `cost` presets that change it (kitconfig.PRESETS holds every role's).
COST_ARGV = {"lean": ["claude", "--model", "sonnet", "--effort", "low"],
             "quality": ["claude", "--model", "opus", "--effort", "medium"]}
DEFAULT_CONFIG = "~/.config/herdr-spec-kit/config.toml"
TRIAGE_LINE = re.compile(r"^([BS])\d+ (accept|reject): \S")


class ConfigError(Exception):
    pass


class NoTomlParser(Exception):
    pass


def check_argv(argv, where):
    if not isinstance(argv, list) or not argv or not all(isinstance(a, str) for a in argv):
        raise ConfigError("%s must be a non-empty list of strings" % where)
    if not argv[0]:
        raise ConfigError("%s: the first item is the program and cannot be empty" % where)
    if PLACEHOLDER in argv[0]:
        raise ConfigError("%s: the first item is the program and cannot hold %s"
                          % (where, PLACEHOLDER))
    if sum(a.count(PLACEHOLDER) for a in argv) > 1:
        raise ConfigError("%s has %s more than once" % (where, PLACEHOLDER))


def reviewers(config):
    """(fallback, rounds) from a parsed config, every entry validated.

    Each entry is {"argv", "label", "source"}. rounds is empty when the config has none.
    """
    review = config.get("review", {})
    if not isinstance(review, dict):
        raise ConfigError("review must be a table: [review]")
    argv = review.get("argv", COST_ARGV.get(str(config.get("cost")), DEFAULT_ARGV))
    check_argv(argv, "review.argv")
    # Plan and code reviews append the prompt to review.argv themselves, without this script.
    if any(PLACEHOLDER in a for a in argv):
        raise ConfigError("review.argv cannot hold %s: plan and code reviews would pass it as "
                          "text. Put it in a [[review.rounds]] entry" % PLACEHOLDER)
    fallback = {"argv": list(argv), "label": argv[0], "source": "review.argv"}

    entries = review.get("rounds", [])
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ConfigError("review.rounds must be a list of tables: [[review.rounds]]")
    rounds = []
    for i, entry in enumerate(entries):
        where = "review.rounds[%d] (round %d)" % (i, i + 1)
        if "argv" not in entry:
            raise ConfigError("%s has no argv" % where)
        check_argv(entry["argv"], where + ".argv")
        label = entry.get("label", entry["argv"][0])
        # The label is passed back to `record` inside single quotes.
        if not isinstance(label, str) or not label or "'" in label or "\n" in label:
            raise ConfigError("%s.label must be a non-empty one-line string with no '" % where)
        rounds.append({"argv": list(entry["argv"]), "label": label,
                       "source": "review.rounds[%d]" % i})
    return fallback, rounds


def resolve(config, number):
    """The reviewer for round `number` (from 1). Rounds past the list reuse its last entry."""
    if number < 1:
        raise ConfigError("the round number starts at 1")
    fallback, rounds = reviewers(config)
    if not rounds:
        return fallback
    return rounds[min(number, len(rounds)) - 1]


def build_argv(argv, prompt):
    """argv with the prompt in place of {prompt}, or appended when there is no placeholder."""
    if any(PLACEHOLDER in a for a in argv):
        return [a.replace(PLACEHOLDER, prompt) for a in argv]
    return list(argv) + [prompt]


def env_config():
    """The coordinator's parsed config, which every agent the kit starts carries in HSK_CONFIG_JSON so
    it needs no TOML reader (Python 3.9, 3.10); None when unset."""
    raw = os.environ.get("HSK_CONFIG_JSON")
    if not raw:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        raise ConfigError("HSK_CONFIG_JSON is not JSON")
    if not isinstance(data, dict):
        raise ConfigError("HSK_CONFIG_JSON is not a JSON object")
    return data


def load_config(path, explicit=False):
    """The parsed config file, or {} when there is none. Without an explicit --config, the config in
    HSK_CONFIG_JSON comes first."""
    data = None if explicit else env_config()
    if data is not None:
        return data
    if not os.path.exists(path):
        return {}
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise NoTomlParser("reading %s needs Python 3.11+ or the tomli package" % path)
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise ConfigError("cannot read %s: %s" % (path, e))


def log_dir():
    """Outside any spec folder, so a later reviewer does not come across earlier findings."""
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "herdr-spec-kit", "reviews")


def read_triage(path):
    counts = {kind: {"accept": 0, "reject": 0} for kind in ("blockers", "suggestions")}
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            m = TRIAGE_LINE.match(line)
            if not m:
                raise ConfigError("%s line %d: expected 'B1 accept: <reason>' or "
                                  "'S1 reject: <reason>'" % (path, n))
            counts["blockers" if m.group(1) == "B" else "suggestions"][m.group(2)] += 1
    return counts


def record(a):
    """Append one line to the log and move the round's review and triage files beside it."""
    if not a.name or os.path.basename(a.name) != a.name or a.name.startswith("."):
        raise ConfigError("--name is a spec name, not a path")
    if a.round < 1:
        raise ConfigError("the round number starts at 1")
    if a.status == "ok" and not (a.review and a.triage):
        raise ConfigError("an ok round needs --review and --triage")
    files = [(kind, path) for kind, path in (("review", a.review), ("triage", a.triage)) if path]
    for _, path in files:
        if not os.path.isfile(path):
            raise ConfigError("no such file: %s" % path)
        # These files get moved, so never take one from anywhere else, such as the spec itself.
        if os.path.basename(os.path.dirname(os.path.abspath(path))) != ".drafts":
            raise ConfigError("%s is not in a .drafts folder" % path)
    # Everything is checked before anything moves.
    counts = read_triage(a.triage) if a.triage else {}

    now = datetime.datetime.now(datetime.timezone.utc)
    entry = {"time": now.strftime("%Y-%m-%dT%H:%M:%SZ"), "folder": os.getcwd(), "spec": a.name,
             "round": a.round, "check": a.check, "label": a.label, "program": a.program,
             "status": a.status}
    entry.update(counts)
    base = log_dir()
    dest = os.path.join(base, a.name)
    os.makedirs(dest, exist_ok=True)
    stem = "%s-round-%d%s" % (now.strftime("%Y%m%dT%H%M%S%fZ"), a.round,
                              "-check" if a.check else "")
    for kind, path in files:
        entry[kind] = os.path.join(dest, "%s-%s.md" % (stem, kind))
        shutil.move(path, entry[kind])
    log = os.path.join(base, "log.jsonl")
    with open(log, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return {"log": log, "entry": entry}


def main(argv=None):
    p = argparse.ArgumentParser(prog="reviewers.py", description=__doc__.split("\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    for name in ("info", "argv"):
        s = sub.add_parser(name)
        s.add_argument("--round", type=int, required=True)
        s.add_argument("--config")
        if name == "argv":
            s.add_argument("--prompt-file", required=True)
    s = sub.add_parser("record")
    s.add_argument("--name", required=True)
    s.add_argument("--round", type=int, required=True)
    s.add_argument("--check", action="store_true", help="the targeted check, not a full round")
    s.add_argument("--label", required=True)
    s.add_argument("--program", required=True)
    s.add_argument("--status", choices=("ok", "failed"), required=True)
    s.add_argument("--review")
    s.add_argument("--triage")
    a = p.parse_args(argv)

    try:
        if a.command == "record":
            out = record(a)
        else:
            reviewer = resolve(load_config(os.path.expanduser(a.config or DEFAULT_CONFIG), bool(a.config)),
                               a.round)
            if a.command == "info":
                out = {"round": a.round, "label": reviewer["label"],
                       "program": reviewer["argv"][0], "source": reviewer["source"]}
            else:
                with open(a.prompt_file, encoding="utf-8") as f:
                    prompt = f.read().strip()
                if not prompt:
                    raise ConfigError("%s is empty" % a.prompt_file)
                out = build_argv(reviewer["argv"], prompt)
    except NoTomlParser as e:
        print("reviewers: %s" % e, file=sys.stderr)
        return 3
    except (ConfigError, OSError) as e:
        print("reviewers: %s" % e, file=sys.stderr)
        return 2
    print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
