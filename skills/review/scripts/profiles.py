#!/usr/bin/env python3
"""Finds user-written profile files and matches them to a spec by tag, and lists check cards.

  profiles.py list [--config F] [--cwd D]
  profiles.py match (--spec FILE | --tags a,b) [--config F] [--cwd D]
  profiles.py show --spec FILE --section Spec|Review|Plan|Build [--config F] [--cwd D]
  profiles.py checks --repo R --paths a,b [--tags t,u] [--verified-edge] [--config F] [--cwd D]
  profiles.py checks lint|approve NAME [--config F] [--cwd D]

A profile is a .md file under the profile dirs (searched recursively, hidden folders skipped)
whose frontmatter has `type: profile` and a `tags` list. Profile dirs come from `[profiles] dirs`
in the config; unset means ~/.config/herdr-spec-kit/profiles/ and profiles/ in the current folder.

A check card is <kb>/checks/<name>.md with `type: check`; <kb> is `[kb] dir` in the config, else
~/.config/herdr-spec-kit/kb/. `checks` lists the approved cards for a repo (host/org/name), ranked
repo+path, repo (card without paths), then possible (shares a tag only). --repo also takes a
folder, resolved from its `origin` remote.

Each match carries its `evidence` from <kb>/history.jsonl, a `level` and a merge `advice`. Evidence
only lowers the card's `merge_advice`.

`checks approve` lints a card, sets `status: approved` and pins its script's sha256. The lint checks
each script line against the `[kb] deny` regexes (default none): a heuristic, not a guarantee.

Exit codes: 0 ok, 1 usage error or unreadable spec/config.
"""

import argparse
import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
import tempfile
import urllib.parse

DEFAULT_CONFIG = "~/.config/herdr-spec-kit/config.toml"
DEFAULT_KB = "~/.config/herdr-spec-kit/kb"
RANKS = ("repo+path", "repo", "possible")
MERGE = ("never", "ask", "auto")
STATUSES = ("draft", "approved", "retired")
SECTIONS = ("Spec", "Review", "Plan", "Build")


class Error(Exception):
    pass


def load_config(path, explicit=False):
    """The parsed config, or {} when there is none. Without an explicit --config, the coordinator's
    config in HSK_CONFIG_JSON (every agent the kit starts has it) comes first: no TOML reader needed."""
    raw = None if explicit else os.environ.get("HSK_CONFIG_JSON")
    if raw:
        try:
            data = json.loads(raw)
        except ValueError:
            raise Error("HSK_CONFIG_JSON is not JSON")
        if not isinstance(data, dict):
            raise Error("HSK_CONFIG_JSON is not a JSON object")
        return data
    if not os.path.exists(path):
        return {}
    try:
        import tomllib
    except ImportError:
        try:
            import tomli as tomllib
        except ImportError:
            raise Error("reading %s needs Python 3.11+ or the tomli package" % path)
    try:
        with open(path, "rb") as f:
            return tomllib.load(f)
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise Error("cannot read %s: %s" % (path, e))


def profile_dirs(config, cwd):
    section = config.get("profiles", {})
    dirs = section.get("dirs") if isinstance(section, dict) else None
    if dirs is None:
        return [os.path.expanduser("~/.config/herdr-spec-kit/profiles"),
                os.path.join(cwd, "profiles")]
    if not isinstance(dirs, list) or not all(isinstance(d, str) for d in dirs):
        raise Error("profiles.dirs must be a list of strings")
    return [os.path.join(cwd, os.path.expanduser(d)) for d in dirs]


def frontmatter(text):
    """({key: str or list}, body) from simple ---delimited frontmatter."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        return {}, text
    meta, key = {}, None
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z_][\w-]*):\s*(.*)$", line)
        if m:
            key, val = m.group(1), m.group(2).strip()
            if val.startswith("[") and val.endswith("]"):
                meta[key] = [v.strip().strip("'\"") for v in val[1:-1].split(",") if v.strip()]
            elif val == "":
                meta[key] = []
            else:
                meta[key] = val.strip("'\"")
        elif key is not None and re.match(r"^\s*-\s+", line) and isinstance(meta.get(key), list):
            meta[key].append(re.sub(r"^\s*-\s+", "", line).strip().strip("'\""))
    return meta, "\n".join(lines[end + 1:])


def norm(tag):
    return tag.strip().lstrip("#").strip().lower()


def tags_of(meta):
    tags = meta.get("tags", [])
    if isinstance(tags, str):
        tags = [tags] if tags else []
    return [t for t in tags if norm(t)]


def discover(dirs):
    found = []
    for d in dirs:
        if not os.path.isdir(d):
            continue
        for root, subdirs, files in os.walk(d):
            subdirs[:] = sorted(s for s in subdirs if not s.startswith("."))
            for name in sorted(files):
                if not name.endswith(".md"):
                    continue
                path = os.path.join(root, name)
                try:
                    with open(path, encoding="utf-8") as f:
                        text = f.read()
                except (OSError, UnicodeDecodeError):
                    continue
                meta, body = frontmatter(text)
                if meta.get("type") != "profile":
                    continue
                desc = meta.get("description", "")
                found.append({"file": name, "path": os.path.abspath(path),
                              "tags": tags_of(meta),
                              "description": desc if isinstance(desc, str) else "",
                              "_body": body})
    return found


def spec_tags(path):
    try:
        with open(path, encoding="utf-8") as f:
            meta, _ = frontmatter(f.read())
    except (OSError, UnicodeDecodeError) as e:
        raise Error("cannot read spec %s: %s" % (path, e))
    return tags_of(meta)


def match(profiles, tags):
    wanted = {norm(t) for t in tags}
    hits = [p for p in profiles if wanted & {norm(t) for t in p["tags"]}]
    have = {norm(t) for p in profiles for t in p["tags"]}
    unmatched = [t for t in tags if norm(t) not in have]
    return hits, unmatched


def section(body, name):
    out, inside = [], False
    for line in body.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip().lower() == name.lower()
            continue
        if inside:
            out.append(line)
    return "\n".join(out).strip() if inside else None


def kb_dir(config):
    section = config.get("kb", {})
    d = section.get("dir") if isinstance(section, dict) else None
    if d and not isinstance(d, str):
        raise Error("kb.dir must be a string")
    return os.path.expanduser(d or DEFAULT_KB)


def as_list(value):
    if isinstance(value, str):
        return [value] if value else []
    return value or []


def read_card(kb, name):
    """The check card <kb>/checks/<name>.md, or None when there is no readable card of that name."""
    path = os.path.abspath(os.path.join(kb, "checks", name + ".md"))
    try:
        with open(path, encoding="utf-8") as f:
            meta, body = frontmatter(f.read())
    except (OSError, UnicodeDecodeError):
        return None
    if meta.get("type") != "check":
        return None
    card = {"name": name, "path": path, "steps": body.strip()}
    for key in ("status", "when", "run", "merge_advice", "sha256"):
        value = meta.get(key, "")
        card[key] = value if isinstance(value, str) else ""
    for key in ("repos", "paths", "params"):
        card[key] = as_list(meta.get(key))
    card["tags"] = tags_of(meta)
    return card


def cards(kb):
    try:
        files = os.listdir(os.path.join(kb, "checks"))
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Error("cannot read %s: %s" % (kb, e))
    found = (read_card(kb, f[:-3]) for f in sorted(files) if f.endswith(".md"))
    return [c for c in found if c]


def glob_regex(glob):
    """`*` and `?` stay within one path segment; `**` crosses any number of them, including none."""
    out, i = [], 0
    while i < len(glob):
        at_start = i == 0 or glob[i - 1] == "/"
        if at_start and glob.startswith("**/", i):
            out.append("(?:[^/]*/)*")
            i += 3
        elif glob[i:] == "/**":
            out.append("(?:/.*)?")
            i += 3
        elif glob.startswith("**", i):
            out.append(".*")
            i += 2
        else:
            out.append({"*": "[^/]*", "?": "[^/]"}.get(glob[i]) or re.escape(glob[i]))
            i += 1
    return "".join(out)


def path_matches(glob, path):
    """Whether a card glob matches a path. A folder (`x/`) or wildcard path matches when the glob
    could match a file under it: their literal prefixes agree."""
    if path.endswith("/") or re.search(r"[*?\[]", path):
        a = re.split(r"[*?\[]", path)[0]
        b = re.split(r"[*?]", glob)[0]
        n = min(len(a), len(b))
        return a[:n] == b[:n]
    return re.fullmatch(glob_regex(glob), path) is not None


def norm_repo(repo):
    repo = repo.strip().lower().rstrip("/")
    return repo[:-4] if repo.endswith(".git") else repo


def url_repo(url):
    """host/org/name from a git remote URL (scp-like, ssh:// or https://), or None."""
    if "://" in url:
        parts = urllib.parse.urlsplit(url)
        host, path = parts.hostname, parts.path
    else:
        m = re.match(r"^(?:[^@/]+@)?([^/:]+):(.+)$", url)
        host, path = m.groups() if m else (None, "")
    path = norm_repo(path.strip("/"))
    return "%s/%s" % (host.lower(), path) if host and path else None


def resolve_repo(repo, cwd):
    """A folder becomes the repo of its `origin` remote; anything else is already host/org/name."""
    folder = os.path.join(cwd, os.path.expanduser(repo))
    if not os.path.isdir(folder):
        return repo
    try:
        r = subprocess.run(["git", "-C", folder, "remote", "get-url", "origin"],
                           capture_output=True, text=True)
    except OSError as e:
        raise Error("cannot run git: %s" % e)
    found = url_repo(r.stdout.strip()) if r.returncode == 0 else None
    if not found:
        raise Error("no usable origin remote in %s" % repo)
    return found


def match_cards(found, repo, paths, tags):
    """The approved cards for a repo, paths and tags, each with its `rank`, best first."""
    repo = norm_repo(repo)
    wanted = {norm(t) for t in tags}
    hits = []
    for c in found:
        if c["status"] != "approved":
            continue
        if repo in {norm_repo(r) for r in c["repos"]}:
            if not c["paths"]:
                rank = "repo"
            elif any(path_matches(g, p) for g in c["paths"] for p in paths):
                rank = "repo+path"
            else:
                continue
        elif wanted & {norm(t) for t in c["tags"]}:
            rank = "possible"
        else:
            continue
        hits.append(dict(c, rank=rank))
    return sorted(hits, key=lambda c: (RANKS.index(c["rank"]), c["name"]))


def history(kb):
    """The rows of <kb>/history.jsonl, skipping blank and malformed lines."""
    path = os.path.join(kb, "history.jsonl")
    try:
        with open(path, "rb") as f:
            lines = f.read().splitlines()
    except FileNotFoundError:
        return []
    except OSError as e:
        raise Error("cannot read %s: %s" % (path, e))
    rows = []
    for line in lines:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


def append_history(kb, row):
    """Add one row to <kb>/history.jsonl, under an exclusive lock on the file."""
    path = os.path.join(kb, "history.jsonl")
    data = (json.dumps(row) + "\n").encode("utf-8")
    try:
        os.makedirs(kb, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            os.write(fd, data)
        finally:
            os.close(fd)  # releases the lock
    except OSError as e:
        raise Error("cannot write %s: %s" % (path, e))


def evidence(kb, card_name):
    """The card's track record. A task is proven by a `before` fail and an `after` pass."""
    rows = [r for r in history(kb) if r.get("card") == card_name]
    seen = {("before", "fail"): set(), ("after", "pass"): set()}
    for r in rows:
        key = (r.get("phase"), r.get("result"))
        if key in seen:
            seen[key].add(json.dumps([r.get(k) for k in ("tasks_file", "task", "pr")]))
    kinds = [(r.get("phase"), r.get("result")) for r in rows]
    after = [result for phase, result in kinds if phase == "after" and result in ("pass", "fail")]
    return {"runs": len(rows),
            "before_fail": kinds.count(("before", "fail")),
            "after_pass": after.count("pass"),
            "after_fail": after.count("fail"),
            "unknown": sum(result == "unknown" for _, result in kinds),
            "proven_tasks": len(seen["before", "fail"] & seen["after", "pass"]),
            "last5_fail": after[-5:].count("fail")}


def level(ev):
    return "proven" if ev["proven_tasks"] else "approved, unproven"


def advice(card, ev, verified_edge):
    """The card's merge_advice, lowered to `ask` when `auto` is not earned."""
    said = card["merge_advice"]
    if said == "never":
        return {"merge": "never", "reason": "card says never"}
    why = []
    if said != "auto":
        why.append("card says ask" if said in MERGE else "card has no valid merge_advice")
    else:
        if not ev["proven_tasks"]:
            why.append("card is not proven")
        if not verified_edge:
            why.append("no later task needs this one @verified")
    if ev["last5_fail"]:
        why.append("%d fail in the last 5 after-merge runs" % ev["last5_fail"])
    if why:
        return {"merge": "ask", "reason": "; ".join(why)}
    return {"merge": "auto",
            "reason": "card says auto, is proven and a later task needs this one @verified"}


def deny_list(config):
    """The `[kb] deny` regexes, each checked to compile."""
    section = config.get("kb", {})
    deny = section.get("deny", []) if isinstance(section, dict) else []
    if not isinstance(deny, list) or not all(isinstance(d, str) for d in deny):
        raise Error("kb.deny must be a list of strings")
    for pattern in deny:
        try:
            re.compile(pattern)
        except re.error as e:
            raise Error("bad kb.deny regex %r: %s" % (pattern, e))
    return deny


def script_lines(text):
    """(line number, line) of a script, with backslash continuations joined to their first line."""
    start, held = 0, ""
    for n, line in enumerate(text.split("\n"), 1):
        line = line.rstrip("\r")
        start = start or n
        if line.endswith("\\"):
            held += line[:-1]
            continue
        yield start, held + line
        start, held = 0, ""
    if held:
        yield start, held


def read_bytes(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError as e:
        raise Error("cannot read %s: %s" % (path, e))


def inspect_card(kb, name, deny):
    """(errors, card bytes, script bytes). The bytes linted are the bytes `approve` pins."""
    if not name or "/" in name or ".." in name:
        return ["card name must not be empty or contain / or .."], None, None
    path = os.path.join(kb, "checks", name + ".md")
    if not os.path.isfile(path):
        return ["card %s is missing" % path], None, None
    card = read_bytes(path)
    try:
        meta, _ = frontmatter(card.decode("utf-8"))
    except UnicodeDecodeError:
        return ["card %s is not UTF-8" % path], None, None
    errors, script = [], None
    if meta.get("type") != "check":
        errors.append("type is not check")
    if meta.get("status") not in STATUSES:
        errors.append("status must be one of %s" % "|".join(STATUSES))
    if meta.get("merge_advice") not in MERGE:
        errors.append("merge_advice must be one of %s" % "|".join(MERGE))
    if not isinstance(meta.get("params", []), list):
        errors.append("params is not a list")
    run = meta.get("run")
    if not run or not isinstance(run, str):
        errors.append("run is missing")
    elif "/" in run or ".." in run:
        errors.append("run must not contain / or ..")
    elif not os.path.isfile(os.path.join(kb, "checks", run)):
        errors.append("script %s is missing" % os.path.join(kb, "checks", run))
    else:
        script = read_bytes(os.path.join(kb, "checks", run))
        for n, line in script_lines(script.decode("utf-8", "replace")):
            errors.extend("line %d matches deny pattern %s" % (n, p)
                          for p in deny if re.search(p, line))
    return errors, card, script


def lint_card(kb, name, deny):
    """What stops card <name> being approved or run; [] when it is fine."""
    return inspect_card(kb, name, deny)[0]


def approved_text(text, digest):
    """The card with `status: approved` and `sha256`; every other line is left as it was."""
    lines = text.splitlines(keepends=True)
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    pinned = False
    for i in range(1, end):
        ending = lines[i][len(lines[i].rstrip("\r\n")):]
        if re.match(r"status:", lines[i]):
            lines[i], newline = "status: approved" + ending, ending
        elif re.match(r"sha256:", lines[i]):
            lines[i], pinned = "sha256: %s%s" % (digest, ending), True
    if not pinned:
        lines.insert(end, "sha256: %s%s" % (digest, newline))
    return "".join(lines)


def write_atomic(path, data):
    path = os.path.realpath(path)
    tmp = None
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".tmp")
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.chmod(tmp, stat.S_IMODE(os.stat(path).st_mode))
        os.replace(tmp, path)
    except OSError as e:
        if tmp and os.path.exists(tmp):
            os.remove(tmp)
        raise Error("cannot write %s: %s" % (path, e))


def check_card(kb, name, deny, approve):
    """Prints the result of `checks lint|approve`; returns the exit code."""
    errors, card, script = inspect_card(kb, name, deny)
    if errors or not approve:
        print(json.dumps({"ok": not errors, "card": name, "errors": errors}, indent=2))
        return 1 if errors else 0
    digest = hashlib.sha256(script).hexdigest()
    write_atomic(os.path.join(kb, "checks", name + ".md"),
                 approved_text(card.decode("utf-8"), digest).encode("utf-8"))
    print(json.dumps({"ok": True, "card": name, "sha256": digest}, indent=2))
    return 0


def split_list(value):
    return [v.strip() for v in (value or "").split(",") if v.strip()]


def public(p, keys):
    return {k: p[k] for k in keys}


def main(argv=None):
    ap = argparse.ArgumentParser(prog="profiles.py")
    ap.add_argument("--config", default=None)
    ap.add_argument("--cwd", default=None)
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--config", default=argparse.SUPPRESS)
    common.add_argument("--cwd", default=argparse.SUPPRESS)
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list", parents=[common])
    for name in ("match", "show"):
        p = sub.add_parser(name, parents=[common])
        p.add_argument("--spec")
        if name == "match":
            p.add_argument("--tags")
        else:
            p.add_argument("--section", required=True)
    p = sub.add_parser("checks", parents=[common])
    p.add_argument("--repo")
    p.add_argument("--paths")
    p.add_argument("--tags")
    p.add_argument("--verified-edge", action="store_true")
    actions = p.add_subparsers(dest="action")
    for name in ("lint", "approve"):
        actions.add_parser(name, parents=[common]).add_argument("name")
    args = ap.parse_args(argv)
    try:
        cwd = os.path.abspath(args.cwd or os.getcwd())
        config = load_config(os.path.expanduser(args.config or DEFAULT_CONFIG), bool(args.config))
        if args.cmd == "checks" and args.action:
            return check_card(kb_dir(config), args.name, deny_list(config),
                              args.action == "approve")
        if args.cmd == "checks":
            if not args.repo or args.paths is None:
                raise Error("give --repo REPO and --paths a,b")
            out = match_cards(cards(kb_dir(config)), resolve_repo(args.repo, cwd),
                              split_list(args.paths), split_list(args.tags))
            for c in out:
                ev = evidence(kb_dir(config), c["name"])
                c.update(evidence=ev, level=level(ev), advice=advice(c, ev, args.verified_edge))
            print(json.dumps(out, indent=2))
            return 0
        profiles = discover(profile_dirs(config, cwd))
        if args.cmd == "list":
            out = [public(p, ("file", "path", "tags", "description")) for p in profiles]
            print(json.dumps(out, indent=2))
            return 0
        if args.cmd == "match" and args.tags is not None:
            tags = split_list(args.tags)
        elif args.spec:
            tags = spec_tags(args.spec)
        else:
            raise Error("give --spec FILE%s" % (" or --tags a,b" if args.cmd == "match" else ""))
        hits, unmatched = match(profiles, tags)
        if args.cmd == "match":
            print(json.dumps({"tags": tags,
                              "profiles": [public(p, ("file", "path", "tags")) for p in hits],
                              "unmatched_tags": unmatched}, indent=2))
            return 0
        wanted = {s.lower(): s for s in SECTIONS}.get(args.section.lower())
        if not wanted:
            raise Error("--section must be one of %s" % ", ".join(SECTIONS))
        for p in hits:
            text = section(p["_body"], wanted)
            if text is not None:
                print("### %s\n\n%s\n" % (p["file"], text))
        return 0
    except Error as e:
        print("profiles.py: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
