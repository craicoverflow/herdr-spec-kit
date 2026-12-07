"""Tests for skills/review/scripts/reviewers.py.

Run from the repo root: python3 -m unittest discover -s tests -v
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(ROOT, "skills", "review", "scripts")
SCRIPT = os.path.join(SCRIPTS, "reviewers.py")
EXAMPLE = os.path.join(ROOT, "config.example.toml")

sys.path.insert(0, SCRIPTS)
import reviewers  # noqa: E402

try:
    import tomllib
except ImportError:
    try:
        import tomli as tomllib
    except ImportError:
        tomllib = None

LEGACY = {"review": {"argv": ["claude", "--model", "opus", "--effort", "high"]}}
ROUNDS = {"review": {
    "argv": ["fallback"],
    "rounds": [
        {"label": "first", "argv": ["one", "-i", "{prompt}"]},
        {"argv": ["two", "--model", "m"]},
    ],
}}


class Resolve(unittest.TestCase):
    def test_legacy_argv_serves_every_round(self):
        for number in (1, 2, 5):
            got = reviewers.resolve(LEGACY, number)
            self.assertEqual(got["argv"], LEGACY["review"]["argv"])
            self.assertEqual((got["label"], got["source"]), ("claude", "review.argv"))

    def test_no_config_or_no_argv_uses_the_default(self):
        for config in ({}, {"review": {}}, {"review": {"rounds": []}}):
            self.assertEqual(reviewers.resolve(config, 1)["argv"], reviewers.DEFAULT_ARGV)

    def test_default_argv_is_sonnet_medium(self):
        want = ["claude", "--model", "sonnet", "--effort", "medium"]
        self.assertEqual(reviewers.DEFAULT_ARGV, want)
        self.assertEqual(reviewers.resolve({"review": {}}, 1)["argv"], want)

    def test_round_selection(self):
        self.assertEqual(reviewers.resolve(ROUNDS, 1)["argv"][0], "one")
        self.assertEqual(reviewers.resolve(ROUNDS, 2)["argv"][0], "two")

    def test_rounds_beyond_the_list_reuse_the_last(self):
        for number in (3, 9):
            got = reviewers.resolve(ROUNDS, number)
            self.assertEqual((got["argv"][0], got["source"]), ("two", "review.rounds[1]"))

    def test_label_defaults_to_the_program(self):
        self.assertEqual(reviewers.resolve(ROUNDS, 1)["label"], "first")
        self.assertEqual(reviewers.resolve(ROUNDS, 2)["label"], "two")

    def test_round_zero_is_refused(self):
        with self.assertRaises(reviewers.ConfigError):
            reviewers.resolve(ROUNDS, 0)


class Prompt(unittest.TestCase):
    def test_appended_without_a_placeholder(self):
        argv = ["claude", "--model", "opus"]
        self.assertEqual(reviewers.build_argv(argv, "go"), argv + ["go"])
        self.assertEqual(argv, ["claude", "--model", "opus"])

    def test_replaces_the_placeholder(self):
        self.assertEqual(reviewers.build_argv(["x", "-i", "{prompt}", "--y"], "go"),
                         ["x", "-i", "go", "--y"])

    def test_replaces_a_placeholder_inside_an_item(self):
        self.assertEqual(reviewers.build_argv(["x", "--prompt={prompt}"], "go"),
                         ["x", "--prompt=go"])

    def test_a_prompt_holding_the_placeholder_is_left_alone(self):
        self.assertEqual(reviewers.build_argv(["x", "{prompt}"], 'say "{prompt}"'),
                         ["x", 'say "{prompt}"'])


class Validation(unittest.TestCase):
    def assertRefused(self, config, message):
        with self.assertRaises(reviewers.ConfigError) as caught:
            reviewers.resolve(config, 1)
        self.assertIn(message, str(caught.exception))

    def test_argv_shapes(self):
        for argv in ([], "claude --model opus", ["claude", 3], None):
            self.assertRefused({"review": {"argv": argv}},
                               "review.argv must be a non-empty list of strings")
            self.assertRefused({"review": {"rounds": [{"argv": argv}]}},
                               "(round 1).argv must be a non-empty list of strings")

    def test_empty_program(self):
        self.assertRefused({"review": {"argv": [""]}}, "cannot be empty")

    def test_placeholder_twice(self):
        for argv in (["x", "{prompt}", "{prompt}"], ["x", "{prompt}{prompt}"]):
            self.assertRefused({"review": {"argv": argv}}, "more than once")

    def test_a_bad_later_round_fails_round_one_too(self):
        self.assertRefused({"review": {"rounds": [{"argv": ["ok"]}, {"argv": []}]}}, "round 2")

    def test_a_bad_fallback_fails_even_with_rounds(self):
        self.assertRefused({"review": {"argv": [], "rounds": [{"argv": ["ok"]}]}}, "review.argv")

    def test_placeholder_as_the_program(self):
        self.assertRefused({"review": {"rounds": [{"argv": ["{prompt}"]}]}}, "cannot hold")

    def test_placeholder_in_the_fallback(self):
        # Plan and code reviews append the prompt to review.argv without this script.
        self.assertRefused({"review": {"argv": ["x", "-i", "{prompt}"]}}, "[[review.rounds]]")

    def test_round_without_argv(self):
        self.assertRefused({"review": {"rounds": [{"label": "x"}]}}, "has no argv")

    def test_bad_label(self):
        for label in ("", 3, "it's", "a\nb"):
            self.assertRefused({"review": {"rounds": [{"argv": ["x"], "label": label}]}}, "label")

    def test_bad_tables(self):
        self.assertRefused({"review": "claude"}, "review must be a table")
        for rounds in ({"argv": ["x"]}, ["x"], 2):
            self.assertRefused({"review": {"rounds": rounds}}, "list of tables")


class Cli(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = tmp.name

    def write(self, name, text, folder=""):
        os.makedirs(os.path.join(self.dir, folder), exist_ok=True)
        path = os.path.join(self.dir, folder, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def run_script(self, *args):
        env = dict(os.environ, XDG_STATE_HOME=os.path.join(self.dir, "state"))
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True,
                              cwd=self.dir, env=env)

    def test_missing_config_file_uses_the_default(self):
        prompt = self.write("p", "Follow it. Drafter: t1.\n")
        got = self.run_script("argv", "--round", "2", "--prompt-file", prompt,
                              "--config", os.path.join(self.dir, "none.toml"))
        self.assertEqual(json.loads(got.stdout),
                         reviewers.DEFAULT_ARGV + ["Follow it. Drafter: t1."])

    def test_empty_prompt_is_refused(self):
        got = self.run_script("argv", "--round", "1", "--prompt-file", self.write("p", "\n"),
                              "--config", os.path.join(self.dir, "none.toml"))
        self.assertEqual((got.returncode, got.stdout), (2, ""))

    @unittest.skipUnless(tomllib, "needs a TOML parser")
    def test_config_file_with_rounds(self):
        config = self.write("c.toml", '[review]\nargv = ["a"]\n[[review.rounds]]\n'
                                      'label = "n"\nargv = ["b", "{prompt}"]\n')
        got = self.run_script("info", "--round", "2", "--config", config)
        self.assertEqual(json.loads(got.stdout), {
            "round": 2, "label": "n", "program": "b", "source": "review.rounds[0]"})

    @unittest.skipUnless(tomllib, "needs a TOML parser")
    def test_argv_uses_the_round_entry(self):
        config = self.write("c.toml", '[[review.rounds]]\nargv = ["b", "-i", "{prompt}", "-x"]\n')
        got = self.run_script("argv", "--round", "1", "--config", config,
                              "--prompt-file", self.write("p", 'say "hi" $HOME\n'))
        self.assertEqual(json.loads(got.stdout), ["b", "-i", 'say "hi" $HOME', "-x"])

    def test_no_toml_parser_exits_3(self):
        code = ("import runpy, sys; sys.modules['tomllib'] = sys.modules['tomli'] = None; "
                "sys.argv = sys.argv[1:]; runpy.run_path(sys.argv[0], run_name='__main__')")
        got = subprocess.run(
            [sys.executable, "-c", code, SCRIPT, "info", "--round", "1",
             "--config", self.write("c.toml", "")], capture_output=True, text=True)
        self.assertEqual(got.returncode, 3, got.stderr)

    @unittest.skipUnless(tomllib, "needs a TOML parser")
    def test_errors_are_clear_and_exit_2(self):
        for text, message in (("[review]\nargv = []\n", "non-empty list"),
                              ("[review\n", "cannot read")):
            got = self.run_script("info", "--round", "1", "--config", self.write("c.toml", text))
            self.assertEqual(got.returncode, 2)
            self.assertIn(message, got.stderr)
            self.assertNotIn("Traceback", got.stderr)

    @unittest.skipUnless(tomllib, "needs a TOML parser")
    def test_the_example_config_is_valid_with_rounds_commented_or_not(self):
        with open(EXAMPLE, encoding="utf-8") as f:
            text = f.read()
        config = tomllib.loads(text)
        self.assertEqual(reviewers.reviewers(config)[1], [])

        start, end = "# BEGIN rounds example\n", "# END rounds example\n"
        block = text.split(start)[1].split(end)[0]
        active = "".join(line[2:] for line in block.splitlines(True)
                         if line.startswith(("# [[", "# label", "# argv")))
        rounds = reviewers.reviewers(tomllib.loads(text.replace(block, active)))[1]
        self.assertEqual([r["label"] for r in rounds], ["neon", "sol"])

    def record(self, *extra):
        return self.run_script("record", "--name", "my-spec", "--round", "2", "--label", "sol",
                               "--program", "codex", *extra)

    def log(self):
        path = os.path.join(self.dir, "state", "herdr-spec-kit", "reviews", "log.jsonl")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as f:
            return [json.loads(line) for line in f]

    def test_record_logs_the_reviewer_and_moves_the_files(self):
        review = self.write("r.md", "findings", ".drafts")
        triage = self.write("t.md", "B1 accept: real\nS1 reject: style\n\nS2 reject: no\n",
                            ".drafts")
        got = self.record("--status", "ok", "--review", review, "--triage", triage)
        self.assertEqual(got.returncode, 0, got.stderr)
        [entry] = self.log()
        self.assertEqual(
            (entry["spec"], entry["round"], entry["check"], entry["label"], entry["program"]),
            ("my-spec", 2, False, "sol", "codex"))
        self.assertEqual(entry["blockers"], {"accept": 1, "reject": 0})
        self.assertEqual(entry["suggestions"], {"accept": 0, "reject": 2})
        self.assertFalse(os.path.exists(review) or os.path.exists(triage))
        with open(entry["review"], encoding="utf-8") as f:
            self.assertEqual(f.read(), "findings")

    def test_record_appends_and_marks_the_check(self):
        self.assertEqual(self.record("--status", "failed").returncode, 0)
        self.assertEqual(self.record("--status", "failed", "--check").returncode, 0)
        self.assertEqual([e["check"] for e in self.log()], [False, True])

    def test_record_changes_nothing_when_the_triage_is_malformed(self):
        review = self.write("r.md", "findings", ".drafts")
        triage = self.write("t.md", "B1 maybe: hm\n", ".drafts")
        got = self.record("--status", "ok", "--review", review, "--triage", triage)
        self.assertEqual(got.returncode, 2)
        self.assertIn("line 1", got.stderr)
        self.assertTrue(os.path.exists(review) and os.path.exists(triage))
        self.assertEqual(self.log(), [])

    def test_record_needs_both_files_for_an_ok_round(self):
        got = self.record("--status", "ok", "--review", self.write("r.md", "x", ".drafts"))
        self.assertEqual(got.returncode, 2)

    def test_record_keeps_the_review_of_a_failed_round(self):
        got = self.record("--status", "failed", "--review", self.write("r.md", "part", ".drafts"))
        self.assertEqual(got.returncode, 0, got.stderr)
        self.assertTrue(os.path.isfile(self.log()[0]["review"]))

    def test_record_never_moves_a_file_from_outside_drafts(self):
        spec = self.write("my-spec.md", "the spec", "specs")
        got = self.record("--status", "failed", "--review", spec)
        self.assertEqual(got.returncode, 2)
        self.assertTrue(os.path.exists(spec))

    def test_record_refuses_a_round_below_one(self):
        got = self.run_script("record", "--name", "x", "--round", "-1", "--label", "a",
                              "--program", "a", "--status", "failed")
        self.assertEqual(got.returncode, 2)

    def test_record_refuses_a_name_that_is_a_path(self):
        got = self.run_script("record", "--name", "../x", "--round", "1", "--label", "a",
                              "--program", "a", "--status", "failed")
        self.assertEqual(got.returncode, 2)


if __name__ == "__main__":
    unittest.main()
