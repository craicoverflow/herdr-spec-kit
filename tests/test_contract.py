"""The skills, docs, site and manifests against the code: fails when one drifts from another."""

import argparse
import json
import os
import re
import sys
import unittest
from unittest import mock

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
SKILLS = os.path.join(ROOT, "skills")
sys.path.insert(0, os.path.join(SKILLS, "run", "scripts"))

import hsk  # noqa: E402
import kitconfig  # noqa: E402
import tasks  # noqa: E402

MANIFESTS = ("plugin.json", ".claude-plugin/plugin.json", ".codex-plugin/plugin.json",
             ".antigravity-plugin/plugin.json")


def read(*rel):
    with open(os.path.join(ROOT, *rel), encoding="utf-8") as f:
        return f.read()


def skill_folders():
    return sorted(d for d in os.listdir(SKILLS) if os.path.isdir(os.path.join(SKILLS, d)))


def config_keys():
    """{dotted key: default} for every leaf of kitconfig.DEFAULTS."""
    out = {}

    def walk(table, path):
        for k, v in table.items():
            if isinstance(v, dict):
                walk(v, path + [k])
            else:
                out[".".join(path + [k])] = v
    walk(kitconfig.DEFAULTS, [])
    return out


def toml_values(text):
    """{dotted key: value} of the simple `key = value` lines, commented-out ones included (`# key = ...`).
    No TOML reader: Python 3.9 and 3.10 have none. Values are read as JSON, which these all are."""
    out, table = {}, ""
    for line in text.splitlines():
        line = re.sub(r"^#\s?", "", line)
        m = re.match(r"\[([A-Za-z0-9_.-]+)\]\s*(?:#.*)?$", line)
        if m:
            table = m.group(1) + "."
            continue
        m = re.match(r"([A-Za-z0-9_-]+) = (.+?)(?:\s+#.*)?$", line)
        if m:
            try:
                out.setdefault(table + m.group(1), json.loads(m.group(2)))
            except ValueError:
                pass
    return out


class Captured(Exception):
    pass


def tasks_parser():
    """tasks.py builds its parser inside main(): stop there and take it."""
    def stop(self, *_args, **_kw):
        raise Captured(self)
    with mock.patch.object(argparse.ArgumentParser, "parse_args", stop):
        try:
            tasks.main([])
        except Captured as e:
            return e.args[0]
    raise AssertionError("tasks.main did not parse its arguments")


def subcommands(parser):
    """{subcommand: {its own subcommands}} of an argparse parser."""
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            return {name: subcommands(p) for name, p in a.choices.items()}
    return {}


def doc_files():
    """Every skill and reference file, and docs/*.md (not docs/ideas: designs, not a description)."""
    found = [os.path.join("docs", f) for f in sorted(os.listdir(os.path.join(ROOT, "docs"))) if f.endswith(".md")]
    for base, _, files in os.walk(SKILLS):
        found += [os.path.relpath(os.path.join(base, f), ROOT) for f in sorted(files) if f.endswith(".md")]
    return sorted(found)


class Config(unittest.TestCase):
    def test_config_skill_has_a_row_for_every_key(self):
        rows = [ln for ln in read("skills", "config", "SKILL.md").splitlines() if ln.startswith("| `")]
        for key in config_keys():
            table, _, leaf = key.partition(".")
            if table == "cache":
                ok = any(r.startswith("| `cache.<role>`") and "`%s`" % leaf in r for r in rows)
            else:
                ok = any("`%s`" % key in r.split(" | ")[0] for r in rows)
            self.assertTrue(ok, "skills/config/SKILL.md has no row for %s" % key)

    def test_config_skill_layout_and_example_hold_every_key_at_its_default(self):
        layout = re.search(r"```toml\n(.*?)```", read("skills", "config", "SKILL.md"), re.S).group(1)
        # The layout writes [coordinator] only when the person set it.
        skip = {"skills/config/SKILL.md": ("coordinator.",), "config.example.toml": ()}
        for name, text in (("skills/config/SKILL.md", layout), ("config.example.toml", read("config.example.toml"))):
            values = toml_values(text)
            for key, default in config_keys().items():
                if key.startswith(skip[name]):
                    continue
                self.assertIn(key, values, "%s does not show %s" % (name, key))
                self.assertEqual(values[key], default, "%s: %s is not the default" % (name, key))


class Skills(unittest.TestCase):
    def test_name_equals_folder(self):
        for folder in skill_folders():
            head = read("skills", folder, "SKILL.md").split("---")[1]
            self.assertEqual(re.search(r"^name: (.+)$", head, re.M).group(1).strip(), folder)

    def test_site_lists_exactly_the_skills(self):
        site = read("site", "index.html")
        array = re.search(r"const SKILLS = \[(.*?)\n  \];", site, re.S).group(1)
        self.assertEqual(sorted(re.findall(r"\{ name: '([^']+)'", array)), skill_folders())
        self.assertIn("All skills (%d)" % len(skill_folders()), site)

    def test_agent_part_of_the_protocol_is_as_long_as_its_readers_are_told(self):
        lines = read("skills", "run", "protocol.md").split("\n")
        end = lines.index("## Coordinators")
        for rel in ("run/protocol.md", "spec/agent.md", "plan/planner.md", "build/SKILL.md"):
            self.assertIn("the first %d lines" % end, read("skills", *rel.split("/")), rel)
        for rel in ("spec/SKILL.md", "plan/SKILL.md", "idea-refine/relay.md"):
            self.assertIn("Read `../run/protocol.md` in full first", read("skills", *rel.split("/")), rel)


class Commands(unittest.TestCase):
    def test_every_subcommand_the_docs_name_exists(self):
        real = {"hsk": subcommands(hsk.parser()), "tasks": subcommands(tasks_parser())}
        self.assertIn("dispatch", real["hsk"])
        self.assertIn("round", real["hsk"]["review"])
        self.assertIn("lint", real["tasks"])
        # `hsk.py x`, `tasks.py x`, "$HSK" x and, right after a backtick, the skills' short forms `hsk x` and
        # `tasks x`. The short forms count in skills/ only: docs/ may name a command that is still a plan.
        call = re.compile(r"""(?:\b(hsk|tasks)\.py"?|"?\$(HSK)\b"?|`(hsk|tasks)) ([a-z][a-z-]*)(?: ([a-z][a-z-]*))?""")
        seen = 0
        for rel in doc_files():
            for m in call.finditer(read(rel)):
                if m.group(3) and not rel.startswith("skills"):
                    continue
                prog = (m.group(1) or m.group(2) or m.group(3)).lower()
                sub, nested = m.group(4), m.group(5)
                seen += 1
                self.assertIn(sub, real[prog], "%s: %r" % (rel, m.group(0)))
                if nested and real[prog][sub]:
                    self.assertIn(nested, real[prog][sub], "%s: %r" % (rel, m.group(0)))
        self.assertGreater(seen, 50)


class Manifests(unittest.TestCase):
    def test_versions_agree(self):
        versions = {rel: json.loads(read(rel))["version"] for rel in MANIFESTS}
        self.assertEqual(len(set(versions.values())), 1, versions)


if __name__ == "__main__":
    unittest.main()
