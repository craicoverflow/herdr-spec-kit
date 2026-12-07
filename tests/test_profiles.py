"""Tests for skills/review/scripts/profiles.py."""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPT = os.path.join(ROOT, "skills", "review", "scripts", "profiles.py")


def profile(tags, extra="", typ="profile", desc=""):
    t = "" if tags is None else "tags: [%s]\n" % ", ".join(tags)
    d = "description: %s\n" % desc if desc else ""
    return "---\ntype: %s\n%s%s---\n# P\n%s" % (typ, t, d, extra)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cwd = self.tmp.name
        self.home = os.path.join(self.cwd, "home")
        os.makedirs(self.home)
        self.config = os.path.join(self.cwd, "config.toml")  # absent unless a test writes it

    def write(self, rel, text):
        path = os.path.join(self.cwd, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def run_cli(self, *args):
        env = dict(os.environ, HOME=self.home)
        r = subprocess.run([sys.executable, SCRIPT, "--config", self.config, "--cwd", self.cwd]
                           + list(args), capture_output=True, text=True, env=env)
        return r

    def js(self, *args):
        r = self.run_cli(*args)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def spec(self, tags):
        return self.write("specs/s.md", "---\ntags: [%s]\n---\n# S\n" % ", ".join(tags))


class Discovery(Base):
    def test_recursive_skips_hidden_and_filters_type(self):
        self.write("profiles/a.md", profile(["x"], desc="d"))
        self.write("profiles/sub/b.md", profile(["y"]))
        self.write("profiles/.hid/c.md", profile(["z"]))
        self.write("profiles/other.md", profile(["x"], typ="note"))
        self.write("profiles/plain.md", "# no frontmatter\n")
        got = self.js("list")
        self.assertEqual(sorted(p["file"] for p in got), ["a.md", "b.md"])
        self.assertEqual([p for p in got if p["file"] == "a.md"][0]["description"], "d")

    def test_block_list_tags_and_no_tags(self):
        self.write("profiles/a.md", "---\ntype: profile\ntags:\n  - one\n  - two\n---\n")
        self.write("profiles/n.md", profile(None))
        got = {p["file"]: p["tags"] for p in self.js("list")}
        self.assertEqual(got, {"a.md": ["one", "two"], "n.md": []})
        m = self.js("match", "--tags", "one")
        self.assertEqual([p["file"] for p in m["profiles"]], ["a.md"])

    def test_missing_dir_is_skipped(self):
        self.assertEqual(self.js("list"), [])

    def test_config_dirs_replace_defaults(self):
        self.write("profiles/default.md", profile(["x"]))
        self.write("other/o.md", profile(["x"]))
        self.write("config.toml", '[profiles]\ndirs = ["other", "nope"]\n')
        self.assertEqual([p["file"] for p in self.js("list")], ["o.md"])

    def test_home_default_dir(self):
        self.write("home/.config/herdr-spec-kit/profiles/h.md", profile(["x"]))
        self.assertEqual([p["file"] for p in self.js("list")], ["h.md"])


class Matching(Base):
    def test_case_and_hash_insensitive_several_matches(self):
        self.write("profiles/a.md", profile(["Alpha"]))
        self.write("profiles/b.md", profile(["#beta", "alpha"]))
        self.write("profiles/c.md", profile(["gamma"]))
        m = self.js("match", "--spec", self.spec(["#ALPHA", "unknown"]))
        self.assertEqual(sorted(p["file"] for p in m["profiles"]), ["a.md", "b.md"])
        self.assertEqual(m["unmatched_tags"], ["unknown"])

    def test_spec_without_tags_matches_nothing(self):
        self.write("profiles/a.md", profile(["x"]))
        m = self.js("match", "--spec", self.write("specs/t.md", "---\ntitle: t\n---\n"))
        self.assertEqual((m["tags"], m["profiles"]), ([], []))

    def test_unreadable_spec_exits_1(self):
        self.assertEqual(self.run_cli("match", "--spec", "/no/such").returncode, 1)


class Show(Base):
    def test_section_output(self):
        self.write("profiles/a.md", profile(["x"], "## Review\nrule one\n## Plan\nplan text\n"))
        self.write("profiles/b.md", profile(["x"], "## Plan\nonly plan\n"))
        r = self.run_cli("show", "--spec", self.spec(["x"]), "--section", "review")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("### a.md", r.stdout)
        self.assertIn("rule one", r.stdout)
        self.assertNotIn("plan text", r.stdout)
        self.assertNotIn("b.md", r.stdout)

    def test_bad_section(self):
        self.assertEqual(self.run_cli("show", "--spec", self.spec(["x"]),
                                      "--section", "Other").returncode, 1)


if __name__ == "__main__":
    unittest.main()
