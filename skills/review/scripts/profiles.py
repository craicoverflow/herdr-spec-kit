#!/usr/bin/env python3
"""Finds user-written profile files and matches them to a spec by tag.

  profiles.py list [--config F] [--cwd D]
  profiles.py match (--spec FILE | --tags a,b) [--config F] [--cwd D]
  profiles.py show --spec FILE --section Spec|Review|Plan|Build [--config F] [--cwd D]

A profile is a .md file under the profile dirs (searched recursively, hidden folders skipped)
whose frontmatter has `type: profile` and a `tags` list. Profile dirs come from `[profiles] dirs`
in the config; unset means ~/.config/herdr-spec-kit/profiles/ and profiles/ in the current folder.

Exit codes: 0 ok, 1 usage error or unreadable spec/config.
"""

import argparse
import json
import os
import re
import sys

DEFAULT_CONFIG = "~/.config/herdr-spec-kit/config.toml"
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
    args = ap.parse_args(argv)
    try:
        cwd = os.path.abspath(args.cwd or os.getcwd())
        config = load_config(os.path.expanduser(args.config or DEFAULT_CONFIG), bool(args.config))
        profiles = discover(profile_dirs(config, cwd))
        if args.cmd == "list":
            out = [public(p, ("file", "path", "tags", "description")) for p in profiles]
            print(json.dumps(out, indent=2))
            return 0
        if args.cmd == "match" and args.tags is not None:
            tags = [t.strip() for t in args.tags.split(",") if t.strip()]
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
