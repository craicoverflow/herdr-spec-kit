"""Tests for skills/review/scripts/profiles.py."""

import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "review", "scripts")
SCRIPT = os.path.join(SCRIPTS, "profiles.py")
sys.path.insert(0, SCRIPTS)
import profiles  # noqa: E402

REPO = "github.com/acme/app"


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
        env.pop("HSK_CONFIG_JSON", None)  # agents the kit starts carry one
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


class Cards(Base):
    KB = "home/.config/herdr-spec-kit/kb"

    def card(self, name, status="approved", tags="", repos=REPO, paths="", typ="check", kb=None,
             advice="ask"):
        return self.write("%s/checks/%s.md" % (kb or self.KB, name),
                          "---\ntype: %s\nstatus: %s\ntags: [%s]\nrepos: [%s]\npaths: [%s]\n"
                          "when: w\nrun: %s.sh\nparams: [key]\nmerge_advice: %s\n---\n\n1. Step.\n\n"
                          % (typ, status, tags, repos, paths, name, advice))

    def checks(self, paths="x.go", repo=REPO, *extra):
        return self.js("checks", "--repo", repo, "--paths", paths, *extra)

    def names(self, *args, **kw):
        return [c["name"] for c in self.checks(*args, **kw)]


class CheckMatching(Cards):
    def glob(self, pattern, path):
        return profiles.path_matches(pattern, path)

    def test_double_star(self):
        self.assertTrue(self.glob("internal/argocd/**", "internal/argocd/a/b.go"))
        self.assertTrue(self.glob("api/**/labels*.go", "api/labels.go"))
        self.assertTrue(self.glob("api/**/labels*.go", "api/v1/labels_x.go"))
        self.assertTrue(self.glob("**/*.go", "a.go"))
        self.assertFalse(self.glob("internal/argocd/**", "internal/argocdx/a.go"))
        self.assertFalse(self.glob("api/**/labels*.go", "api/v1/other.go"))

    def test_single_star_question_mark_and_literals(self):
        self.assertTrue(self.glob("a/*.go", "a/b.go"))
        self.assertFalse(self.glob("a/*.go", "a/b/c.go"))
        self.assertTrue(self.glob("a?c", "abc"))
        self.assertFalse(self.glob("a?c", "a/c"))
        self.assertTrue(self.glob("p/[id].ts", "p/[id].ts"))
        self.assertFalse(self.glob("a.go", "axgo"))

    def test_directory_and_wildcard_paths(self):
        for given in ("internal/", "internal/argocd/x/", "internal/*.go", "int?"):
            self.assertTrue(self.glob("internal/argocd/**", given), given)
        for given in ("cmd/", "cmd/**"):
            self.assertFalse(self.glob("internal/argocd/**", given), given)

    def test_rank_order_and_omissions(self):
        self.card("z-path", paths='"internal/argocd/**"')
        self.card("m-repo")
        self.card("a-tag", tags="EKS", repos="github.com/acme/other")
        self.card("b-miss", tags="eks", paths="cmd/**")
        self.card("c-draft", status="draft", tags="eks")
        self.card("d-retired", status="retired", tags="eks")
        self.card("e-note", typ="note", tags="eks")
        got = self.checks("README.md,internal/argocd/a.go", REPO, "--tags", "#eks",
                          "--verified-edge")
        self.assertEqual([(c["name"], c["rank"]) for c in got],
                         [("z-path", "repo+path"), ("m-repo", "repo"), ("a-tag", "possible")])

    def test_name_order_within_a_rank(self):
        self.card("b")
        self.card("a")
        self.assertEqual(self.names(), ["a", "b"])

    def test_fields(self):
        path = self.card("one", tags="t")
        got = self.checks()
        for key in ("evidence", "level", "advice"):
            del got[0][key]
        self.assertEqual(got, [{
            "name": "one", "path": path, "rank": "repo", "status": "approved", "tags": ["t"],
            "repos": [REPO], "paths": [], "when": "w", "run": "one.sh", "params": ["key"],
            "merge_advice": "ask", "sha256": "", "steps": "1. Step."}])

    def test_bare_strings_are_one_item_lists(self):
        self.write(self.KB + "/checks/s.md", "---\ntype: check\nstatus: approved\n"
                   "repos: %s\npaths: a/**\ntags: t\n---\n" % REPO)
        got = self.checks("a/b")[0]
        self.assertEqual((got["rank"], got["repos"], got["paths"], got["tags"]),
                         ("repo+path", [REPO], ["a/**"], ["t"]))

    def test_repo_compare_ignores_case_and_git_suffix(self):
        self.card("one", repos="GitHub.com/Acme/App.git/")
        self.assertEqual(self.names(), ["one"])

    def test_repo_and_paths_are_required(self):
        r = self.run_cli("checks", "--paths", "a")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(r.stderr.startswith("profiles.py: "), r.stderr)


class KbDir(Cards):
    def test_default_is_under_home(self):
        with mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": "/nope"}):
            self.assertEqual(profiles.kb_dir({}),
                             os.path.join(self.home, ".config/herdr-spec-kit/kb"))
        self.card("h")
        self.assertEqual(self.names(), ["h"])

    def test_configured_folder(self):
        with mock.patch.dict(os.environ, {"HOME": self.home}):
            self.assertEqual(profiles.kb_dir({"kb": {"dir": "~/k"}}), os.path.join(self.home, "k"))
        self.card("ignored")
        self.card("c", kb="home/k")
        self.write("config.toml", '[kb]\ndir = "~/k"\n')
        self.assertEqual(self.names(), ["c"])

    def test_missing_folder_lists_nothing(self):
        self.assertEqual(self.checks(), [])

    def test_read_card(self):
        self.card("one", status="draft")
        kb = os.path.join(self.cwd, self.KB)
        self.assertEqual(profiles.read_card(kb, "one")["status"], "draft")
        self.assertIsNone(profiles.read_card(kb, "none"))

    def git_repo(self, origin=None):
        d = os.path.join(self.cwd, "clone")
        env = dict(os.environ, HOME=self.home)
        subprocess.run(["git", "init", "-q", d], check=True, env=env)
        if origin:
            subprocess.run(["git", "-C", d, "remote", "add", "origin", origin], check=True, env=env)
        return d

    def test_repo_folder_uses_origin(self):
        self.card("one")
        d = self.git_repo("git@github.com:acme/app.git")
        self.assertEqual(self.names(repo=d), ["one"])
        self.assertEqual(self.names(repo="clone"), ["one"])  # relative to --cwd

    def test_origin_url_forms(self):
        for url in ("git@github.com:acme/app.git", "git@github.com:acme/app",
                    "ssh://git@github.com/acme/app.git", "ssh://git@github.com:22/acme/app",
                    "https://github.com/acme/app.git", "https://github.com/acme/app/"):
            self.assertEqual(profiles.url_repo(url), REPO, url)
        self.assertIsNone(profiles.url_repo("/srv/git/app.git"))

    def test_folder_without_origin_errors(self):
        r = self.run_cli("checks", "--repo", self.git_repo(), "--paths", "a")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(r.stderr.strip().splitlines()), 1)
        self.assertTrue(r.stderr.startswith("profiles.py: "), r.stderr)


def row(phase, result, card="c", task="T1", tasks_file="t.md", pr="p1"):
    return json.dumps({"card": card, "task": task, "tasks_file": tasks_file, "pr": pr,
                       "phase": phase, "result": result, "exit": 0, "date": "2026-01-01"})


PROOF = [row("before", "fail"), row("after", "pass")]


class CheckEvidence(Cards):
    def history(self, rows):
        self.write(self.KB + "/history.jsonl", "".join(r + "\n" for r in rows))

    def match(self, rows, advice="auto", edge=True):
        self.card("c", advice=advice)
        self.history(rows)
        return self.checks("x", REPO, *(["--verified-edge"] if edge else []))[0]

    def test_no_history(self):
        self.card("c")
        got = self.checks()[0]
        self.assertEqual(got["evidence"], dict.fromkeys(
            ("runs", "before_fail", "after_pass", "after_fail", "unknown", "proven_tasks",
             "last5_fail"), 0))
        self.assertEqual(got["level"], "approved, unproven")

    def test_counts(self):
        got = self.match(PROOF + [
            "", "not json", "[1]", row("after", "fail", card="other"),
            row("before", "fail", task="T2"), row("after", "pass", task="T3"),
            row("before", "fail", pr="p2"), row("after", "pass", tasks_file="u.md", pr="p2"),
            row("before", "fail", task="T4"), row("after", "fail", task="T4"),
            row("before", "pass", task="T5"), row("after", "pass", task="T5"),
            row("before", "unknown"), row("after", "unknown")] + PROOF)
        self.assertEqual(got["evidence"], {
            "runs": 14, "before_fail": 5, "after_pass": 5, "after_fail": 1, "unknown": 2,
            "proven_tasks": 1, "last5_fail": 1})
        self.assertEqual(got["level"], "proven")

    def test_auto_needs_card_proof_and_edge(self):
        got = self.match(PROOF)
        self.assertEqual((got["level"], got["advice"]["merge"]), ("proven", "auto"))
        for kw, missing in ((dict(advice="ask"), "card says ask"),
                            (dict(rows=[]), "not proven"),
                            (dict(edge=False), "@verified")):
            got = self.match(**dict({"rows": PROOF}, **kw))
            self.assertEqual(got["advice"]["merge"], "ask", kw)
            self.assertIn(missing, got["advice"]["reason"])

    def test_missing_or_bad_advice_is_ask(self):
        for value in ("", "always"):
            self.assertEqual(self.match(PROOF, advice=value)["advice"]["merge"], "ask", value)

    def test_recent_fail_caps_at_ask(self):
        got = self.match(PROOF + [row("after", "fail")])
        self.assertEqual(got["advice"]["merge"], "ask")
        self.assertIn("1 fail in the last 5 after-merge runs", got["advice"]["reason"])

    def test_window_is_last_five_known_after_rows(self):
        passes = [row("after", "pass")]
        old = PROOF + [row("after", "fail")]
        inside = self.match(old + passes * 4 + [row("after", "unknown")] * 5)
        self.assertEqual((inside["evidence"]["last5_fail"], inside["advice"]["merge"]), (1, "ask"))
        outside = self.match(old + passes * 5 + [row("before", "fail")])
        self.assertEqual((outside["evidence"]["last5_fail"], outside["advice"]["merge"]),
                         (0, "auto"))

    def test_never_stays_never(self):
        for rows in (PROOF, PROOF + [row("after", "fail")], []):
            self.assertEqual(self.match(rows, advice="never")["advice"]["merge"], "never")

    def test_unknown_rows_change_nothing(self):
        unknown = [row("before", "unknown"), row("after", "unknown")] * 5
        for rows in ([], PROOF, PROOF + [row("after", "fail")]):
            a, b = self.match(rows), self.match(rows + unknown)
            self.assertEqual((a["level"], a["advice"]), (b["level"], b["advice"]))


class CheckApprove(Cards):
    CARD = ("---\ntype: check\nstatus: draft\ntags: [a,  b]\nrun: c.sh   \nparams: [key]\n"
            "merge_advice: ask\nunknown: kept\n---\n\n1. status: draft stays in the body.\n"
            "sha256: body\n")

    def setUp(self):
        super().setUp()
        self.kb = os.path.join(self.cwd, self.KB)

    def put(self, card=None, script="echo ok\n", name="c"):
        if script is not None:
            self.write(self.KB + "/checks/c.sh", script)
        return self.write("%s/checks/%s.md" % (self.KB, name), card or self.CARD)

    def deny(self, *patterns):
        self.write("config.toml", "[kb]\ndeny = %s\n" % json.dumps(list(patterns)))

    def read(self, path):
        with open(path, "rb") as f:
            return f.read()

    def lint(self, name="c"):
        r = self.run_cli("checks", "lint", name)
        out = json.loads(r.stdout)
        self.assertEqual((r.returncode, out["card"]), (0 if out["ok"] else 1, name), r.stderr)
        self.assertEqual(out["ok"], not out["errors"])
        return out["errors"]

    def assert_error(self, text, card=None, **kw):
        self.put(card, **kw)
        errors = self.lint()
        self.assertEqual(len(errors), 1, errors)
        self.assertIn(text, errors[0])

    def test_lint_ok(self):
        self.put()
        self.assertEqual(self.lint(), [])

    def test_lint_missing_card(self):
        self.assertIn("missing", self.lint("nope")[0])

    def test_lint_card_name_stays_in_the_folder(self):
        self.put()
        self.assertIn("name", self.lint("../checks/c")[0])

    def test_lint_errors(self):
        for old, new, text in (
                ("type: check", "type: note", "type"),
                ("status: draft", "status: done", "status"),
                ("merge_advice: ask", "merge_advice: yes", "merge_advice"),
                ("merge_advice: ask\n", "", "merge_advice"),
                ("run: c.sh", "run: other.sh", "missing"),
                ("run: c.sh", "run: ../c.sh", "run"),
                ("run: c.sh   \n", "", "run"),
                ("params: [key]", "params: key", "params")):
            with self.subTest(new=new):
                self.assert_error(text, self.CARD.replace(old, new))

    def test_lint_deny_lines(self):
        self.deny("forbidden", r"a b\s+c")
        self.put(script="ok\nforbidden\n\nx a b \\\n  c\n")
        self.assertEqual(self.lint(), ["line 2 matches deny pattern forbidden",
                                       r"line 4 matches deny pattern a b\s+c"])

    def test_bad_deny_regex_is_a_config_error(self):
        self.put()
        self.deny("(")
        for action in ("lint", "approve"):
            r = self.run_cli("checks", action, "c")
            self.assertEqual((r.returncode, r.stdout), (1, ""))
            self.assertIn("'('", r.stderr)
            self.assertEqual(len(r.stderr.strip().splitlines()), 1)

    def test_approve_refuses_a_deny_hit_and_writes_nothing(self):
        self.deny("forbidden")
        path = self.put(script="forbidden\n")
        r = self.run_cli("checks", "approve", "c")
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertFalse(json.loads(r.stdout)["ok"])
        self.assertEqual(self.read(path), self.CARD.encode())
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["c.md", "c.sh"])

    def test_approve_changes_only_status_and_sha256(self):
        path = self.put()
        os.chmod(path, 0o640)
        digest = hashlib.sha256(b"echo ok\n").hexdigest()
        self.assertEqual(self.js("checks", "approve", "c"),
                         {"ok": True, "card": "c", "sha256": digest})
        want = self.CARD.replace("status: draft\ntags", "status: approved\ntags").replace(
            "unknown: kept\n", "unknown: kept\nsha256: %s\n" % digest)
        self.assertEqual(self.read(path), want.encode())
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o640)
        self.assertEqual(sorted(os.listdir(os.path.dirname(path))), ["c.md", "c.sh"])

    def test_reapprove_replaces_the_sha256_and_keeps_line_endings(self):
        card = self.CARD.replace("unknown: kept", "sha256: old").replace("\n", "\r\n")
        path = self.put()
        with open(path, "wb") as f:
            f.write(card.encode())
        digest = self.js("checks", "approve", "c")["sha256"]
        want = card.replace("status: draft\r\ntags", "status: approved\r\ntags").replace(
            "sha256: old", "sha256: " + digest)
        self.assertEqual(self.read(path), want.encode())


class DenyPatterns(Base):
    def patterns(self):
        import tomllib
        with open(os.path.join(ROOT, "config.example.toml"), encoding="utf-8") as f:
            block = re.search(r"^\[kb\]\n(?:.+\n)*", f.read(), re.M).group()
        return tomllib.loads(re.sub(r"(?m)^# ", "", block))["kb"]["deny"]

    def hit(self, line):
        return any(re.search(p, line) for p in self.patterns())

    def test_shipped_deny_list_is_empty(self):
        import tomllib
        with open(os.path.join(ROOT, "config.example.toml"), "rb") as f:
            self.assertEqual(tomllib.load(f)["kb"].get("deny", []), [])

    def test_rejects_lines_that_print_secret_values(self):
        for line in ("kubectl get secret x -o json",
                     "kubectl get secret x -o jsonpath='{.data.token}'",
                     "kubectl get secrets -o=yaml", "kubectl get secret x --output json",
                     "kubectl get secret x -ojson", "kubectl get -o json secret/x",
                     "kubectl get Secret x -o go-template='{{.data}}'",
                     "kubectl get secret x -o jsonpath={.type}",
                     "kubectl get secret x -o jsonpath='{}'",
                     "kubectl get secret x -o jsonpath=.type",
                     'kubectl get secret x -o jsonpath="$TEMPLATE"',
                     "kubectl get secret x -o jsonpath='{.metadata.name}{.type}'",
                     "kubectl get secrets -o jsonpath='{range .items[*]}{.type}{end}'",
                     "kubectl get secret x -o custom-columns=T:.data.token",
                     "echo 'stringData:' # secret", "kubectl describe secret x | jq ."):
            self.assertTrue(self.hit(line), line)

    def test_accepts_lines_that_do_not(self):
        for line in ("kubectl get applicationsets -A -o json",
                     "kubectl get secret -l k=v -o name",
                     "kubectl get secret x -o wide",
                     "kubectl get secret x -o jsonpath='{.metadata.name}'",
                     'kubectl get secret x -o jsonpath="{.metadata.labels.${key}}"',
                     "kubectl get secret -o jsonpath='{.items[*].metadata.name}'",
                     "kubectl get secrets -o "
                     "jsonpath='{range .items[*]}{.metadata.name}{\"\\n\"}{end}'",
                     "kubectl get deploy x -o jsonpath='{.spec}'"):
            self.assertFalse(self.hit(line), line)


if __name__ == "__main__":
    unittest.main()
